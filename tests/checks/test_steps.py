"""Шаг читает другой шаг: свойства колонок результата шага выводятся из его SQL (`with_steps`).

Пары шагов на данных DuckDB: ответ Б сверяется с прямым расчётом, а проверки — с этим сравнением. Проверки молчат
ровно тогда, когда Б дал то же число, что прямой расчёт; где вывести нечего — «не проверено».
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import duckdb
import pytest

from analyst.checks import SqlChecker, StepDef, with_steps
from analyst.checks.evaluate import CaseKnowledge
from analyst.contracts import Author, CheckRequest, CheckState, Column, Fact, FactKind, FactStatus, Query, Table

IDS = ("Ч-02", "Ч-03", "Ч-08", "Ч-09", "Ч-10", "Ч-14", "Ч-15")


def _f(i: str, t: str, kind: FactKind, text: str, data: dict, st: FactStatus = FactStatus.CONFIRMED) -> Fact:
    return Fact(i, t, kind, text, data, st, affects_numbers=True)


TABLES = (
    Table("clinic.operation", (
        Column("op_id", "bigint"), Column("performed_on", "date"), Column("surgeon_id", "integer"),
        Column("patient_id", "bigint"), Column("fee", "numeric(12,2)"), Column("currency", "text"),
    )),
    Table("clinic.bed_census", (Column("census_date", "date"), Column("ward_id", "integer"), Column("beds", "integer"))),
)
FACTS = (
    _f("o-1", "clinic.operation", FactKind.KEY, "Операция уникальна", {"columns": ["op_id"], "unique": True}),
    _f("o-2", "clinic.operation", FactKind.DATE, "Главная дата — день операции", {"column": "performed_on", "role": "main"}),
    _f("o-3", "clinic.operation", FactKind.UNIT, "Валюта гонорара в currency", {"column": "fee", "unit_column": "currency"}),
    _f("b-1", "clinic.bed_census", FactKind.KEY, "Срез — дата и отделение", {"columns": ["census_date", "ward_id"], "unique": True}),
    _f("b-2", "clinic.bed_census", FactKind.DATE, "Дата среза", {"column": "census_date", "role": "main"}),
    _f("b-3", "clinic.bed_census", FactKind.MEASURE, "Койки на дату нельзя складывать по датам",
       {"name": "beds", "sql": "beds", "table": "clinic.bed_census", "date": "census_date", "additive": "не по времени"}),
)
BASE = CaseKnowledge(TABLES, FACTS)

OPS = [  # op_id, дата, хирург, пациент, гонорар, валюта
    (1, "2026-01-05", 1, 10, 100, "KZT"), (2, "2026-01-20", 1, 11, 200, "KZT"), (3, "2026-02-03", 2, 10, 300, "USD"),
    (4, "2026-02-10", 2, 12, 50, "KZT"), (5, "2026-02-15", 1, 11, 70, "USD"), (6, "2026-03-01", 3, 10, 400, "KZT"),
    (7, "2026-03-09", 3, 13, 90, "KZT"), (8, "2026-03-12", 2, 12, 60, "USD"),
]
BEDS = [("2026-01-01", 1, 10), ("2026-01-01", 2, 20), ("2026-02-01", 1, 12), ("2026-02-01", 2, 18)]

STEPS = {
    "ops_by_month": "SELECT date_trunc('month', performed_on) AS month, count(*) AS n FROM clinic.operation GROUP BY 1",
    "patients_by_month": "SELECT date_trunc('month', performed_on) AS month, count(DISTINCT patient_id) AS p FROM clinic.operation GROUP BY 1",
    "avg_fee": "SELECT surgeon_id, avg(fee) AS a FROM clinic.operation WHERE currency = 'KZT' GROUP BY surgeon_id",
    "fee_by_currency": "SELECT currency, sum(fee) AS s FROM clinic.operation GROUP BY currency",
    "fee_kzt": "SELECT surgeon_id, sum(fee) AS s FROM clinic.operation WHERE currency = 'KZT' GROUP BY surgeon_id",
    "beds_by_date": "SELECT census_date, sum(beds) AS b FROM clinic.bed_census GROUP BY census_date",
    "beds_on_day": "SELECT ward_id, sum(beds) AS b FROM clinic.bed_census WHERE census_date = DATE '2026-02-01' GROUP BY ward_id",
    "doubled": "SELECT surgeon_id, sum(fee * 2) AS d FROM clinic.operation GROUP BY surgeon_id",
    "ops_total": "SELECT sum(n) AS n FROM ops_by_month",
    "lowest_fee": "SELECT surgeon_id, min(fee) AS lo FROM clinic.operation WHERE currency = 'KZT' GROUP BY surgeon_id",
    "fee_by_surgeon_cur": "SELECT surgeon_id, currency, sum(fee) AS s FROM clinic.operation GROUP BY surgeon_id, currency",
}

SILENT, WARN, UNSURE = "silent", "warn", "unsure"
CASES = [
    # (имя, Б, прямой расчёт, ожидание)
    ("count_summed", "SELECT sum(n) FROM ops_by_month", "SELECT count(*) FROM clinic.operation", SILENT),
    ("count_chain", "SELECT sum(n) FROM ops_total", "SELECT count(*) FROM clinic.operation", SILENT),
    ("count_distinct_summed", "SELECT sum(p) FROM patients_by_month", "SELECT count(DISTINCT patient_id) FROM clinic.operation", WARN),
    ("avg_summed", "SELECT sum(a) FROM avg_fee", "SELECT avg(fee) FROM clinic.operation WHERE currency = 'KZT'", WARN),
    ("avg_of_avg", "SELECT avg(a) FROM avg_fee", "SELECT avg(fee) FROM clinic.operation WHERE currency = 'KZT'", WARN),
    ("count_distinct_ok_when_single_group", "SELECT max(p) FROM patients_by_month", "SELECT max(p) FROM (SELECT count(DISTINCT patient_id) AS p FROM clinic.operation GROUP BY date_trunc('month', performed_on)) t", SILENT),
    ("currencies_mixed", "SELECT sum(s) FROM fee_by_currency", "SELECT sum(fee) FROM clinic.operation WHERE currency = 'KZT'", WARN),
    ("currency_filtered", "SELECT sum(s) FROM fee_by_currency WHERE currency = 'KZT'", "SELECT sum(fee) FROM clinic.operation WHERE currency = 'KZT'", SILENT),
    ("currency_grouped", "SELECT currency, sum(s) FROM fee_by_currency GROUP BY currency", "SELECT currency, sum(fee) FROM clinic.operation GROUP BY currency", SILENT),
    ("currency_pinned_in_step", "SELECT sum(s) FROM fee_kzt", "SELECT sum(fee) FROM clinic.operation WHERE currency = 'KZT'", SILENT),
    ("balance_over_dates", "SELECT sum(b) FROM beds_by_date", "SELECT sum(beds) FROM clinic.bed_census WHERE census_date = DATE '2026-02-01'", WARN),
    ("balance_one_date", "SELECT sum(b) FROM beds_by_date WHERE census_date = DATE '2026-02-01'", "SELECT sum(beds) FROM clinic.bed_census WHERE census_date = DATE '2026-02-01'", SILENT),
    ("balance_pinned_in_step", "SELECT sum(b) FROM beds_on_day", "SELECT sum(beds) FROM clinic.bed_census WHERE census_date = DATE '2026-02-01'", SILENT),
    ("sum_of_minimums", "SELECT sum(lo) FROM lowest_fee", "SELECT sum(fee) FROM clinic.operation WHERE currency = 'KZT'", WARN),
    ("max_of_minimums", "SELECT max(lo) FROM lowest_fee", "SELECT max(m) FROM (SELECT min(fee) AS m FROM clinic.operation WHERE currency = 'KZT' GROUP BY surgeon_id) t", SILENT),
    ("not_derivable", "SELECT sum(d) FROM doubled", "SELECT sum(fee * 2) FROM clinic.operation", UNSURE),
    ("join_on_grain", "SELECT sum(o.fee) FROM clinic.operation o JOIN fee_by_currency f ON f.currency = o.currency WHERE o.currency = 'KZT'", "SELECT sum(fee) FROM clinic.operation WHERE currency = 'KZT'", SILENT),
    ("join_on_full_grain", "SELECT sum(o.fee) FROM clinic.operation o JOIN fee_by_surgeon_cur f ON f.surgeon_id = o.surgeon_id AND f.currency = o.currency WHERE o.currency = 'KZT'", "SELECT sum(fee) FROM clinic.operation WHERE currency = 'KZT'", SILENT),
    ("join_on_part_of_grain", "SELECT sum(o.fee) FROM clinic.operation o JOIN fee_by_surgeon_cur f ON f.surgeon_id = o.surgeon_id WHERE o.currency = 'KZT'", "SELECT sum(fee) FROM clinic.operation WHERE currency = 'KZT'", WARN),
]


def duck() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE SCHEMA clinic")
    con.execute("CREATE TABLE clinic.operation (op_id BIGINT, performed_on DATE, surgeon_id INTEGER, patient_id BIGINT, fee DECIMAL(12,2), currency VARCHAR)")
    con.execute("CREATE TABLE clinic.bed_census (census_date DATE, ward_id INTEGER, beds INTEGER)")
    for row in OPS:
        con.execute("INSERT INTO clinic.operation VALUES (?, ?, ?, ?, ?, ?)", row)
    for row in BEDS:
        con.execute("INSERT INTO clinic.bed_census VALUES (?, ?, ?)", row)
    for name in ("ops_by_month", "patients_by_month", "avg_fee", "fee_by_currency", "fee_kzt", "beds_by_date",
                 "beds_on_day", "doubled", "fee_by_surgeon_cur", "ops_total", "lowest_fee"):
        con.execute(f"CREATE VIEW {name} AS {STEPS[name]}")
    return con


def norm(rows: list) -> list:
    def one(v):
        if isinstance(v, (Decimal, float)):
            return round(float(v), 6)
        return v if not isinstance(v, date) else v.isoformat()
    return sorted(tuple(one(v) for v in row) for row in rows)


def states(sql: str) -> dict[str, CheckState]:
    knowledge = with_steps(BASE, {n: StepDef(n, s, title=f"Шаг {n}") for n, s in STEPS.items()})
    request = CheckRequest(Query(sql, "local", Author.AGENT), knowledge)
    return {f.id: f.result for f in SqlChecker(None, ids=IDS).check_text(request)}


@pytest.mark.parametrize("name,second,direct,expect", CASES, ids=[c[0] for c in CASES])
def test_pair_of_steps_against_direct_calculation(name: str, second: str, direct: str, expect: str) -> None:
    con = duck()
    got, want = norm(con.execute(second).fetchall()), norm(con.execute(direct).fetchall())
    st = states(second)
    clean = all(r is CheckState.CLEAN for r in st.values())
    if expect == SILENT:
        assert got == want, f"{name}: данные не совпали, пример неверен"
        assert clean, f"{name}: число верно, а проверки сработали: {st}"
    elif expect == WARN:
        assert got != want, f"{name}: данные совпали случайно, пример ничего не доказывает"
        assert any(r in (CheckState.WARNING, CheckState.BLOCKED) for r in st.values()), f"{name}: число неверно, а проверки молчат: {st}"
    else:
        assert CheckState.NOT_CHECKED in st.values() and not any(
            r in (CheckState.WARNING, CheckState.BLOCKED) for r in st.values()
        ), f"{name}: ждали «не проверено»: {st}"


def messages(sql: str, steps: dict[str, StepDef]) -> dict[str, str]:
    request = CheckRequest(Query(sql, "local", Author.AGENT), with_steps(BASE, steps))
    return {f.id: f.message for f in SqlChecker(None, ids=IDS).check_text(request)}


def test_step_name_in_texts_is_replaceable_by_the_title() -> None:
    steps = {n: StepDef(n, s, title=f"Название {n}") for n, s in STEPS.items()}
    msg = messages("SELECT sum(d) FROM doubled", steps)["Ч-08"]
    assert "шаг «Название doubled»" in msg and "колонка d" in msg
    bare = {n: StepDef(n, s) for n, s in STEPS.items()}
    assert "шаг «doubled»" in messages("SELECT sum(d) FROM doubled", bare)["Ч-08"]


def test_unparsed_or_missing_step_is_not_checked_as_before() -> None:
    steps = {"broken": StepDef("broken", "SELECT FROM WHERE")}
    request = CheckRequest(Query("SELECT sum(n) FROM broken", "local", Author.AGENT), with_steps(BASE, steps))
    st = {f.id: f.result for f in SqlChecker(None, ids=IDS).check_text(request)}
    assert st["Ч-08"] is CheckState.NOT_CHECKED and st["Ч-09"] is CheckState.NOT_CHECKED


def test_step_facts_are_in_the_documented_format() -> None:
    kn = with_steps(BASE, {n: StepDef(n, s) for n, s in STEPS.items()})
    facts = {f.id: f for f in kn.facts("fee_by_currency")}
    kinds = {f.kind for f in facts.values()}
    assert {FactKind.KEY, FactKind.UNIT, FactKind.TABLE} <= kinds
    unit = next(f for f in facts.values() if f.kind is FactKind.UNIT)
    assert unit.data == {"column": "s", "unit_column": "currency"} and unit.status is FactStatus.CONFIRMED
    key = next(f for f in facts.values() if f.kind is FactKind.KEY)
    assert key.data["columns"] == ["currency"]
    counts = [f for f in kn.facts("ops_by_month") if f.kind is FactKind.MEASURE]
    assert counts and counts[0].data["additive"] == "да" and counts[0].data["derived"] == "count"
    distinct = [f for f in kn.facts("patients_by_month") if f.kind is FactKind.MEASURE]
    assert distinct[0].data["additive"] == "нет"
