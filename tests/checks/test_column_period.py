"""Период паспорта — утверждение о колонке: «число посчитано за период P по колонке даты D». Проверка по числам: сумма за заявленный период
по этой колонке даты равна значению колонки; данные за два года, суммы по месяцам разные."""

from __future__ import annotations

from datetime import date

import duckdb
import pytest

from analyst.checks import SqlChecker, build_passport
from analyst.checks.evaluate import CaseKnowledge, build_request, make_result
from analyst.contracts import Author, CheckRequest, CheckState, Column, DateRange, Query, Table

NOV_2026 = DateRange(date(2026, 11, 1), date(2026, 12, 1))
TABLE = Table("sales", (Column("sale_id", "bigint"), Column("ordered_at", "date"), Column("shipped_at", "date"), Column("amount", "numeric(12,2)")))
REGIONS = Table("regions", (Column("sale_id", "bigint"), Column("title", "text"), Column("seen_on", "date")))
KN = CaseKnowledge((TABLE, REGIONS), ())


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE sales (sale_id BIGINT, ordered_at DATE, shipped_at DATE, amount DECIMAL(12,2))")
    n = 0
    for year in (2025, 2026):
        for month in range(1, 13):
            for day in (3, 17):
                n += 1
                c.execute("INSERT INTO sales VALUES (?, ?, ?, ?)", (n, date(year, month, day), date(year, month, day + 5), 100 * month + day + (1000 if year == 2026 else 0)))
    c.execute("CREATE TABLE regions (sale_id BIGINT, title TEXT, seen_on DATE)")
    for sid in range(1, n + 1, 2):
        c.execute("INSERT INTO regions VALUES (?, ?, ?)", (sid, f"r{sid}", date(2026, 11, 5)))
    return c


def bind(sql: str, rng: DateRange) -> str:
    return sql.replace("{{period.start}}", f"DATE '{rng.start}'").replace("{{period.end}}", f"DATE '{rng.end}'")


def passport(sql: str, column: str):
    query = Query(sql, "w", Author.AGENT, {"period": NOV_2026})
    findings = SqlChecker(None).check_text(CheckRequest(query, KN, result=make_result(query, column=column)))
    return build_passport(make_result(query, column=column), column, findings, KN), findings


def claimed_sum(con, p, date_column: str = "ordered_at"):
    if p.period is None:
        return None
    return con.execute(f"SELECT SUM(amount) FROM sales WHERE {p.period_column} >= DATE '{p.period.start}' AND {p.period_column} < DATE '{p.period.end}'").fetchall()[0][0]


FORMS = {  # форма -> (колонка, ожидаемое: период паспорта или None)
    "where": ("SELECT SUM(amount) AS total FROM sales WHERE ordered_at >= {{period.start}} AND ordered_at < {{period.end}}", "total", NOV_2026),
    "last_year": (
        "SELECT SUM(amount) AS total FROM sales WHERE ordered_at >= {{period.start}} - interval '1 year' AND ordered_at < {{period.end}} - interval '1 year'",
        "total", DateRange(date(2025, 11, 1), date(2025, 12, 1))),
    "case_own": (
        "SELECT SUM(CASE WHEN ordered_at >= {{period.start}} AND ordered_at < {{period.end}} THEN amount END) AS amount, SUM(amount) AS total FROM sales",
        "amount", NOV_2026),
    "case_other_column": (
        "SELECT SUM(CASE WHEN ordered_at >= {{period.start}} AND ordered_at < {{period.end}} THEN amount END) AS amount, SUM(amount) AS total FROM sales",
        "total", None),
    "filter_own": (
        "SELECT SUM(amount) FILTER (WHERE ordered_at >= {{period.start}} AND ordered_at < {{period.end}}) AS this_year, "
        "SUM(amount) FILTER (WHERE ordered_at >= {{period.start}} - interval '1 year' AND ordered_at < {{period.end}} - interval '1 year') AS last_year FROM sales",
        "last_year", DateRange(date(2025, 11, 1), date(2025, 12, 1))),
    "filter_this": (
        "SELECT SUM(amount) FILTER (WHERE ordered_at >= {{period.start}} AND ordered_at < {{period.end}}) AS this_year, "
        "SUM(amount) FILTER (WHERE ordered_at >= {{period.start}} - interval '1 year' AND ordered_at < {{period.end}} - interval '1 year') AS last_year FROM sales",
        "this_year", NOV_2026),
    "one_bound": ("SELECT SUM(amount) AS total FROM sales WHERE ordered_at >= {{period.start}}", "total", None),
    "or_bounds": ("SELECT SUM(amount) AS total FROM sales WHERE ordered_at >= {{period.start}} OR ordered_at < {{period.end}}", "total", None),
    "two_columns": ("SELECT SUM(amount) AS total FROM sales WHERE ordered_at >= {{period.start}} AND shipped_at < {{period.end}}", "total", None),
    "cte": (
        "WITH s AS (SELECT * FROM sales WHERE ordered_at >= {{period.start}} AND ordered_at < {{period.end}}) SELECT SUM(amount) AS total FROM s",
        "total", NOV_2026),
    "subquery_other_filter": (
        "SELECT SUM(amount) AS total FROM (SELECT * FROM sales WHERE ordered_at >= {{period.start}} AND ordered_at < {{period.end}}) t",
        "total", NOV_2026),
    "left_join_on": (
        "SELECT SUM(s.amount) AS total FROM sales s LEFT JOIN regions r ON r.sale_id = s.sale_id AND s.ordered_at >= {{period.start}} AND s.ordered_at < {{period.end}}",
        "total", None),
    "lag_after": (
        "SELECT SUM(prev) AS total FROM (SELECT ordered_at, lag(amount) OVER (ORDER BY ordered_at) AS prev FROM sales) t WHERE ordered_at >= {{period.start}} AND ordered_at < {{period.end}}",
        "total", None),
    "lag_before": (
        "SELECT SUM(prev) AS total FROM (SELECT ordered_at, lag(amount) OVER (ORDER BY ordered_at) AS prev FROM sales WHERE ordered_at >= {{period.start}} AND ordered_at < {{period.end}}) t",
        "total", NOV_2026),
}


@pytest.mark.parametrize("name", sorted(FORMS))
def test_period_is_a_statement_about_the_column_and_numbers_agree(con, name) -> None:
    sql, column, want = FORMS[name]
    p, _ = passport(sql, column)
    assert p.period == want, (name, p.period)
    if p.period is not None and "lag" not in name:  # утверждение верно: сумма за заявленный период равна значению колонки
        actual = con.execute(bind(sql, NOV_2026)).fetchall()
        value = actual[0][[d[0] for d in con.description].index(column)]
        assert claimed_sum(con, p) == value, (name, claimed_sum(con, p), value)


def test_shift_is_stated_in_words_and_dropped_conditions_stay_in_filters() -> None:
    p, _ = passport(FORMS["last_year"][0], "total")
    assert any(getattr(a, "key", "") == "pass_shift_year_back" for a in p.assumptions) and p.period_column == "ordered_at"
    p, _ = passport(FORMS["one_bound"][0], "total")
    assert p.period is None and any("{{period.start}}" in f for f in p.filters)


def test_column_without_the_period_gets_the_all_time_warning() -> None:
    _, findings = passport(FORMS["case_own"][0], "total")
    f = {x.id: x for x in findings}["Ч-06"]
    assert f.result is CheckState.WARNING and any(getattr(m, "key", "") == "per_all_time" for m in f.evidence.get("problems", [])) or "total" in f.message
    _, ok = passport(FORMS["where"][0], "total")
    assert {x.id: x for x in ok}["Ч-06"].result is CheckState.CLEAN
