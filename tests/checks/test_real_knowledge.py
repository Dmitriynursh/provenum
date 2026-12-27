"""Проверки на знаниях, полученных изучением настоящей базы (learn), и на ответах человека через `KnowledgeStore.answer`.

Факты в других тестах собраны вручную и о настоящих именах полей не знают: здесь поле, которое читает проверка, приходит от ядра.
Нужен учебный сервер (.local/pg.json); без него тесты пропускаются с причиной.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from analyst.checks import SqlChecker
from analyst.contracts import Author, CheckRequest, CheckState, KnowledgeMode, Query
from analyst.knowledge import KnowledgeStore, learn_project
from analyst.guard import SqlGuard
from analyst.sources import PostgresConfig, PostgresExecutor

from .conftest import _admin

pytestmark = pytest.mark.anyio

SCHEMA = """
create table public.rentals (rental_id int, ride_date date, station int, amount numeric(10,2));
insert into public.rentals select g, date '2026-01-01' + (g % 40), 1 + g % 5, 10 + (g % 4) * 10 from generate_series(1, 300) g;
insert into public.rentals select g, date '2026-01-01' + (g % 40), 1 + g % 5, 10 + (g % 4) * 10 from generate_series(1, 30) g;
create table public.sales_2025 (sale_id int primary key, sold_on date, region text, amount numeric(10,2));
insert into public.sales_2025 select g, date '2025-01-01' + g, 'r' || (g % 4), 10 + g % 7 from generate_series(1, 200) g;
create table public.payments (pay_id int primary key, paid_on date, amount numeric(12,2), currency char(3), client int);
insert into public.payments select g, date '2026-01-01' + g % 60, 100 + (g % 3) * 100, (array['KZT','USD','EUR'])[1 + g % 3], 1 + g % 20 from generate_series(1, 300) g;
create table public.fx_rates (currency char(3) primary key, rate numeric(12,4));
insert into public.fx_rates values ('KZT', 1), ('USD', 470), ('EUR', 510);
create table public.ops (op_id int primary key, op_date date, cur char(3), qty int);
insert into public.ops select g, date '2026-01-01' + (g % 90), (array['USD','EUR'])[1 + g % 2], 1 + g % 5 from generate_series(1, 400) g;
create table public.rates (cur char(3), rate_date date, rate numeric(12,4));
insert into public.rates select c, date '2026-01-01' + d * 15, 400 + d * 10 + (case when c = 'EUR' then 100 else 0 end)
from (values ('USD'), ('EUR')) v(c), generate_series(0, 6) d;
create table public.attempts (student int, course int, attempt_no int, score int, student_name text, grp text, taken date);
insert into public.attempts select s, 1 + s % 3, a, 40 + (s * a) % 50, 'student ' || s, 'g' || (s % 4), date '2026-01-01' + s + a * 10
from generate_series(1, 120) s, generate_series(1, 3) a where a <= 1 + s % 3;
create table public.orders_state (order_id int primary key, status text, amount numeric(10,2), made_on date);
insert into public.orders_state select g, (array['paid','paid','paid','paid','paid','paid','paid','shipped','shipped','cancelled'])[1 + g % 10], g, date '2026-01-01' + g % 60 from generate_series(1, 400) g;
create table public.clients (client_id int primary key, cname text, region text);
insert into public.clients select g, 'client ' || g, (array['North','South','East'])[1 + g % 3] from generate_series(1, 40) g;
create table public.client_sales (sale_id int primary key, client_id int, amount numeric(12,2), sold_on date);
insert into public.client_sales select g, case when g <= 14 then null when g <= 31 then 900 + g else 1 + g % 40 end, 100 + (g % 7) * 10, date '2026-01-01' + g % 50 from generate_series(1, 200) g;
create table public.shipments (ship_id int primary key, weight numeric(12,3), unit text, sent_on date);
insert into public.shipments select g, case when g % 3 = 0 then 500 + g else 2 + (g % 9) end, case when g % 3 = 0 then 'g' else 'kg' end, date '2026-01-01' + g % 30 from generate_series(1, 150) g;
create table public.sales_2025_reload (sale_id int primary key, sold_on date, region text, amount numeric(10,2));
insert into public.sales_2025_reload select g, date '2025-01-01' + g, 'r' || (g % 4), 10 + g % 7 from generate_series(101, 300) g;
"""


@pytest.fixture
async def project(pg: dict, tmp_path: Path) -> AsyncIterator[tuple[Path, PostgresExecutor]]:
    name = f"t_chk_{uuid.uuid4().hex[:12]}"
    adm = await _admin(pg)
    try:
        await adm.execute(f'create database "{name}"')
    finally:
        await adm.close()
    conn = await _admin(pg, name)
    try:
        await conn.execute(SCHEMA)
        await conn.execute("analyze")
        r = pg["reader"]["user"]
        await conn.execute(f'grant connect on database "{name}" to "{r}"')
        await conn.execute(f'grant usage on schema public to "{r}"')
        await conn.execute(f'grant select on all tables in schema public to "{r}"')
    finally:
        await conn.close()
    r = pg["reader"]
    executor = PostgresExecutor(PostgresConfig(pg["host"], pg["port"], name, r["user"], r["password"], ssl="disable"), "s", tmp_path / "res", SqlGuard())
    root = tmp_path / "proj"
    try:
        sql = tmp_path / "sql"
        sql.mkdir()
        for i, text in enumerate([
            "select sum(amount) from public.orders_state where status <> 'cancelled'",
            "select count(*) from public.orders_state where status <> 'cancelled'",
            "select max(amount) from public.orders_state where status <> 'cancelled' and amount > 5",
            "select count(*) from public.orders_state where status = 'archived'",
            "select sum(amount) from public.orders_state where status = 'archived'",
        ]):
            (sql / f"q{i}.sql").write_text(text, encoding="utf-8")
        await learn_project(executor, "s", root, sql_dir=sql)
        yield root, executor
    finally:
        adm = await _admin(pg)
        try:
            await adm.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = $1", name)
            await adm.execute(f'drop database if exists "{name}"')
        finally:
            await adm.close()


def verdict(root: Path, sql: str, check_id: str = "Ч-02"):
    store = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    request = CheckRequest(Query(sql, "s", Author.AGENT), store)
    return {f.id: f for f in SqlChecker(None, ids=(check_id,)).check_text(request)}[check_id]


def answer(root: Path, kind: str, option: str) -> None:
    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    ids = [x.id for x in st.questions() if x.kind == kind] or [k for k, a in st.answers().items() if a["kind"] == kind]
    assert len(ids) == 1, (kind, ids)
    st.answer(ids[0], option)


def table_facts(st, table: str):
    return [f for f in st.facts(table) if f.kind.value == "table" and "duplicate_rows" in f.data]


RAW = "SELECT COUNT(*), SUM(amount) FROM public.rentals"
DISTINCT = "SELECT COUNT(*), SUM(amount) FROM (SELECT DISTINCT * FROM public.rentals)"


async def test_learned_repeats_and_their_answers_reach_the_check(project) -> None:
    root, _ = project
    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    (fact,) = table_facts(st, "public.rentals")
    assert fact.data["duplicate_rows"] == 30 and fact.data["key_after_dedup"] == [["rental_id"]]
    assert verdict(root, RAW).message.key == "dup_rows"
    answer(root, "duplicate_rows", "keep")  # повторы допустимы
    f = verdict(root, RAW)
    assert f.result is CheckState.CLEAN and f.evidence["decisions"][0]["answer"] == "count_all"
    assert verdict(root, DISTINCT).message.key == "dup_removed_answer"
    answer(root, "duplicate_rows", "dedupe")  # считать один раз
    assert verdict(root, RAW).message.key == "dup_rows_answer"
    assert verdict(root, DISTINCT).result is CheckState.CLEAN


async def test_learned_key_after_dedup_proves_row_number_only_when_verified(project) -> None:
    root, _ = project
    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    (fact,) = table_facts(st, "public.rentals")
    status = fact.data["key_after_dedup_status"]
    rn = "SELECT SUM(amount) FROM (SELECT *, row_number() OVER (PARTITION BY rental_id ORDER BY ride_date) AS rn FROM public.rentals) WHERE rn = 1"
    f = verdict(root, rn)
    assert f.result is (CheckState.CLEAN if status == "verified" else CheckState.NOT_CHECKED), (status, f.message)


async def test_learned_sibling_tables_and_the_union_answer(project) -> None:
    root, _ = project
    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    sib = [f for f in st.facts("public.sales_2025") if "sibling" in f.data]
    assert sib and sib[0].data["sibling"] == "public.sales_2025_reload" and sib[0].data["overlap_rows"] == 100
    union_all = "SELECT SUM(amount) FROM (SELECT * FROM public.sales_2025 UNION ALL SELECT * FROM public.sales_2025_reload)"
    union = union_all.replace("UNION ALL", "UNION")
    assert verdict(root, union_all).message.key == "dup_overlap" and verdict(root, union).result is CheckState.CLEAN
    answer(root, "table_sibling", "distinct")
    assert verdict(root, union_all).message.key == "dup_overlap_answer" and verdict(root, union).result is CheckState.CLEAN
    answer(root, "table_sibling", "all")
    f = verdict(root, union_all)
    assert f.result is CheckState.CLEAN and f.evidence["decisions"][0]["kind"] == "union"


async def test_rejected_sibling_answer_is_a_note_in_the_passport(project) -> None:
    from analyst.checks import build_passport
    from analyst.checks.evaluate import make_result

    root, _ = project
    answer(root, "table_sibling", "no")  # «нет, это разные данные»: факт отклонён
    union_all = "SELECT SUM(amount) AS s FROM (SELECT * FROM public.sales_2025 UNION ALL SELECT * FROM public.sales_2025_reload)"
    f = verdict(root, union_all)
    assert f.result is CheckState.CLEAN and f.evidence["decisions"][0]["kind"] == "different"
    store = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    passport = build_passport(make_result(Query(union_all, "s", Author.AGENT), column="s"), "s", (f,), store)
    assert any(getattr(a, "key", "") == "pass_different_decision" for a in passport.assumptions)


MIXED = "SELECT SUM(amount) FROM public.payments"
SEPARATE = "SELECT currency, SUM(amount) FROM public.payments GROUP BY currency"
PINNED = "SELECT SUM(amount) FROM public.payments WHERE currency = 'KZT'"
CONVERTED = "SELECT SUM(p.amount * f.rate) FROM public.payments p JOIN public.fx_rates f ON f.currency = p.currency"


async def test_learned_currency_answers_decide_what_matches(project) -> None:
    root, _ = project
    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    (unit,) = [f for f in st.facts("public.payments") if f.kind.value == "unit" and f.data.get("column") == "amount"]
    assert unit.data["unit_column"] == "currency"
    assert verdict(root, MIXED, "Ч-08").result is CheckState.WARNING and verdict(root, MIXED, "Ч-08").message.key == "unit_bad"
    for answer_option, policy in (("each", "separate"), ("convert", "convert"), ("as_is", "as_is")):
        answer(root, "currency", answer_option)
        f = {name: verdict(root, sql, "Ч-08") for name, sql in (("mixed", MIXED), ("separate", SEPARATE), ("pinned", PINNED), ("converted", CONVERTED))}
        if policy == "separate":
            assert f["mixed"].message.key == "unit_answer_separate_mixed" and f["converted"].message.key == "unit_answer_separate_convert"
            assert f["separate"].result is CheckState.CLEAN and f["pinned"].result is CheckState.CLEAN
        elif policy == "convert":
            assert f["mixed"].message.key == "unit_answer_convert_mixed" and f["separate"].message.key == "unit_answer_convert_separate"
            assert f["converted"].result is CheckState.CLEAN
        else:
            assert f["mixed"].result is CheckState.CLEAN and f["mixed"].evidence["decisions"][0] == {"kind": "currency", "table": "public.payments", "column": "amount", "answer": "as_is"}


async def test_learned_version_choice_answers_decide_which_query_is_right(project) -> None:
    root, _ = project
    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    (rel,) = [f for f in st.facts("public.ops") if f.kind.value == "relation" and f.data.get("only_with_date")]
    assert rel.data["versioned_by"] == ["rate_date"]
    head = "SELECT SUM(o.qty * r.rate) FROM public.ops o JOIN public.rates r ON r.cur = o.cur AND "
    at_date = head + "r.rate_date = (SELECT MAX(r2.rate_date) FROM public.rates r2 WHERE r2.cur = o.cur AND r2.rate_date <= o.op_date)"
    latest = head + "r.rate_date = (SELECT MAX(r2.rate_date) FROM public.rates r2 WHERE r2.cur = r.cur)"
    answer(root, "versioned_join", "latest")
    assert verdict(root, latest, "Ч-03").result is CheckState.CLEAN and verdict(root, at_date, "Ч-03").message.key == "vc_latest_but_at"
    answer(root, "versioned_join", "at:public.ops.op_date")
    assert verdict(root, at_date, "Ч-03").result is CheckState.CLEAN and verdict(root, latest, "Ч-03").message.key == "vc_at_but_latest"


async def test_learned_version_pick_answers_decide_which_query_is_right(project) -> None:
    root, _ = project
    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    qs = [(q.kind, q.table, q.option_ids) for q in st.questions() if q.table == "public.attempts"]
    (key,) = [f for f in st.facts("public.attempts") if f.kind.value == "key" and f.data.get("version")]
    last = "SELECT SUM(score) FROM public.attempts a WHERE attempt_no = (SELECT MAX(b.attempt_no) FROM public.attempts b WHERE b.student = a.student AND b.course = a.course)"
    every = "SELECT SUM(score) FROM public.attempts"
    # пока на вопрос не ответили, запрос без отбора версии «чисто» не получает
    assert verdict(root, every, "Ч-14").result is not CheckState.CLEAN
    assert verdict(root, every, "Ч-14").message.key in ("ver_version", "ver_unsure")
    answer(root, "row_versions", "last")
    assert verdict(root, last, "Ч-14").result is CheckState.CLEAN and verdict(root, every, "Ч-14").result is CheckState.WARNING
    answer(root, "row_versions", "all")
    assert verdict(root, every, "Ч-14").result is CheckState.CLEAN and verdict(root, last, "Ч-14").message.key == "vp_all_but_one"


async def test_learned_rules_and_their_answers(project) -> None:
    root, _ = project
    plain = "SELECT SUM(amount) FROM public.orders_state"
    kept = "SELECT SUM(amount) FROM public.orders_state WHERE status <> 'cancelled'"
    other_form = "SELECT SUM(amount) FROM public.orders_state WHERE status NOT IN ('cancelled')"
    paid_only = "SELECT SUM(amount) FROM public.orders_state WHERE status = 'paid'"
    archived = "SELECT SUM(amount) FROM public.orders_state WHERE status = 'archived'"
    assert verdict(root, plain, "Ч-14").result is CheckState.CLEAN  # без ответа правило ничего не требует
    answer(root, "state_filter", "always")
    assert verdict(root, plain, "Ч-14").message.key == "rule_missing" and verdict(root, kept, "Ч-14").result is CheckState.CLEAN
    assert verdict(root, other_form, "Ч-14").result is CheckState.NOT_CHECKED and verdict(root, paid_only, "Ч-14").result is CheckState.NOT_CHECKED
    answer(root, "state_filter", "not_always")
    assert verdict(root, plain, "Ч-14").result is CheckState.CLEAN
    answer(root, "filter_mismatch", "values_changed")
    assert verdict(root, archived, "Ч-14").message.key == "rule_stale" and verdict(root, plain, "Ч-14").result is CheckState.CLEAN
    answer(root, "filter_mismatch", "intended")
    f = verdict(root, archived, "Ч-14")
    assert f.result is CheckState.CLEAN and f.evidence["decisions"][0]["kind"] == "rule"


async def probed(root: Path, executor: PostgresExecutor, sql: str, check_id: str):
    from analyst.checks.evaluate import make_result

    store = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    query = Query(sql, "s", Author.AGENT)
    request = CheckRequest(query, store, result=make_result(query), probe=executor, seconds=30)
    return {f.id: f for f in await SqlChecker(None).check(request)}[check_id]


JOINED = "SELECT SUM(s.amount) FROM public.client_sales s JOIN public.clients c ON c.client_id = s.client_id"
LEFT = "SELECT SUM(s.amount) FROM public.client_sales s LEFT JOIN public.clients c ON c.client_id = s.client_id"
IN_FORM = "SELECT SUM(amount) FROM public.client_sales WHERE client_id IN (SELECT client_id FROM public.clients)"


async def test_lost_rows_are_counted_exactly_and_answers_decide_the_state(project) -> None:
    root, executor = project
    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    (rel,) = [f for f in st.facts("public.client_sales") if f.kind.value == "relation" and f.data.get("to") == "public.clients"]
    assert rel.data["dangling_rows"] == 17
    # знания без исполнителя: 17 найденных и пустые ключи
    f = verdict(root, JOINED, "Ч-04")
    assert f.result is CheckState.WARNING and f.message.key == "lost_known"
    # с исполнителем: 17 с кодом, которого нет, и 14 пустых, и сумма потерянного
    f = await probed(root, executor, JOINED, "Ч-04")
    assert f.result is CheckState.WARNING and f.message.params["rows"] == 31 and f.message.params["of"] == 200
    all_sum = float((await executor_value(executor, "SELECT SUM(amount) FROM public.client_sales")))
    joined_sum = float((await executor_value(executor, JOINED)))
    from decimal import Decimal

    assert abs(float(f.message.params["sum"]) - (all_sum - joined_sum)) < 0.01 and f.message.key == "lost_proven_sum"
    exact = Decimal(str(await executor_value(executor, "SELECT SUM(amount) FROM public.client_sales WHERE client_id IS NULL OR client_id > 900")))
    assert Decimal(f.message.params["sum"]) == exact  # без float: сумма как есть
    from analyst.text import dec

    assert f.message.render("ru").count(dec("ru", exact)) == 1 and f.message.render("en").count(dec("en", exact)) == 1
    by_name = "SELECT SUM(s.amount) FROM public.client_sales s JOIN public.clients c ON c.client_id = s.client_id WHERE c.cname = 'client 3'"
    not_by_name = by_name.replace("c.cname = 'client 3'", "c.cname <> 'client 3'")
    filtered = await probed(root, executor, by_name, "Ч-04")
    assert filtered.result is CheckState.CLEAN and filtered.evidence["decisions"][0]["kind"] == "dangling_filtered" and filtered.evidence["decisions"][0]["rows"] == 31
    assert (await probed(root, executor, not_by_name, "Ч-04")).result is CheckState.WARNING
    left_filtered = "SELECT SUM(s.amount) FROM public.client_sales s LEFT JOIN public.clients c ON c.client_id = s.client_id WHERE c.cname = 'client 3'"
    assert (await probed(root, executor, left_filtered, "Ч-05")).message.key == "turned_inner_positive"
    assert (await probed(root, executor, LEFT, "Ч-04")).result is CheckState.CLEAN
    assert (await probed(root, executor, IN_FORM, "Ч-04")).result is CheckState.CLEAN
    answer(root, "dangling_rows", "keep")
    assert (await probed(root, executor, JOINED, "Ч-04")).message.key == "lost_keep"
    answer(root, "dangling_rows", "data_error")
    assert (await probed(root, executor, JOINED, "Ч-04")).message.key == "lost_data_error"
    answer(root, "dangling_rows", "exclude")
    f = await probed(root, executor, JOINED, "Ч-04")
    assert f.result is CheckState.CLEAN and f.evidence["decisions"][0]["rows"] == 31


async def executor_value(executor: PostgresExecutor, sql: str):
    from analyst.contracts import Limits

    result = await executor.run(Query(sql, "s", Author.CHECK), Limits(seconds=20, rows=5))
    return next(iter((await executor.read(result.ref, 0, 1))[0].values()))


async def test_learned_mixed_units_question_and_the_answer_reach_the_check(project) -> None:
    root, _ = project
    plain = "SELECT SUM(weight) FROM public.shipments"
    per_unit = "SELECT unit, SUM(weight) FROM public.shipments GROUP BY unit"
    pinned = "SELECT SUM(weight) FROM public.shipments WHERE unit = 'kg'"
    converted = "SELECT SUM(CASE WHEN unit = 'g' THEN weight / 1000 WHEN unit = 'kg' THEN weight END) FROM public.shipments"
    f = verdict(root, plain, "Ч-08")
    assert f.result is CheckState.WARNING and f.message.key == "unit_bad"  # без ответа и без отбора по единице сумма не чистая
    assert verdict(root, per_unit, "Ч-08").result is CheckState.CLEAN and verdict(root, pinned, "Ч-08").result is CheckState.CLEAN
    answer(root, "mixed_units", "separate")
    assert verdict(root, plain, "Ч-08").message.key == "unit_answer_separate_mixed" and verdict(root, per_unit, "Ч-08").result is CheckState.CLEAN
    assert verdict(root, converted, "Ч-08").message.key == "unit_answer_separate_convert"
    answer(root, "mixed_units", "convert")
    assert verdict(root, plain, "Ч-08").message.key == "unit_answer_convert_mixed" and verdict(root, converted, "Ч-08").result is CheckState.CLEAN
    assert verdict(root, per_unit, "Ч-08").message.key == "unit_answer_convert_separate"
    answer(root, "mixed_units", "as_is")
    f = verdict(root, plain, "Ч-08")
    assert f.result is CheckState.CLEAN and f.evidence["decisions"][0]["answer"] == "as_is"


async def test_findings_that_wait_for_an_answer_name_the_core_question(project) -> None:
    """В находке, которая ждёт ответа человека, evidence["question"] — настоящий номер вопроса ядра (окно покажет его тут же)."""
    root, executor = project
    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    ids = {q.kind: q.id for q in st.questions()}
    assert verdict(root, RAW, "Ч-02").evidence["question"] == ids["duplicate_rows"]
    assert verdict(root, MIXED, "Ч-08").evidence["question"] == ids["currency"]
    assert verdict(root, "SELECT SUM(weight) FROM public.shipments", "Ч-08").evidence["question"] == ids["mixed_units"]
    every = "SELECT SUM(score) FROM public.attempts"
    assert verdict(root, every, "Ч-14").evidence["question"] == ids["row_versions"]
    assert (await probed(root, executor, JOINED, "Ч-04")).evidence["question"] == ids["dangling_rows"]
    plain_join = "SELECT SUM(o.qty * r.rate) FROM public.ops o JOIN public.rates r ON r.cur = o.cur"
    assert verdict(root, plain_join, "Ч-03").evidence["question"] == ids["versioned_join"]
    answer(root, "currency", "each")
    assert "question" not in verdict(root, MIXED, "Ч-08").evidence  # человек уже ответил: вопроса в находке нет
