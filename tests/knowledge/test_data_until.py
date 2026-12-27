"""Точный последний день главной даты для службы: не в знаниях и не в описании для агента; заглушка и скрытая колонка не в счёт."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from analyst.knowledge import KnowledgeStore, learn_project

sys.path.insert(0, str(Path(__file__).parent))
from test_learn_failure import FakeFiles  # noqa: E402

pytestmark = pytest.mark.anyio


def source(*setup: str) -> FakeFiles:
    f = FakeFiles()
    f.con.execute("drop table orders")
    f.con.execute("drop table customers")
    for sql in setup:
        f.con.execute(sql)
    return f


async def learn(tmp_path, *setup: str):
    proj = tmp_path / "p"
    await learn_project(source(*setup), "local", proj)
    return proj


async def test_three_rows_a_year_and_one_record_on_the_last_day(tmp_path) -> None:
    proj = await learn(tmp_path, "create table t as select * from (values (1, date '2024-01-10'), (2, date '2024-06-02'), (3, date '2024-12-30')) v(id, dt)")
    st = KnowledgeStore(proj)
    assert st.data_until("main.t") == "2024-12-30" and st.data_until() == "2024-12-30" and st.data_until("t") == "2024-12-30"
    shown = next(f.text for f in st.facts("main.t") if f.kind.value == "date")
    assert "2024-12-30" not in shown  # в знаниях край огрублён, как и раньше
    # точной даты нет ни в файлах знаний, ни в кратком описании для агента
    for p in (proj / "knowledge").rglob("*"):
        if p.is_file():
            assert "2024-12-30" not in p.read_text(encoding="utf8"), p
    assert "2024-12-30" not in st.brief()


async def test_far_future_stub_is_not_the_last_day(tmp_path) -> None:
    proj = await learn(tmp_path, "create table t as select * from (values (1, date '2024-03-01'), (2, date '2024-09-15'), (3, date '9999-12-31')) v(id, dt)")
    assert KnowledgeStore(proj).data_until() == "2024-09-15"  # наибольшая ниже заглушки
    only = tmp_path / "only"
    await learn_project(source("create table t as select * from (values (1, date '9999-12-31'), (2, date '9999-12-31')) v(id, dt)"), "local", only)
    assert KnowledgeStore(only).data_until() is None


async def test_hidden_date_column_is_not_counted(tmp_path) -> None:
    proj = await learn(
        tmp_path,
        "create table a as select * from (values (1, date '2024-02-01'), (2, date '2024-05-05')) v(id, d1)",
        "create table b as select * from (values (1, date '2025-01-20'), (2, date '2025-02-02')) v(id, d2)",
    )
    assert KnowledgeStore(proj).data_until() == "2025-02-02"
    st = KnowledgeStore(proj, hidden={"main.b.d2"})
    assert st.data_until("main.b") is None and st.data_until() == "2024-05-05"


async def test_old_project_without_the_exact_date_gives_none(tmp_path) -> None:
    proj = await learn(tmp_path, "create table t as select * from (values (1, date '2024-01-10'), (2, date '2024-12-30')) v(id, dt)")
    (proj / ".local" / "data_until.json").unlink()
    assert KnowledgeStore(proj).data_until() is None  # не огрублённая строка «2024»
