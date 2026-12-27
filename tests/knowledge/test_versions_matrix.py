"""Версии строк: исправление добавляет строку с номером +1 при тех же остальных полях ключа. Матрица: ключ строки, тип, доля и число версий,
имя счётчика, дата записи. Обратная сторона: номер строки документа, этаж, квартал, оценка версией не называются. PostgreSQL и файлы."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

import pytest

from analyst.contracts import FactKind
from analyst.knowledge import KnowledgeStore, learn_project
from analyst.sources import PostgresConfig, PostgresExecutor

sys.path.insert(0, str(Path(__file__).parent))
from conftest import admin  # noqa: E402
from test_learn_failure import FakeFiles  # noqa: E402
from version_gen import version_sql  # noqa: E402

pytestmark = pytest.mark.anyio

POSITIVE = {
    "v_base": dict(),  # первичный ключ line_id, smallint, 4 %, две версии, без даты, имя version
    "v_int_nopk": dict(vtype="int", pk=False),
    "v_ver_1pct": dict(name="ver", share=0.01),
    "v_rev_10pct": dict(name="revision", share=0.10, max_ver=3),
    "v_ru_30pct": dict(name="версия", share=0.30, max_ver=5),
    "v_date_neutral": dict(name="stage", with_date=True),  # нейтральное имя, но есть дата записи
}
NEUTRAL = {"v_neutral": dict(name="n")}  # нейтральное имя без даты: факта нет, но вопрос человеку
NEGATIVE = [
    # номер строки документа: у большинства документов больше одной строки
    "create table n_lines as select d as doc_id, p as line_no, ((d * 7 + p * 3) % 90 + 1)::int as sku from generate_series(1, 200) d(d) "
    "cross join generate_series(1, 5) p(p) where p <= 1 + d % 5",
    # этаж: у каждого здания этажи с единицы
    "create table n_floors as select b as building, f as floor, ((b * 3 + f) % 50)::int as flats from generate_series(1, 120) b(b) "
    "cross join generate_series(1, 6) f(f) where f <= 1 + b % 6",
    # квартал: у каждого клиента и года четыре квартала
    "create table n_quarters as select c as customer, 2023 + y as year, q as quarter, ((c * 7 + q) % 90)::numeric(10, 2) as amount "
    "from generate_series(1, 60) c(c) cross join generate_series(0, 1) y(y) cross join generate_series(1, 4) q(q)",
    # оценка 1–2 в ключе, двоек намного меньше единиц
    "create table n_marks as select s as student, 'subj' || e as subject, m as mark, (s % 5)::int as grp "
    "from generate_series(1, 60) s(s) cross join generate_series(1, 6) e(e) cross join generate_series(1, 2) m(m) "
    "where m = 1 or (s * e) % 9 = 0",
]


def statements() -> list[str]:
    out = [version_sql(t, **kw) for t, kw in {**POSITIVE, **NEUTRAL}.items()]
    return out + NEGATIVE


@pytest.fixture(params=["pg", "files"])
async def learned(request, pg, tmp_path):
    proj = tmp_path / "p"
    if request.param == "pg":
        name = f"t_kn_{uuid.uuid4().hex[:12]}"
        adm = await admin(pg)
        try:
            await adm.execute(f'create database "{name}"')
        finally:
            await adm.close()
        conn = await admin(pg, name)
        try:
            for stmt in statements():
                await conn.execute(stmt)
            await conn.execute("analyze")
            r = pg["reader"]["user"]
            await conn.execute(f'grant connect on database "{name}" to "{r}"')
            await conn.execute(f'grant usage on schema public to "{r}"')
            await conn.execute(f'grant select on all tables in schema public to "{r}"')
        finally:
            await conn.close()
        try:
            rd = pg["reader"]
            ex = PostgresExecutor(PostgresConfig(pg["host"], pg["port"], name, rd["user"], rd["password"], ssl="disable"), "s", tmp_path / "res")
            await learn_project(ex, "s", proj)
        finally:
            adm = await admin(pg)
            try:
                await adm.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = $1", name)
                await adm.execute(f'drop database if exists "{name}"')
            finally:
                await adm.close()
    else:
        src = FakeFiles()
        src.con.execute("drop table orders")
        src.con.execute("drop table customers")
        for stmt in statements():
            src.con.execute(stmt)
        await learn_project(src, "local", proj)
    return KnowledgeStore(proj)


def version_facts(st, table):
    return [f for f in st.facts() if f.table.endswith("." + table) and f.kind is FactKind.KEY and f.data.get("version")]


def version_questions(st, table):
    return [q for q in st._questions if q.kind == "row_versions" and q.table.endswith("." + table)]  # noqa: SLF001


async def test_versions_are_found_whatever_the_row_key_type_share_and_name(learned) -> None:
    for table, kw in POSITIVE.items():
        found = version_facts(learned, table)
        assert found, (table, kw)
        assert found[0].data["version"] == kw.get("name", "version") and set(found[0].data["entity"]) == {"person_id", "month", "kind"}


async def test_a_neutral_counter_without_a_date_is_a_question_not_silence(learned) -> None:
    assert not version_facts(learned, "v_neutral")
    (q,) = version_questions(learned, "v_neutral")
    assert set(q.option_ids) == {"yes", "no", "other"}


async def test_line_numbers_floors_quarters_and_marks_are_not_versions(learned) -> None:
    for table in ("n_lines", "n_floors", "n_quarters", "n_marks"):
        assert not version_facts(learned, table), table
        assert not version_questions(learned, table), table
