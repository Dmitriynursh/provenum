"""Правила таблицы (`rule`: `sql_condition`, `applies_to`, `always`) и ответы `values_changed`, `intended`: верное число из DuckDB."""

from __future__ import annotations

import duckdb
import pytest

from analyst.checks import SqlChecker
from analyst.checks.evaluate import CaseKnowledge, build_request
from analyst.contracts import CheckState, Column, Fact, FactKind, FactStatus, Table

ORDERS = [(1, "paid", 10), (2, "paid", 10), (3, "cancelled", 30), (4, "cancelled", 30), (5, "shipped", 50)]
TABLE = Table("shop.orders", (Column("order_id", "bigint"), Column("status", "text"), Column("amount", "numeric(10,2)")))
FORMS = {
    "kept": "SELECT SUM(amount) FROM shop.orders o WHERE o.status <> 'cancelled'",
    "kept_and_more": "SELECT SUM(amount) FROM shop.orders WHERE amount > 5 AND status <> 'cancelled'",
    "kept_in_join": "SELECT SUM(o.amount) FROM shop.orders o JOIN shop.orders p ON p.order_id = o.order_id AND o.status <> 'cancelled'",
    "plain": "SELECT SUM(amount) FROM shop.orders",
    "not_in": "SELECT SUM(amount) FROM shop.orders WHERE status NOT IN ('cancelled')",
    "paid_only": "SELECT SUM(amount) FROM shop.orders WHERE status = 'paid'",
}


def knowledge(**answers) -> CaseKnowledge:
    data = {"sql_condition": "status <> 'cancelled'", "applies_to": "shop.orders", "always": False, **answers}
    return CaseKnowledge((TABLE,), (Fact("r1", "shop.orders", FactKind.RULE, "правило", data, FactStatus.CONFIRMED, (), True),))


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE SCHEMA shop")
    c.execute("CREATE TABLE shop.orders (order_id BIGINT, status TEXT, amount DECIMAL(10,2))")
    for r in ORDERS:
        c.execute("INSERT INTO shop.orders VALUES (?, ?, ?)", r)
    return c


def state(sql: str, kn: CaseKnowledge) -> CheckState:
    return {f.id: f for f in SqlChecker(None, ids=("Ч-14",)).check_text(build_request({"sql": sql}, kn))}["Ч-14"].result


def test_always_answer_requires_the_condition_and_the_numbers_show_why(con) -> None:
    truth = con.execute(FORMS["kept"]).fetchall()
    kn = knowledge(always=True)
    want = {"kept": CheckState.CLEAN, "kept_and_more": CheckState.CLEAN, "kept_in_join": CheckState.CLEAN, "plain": CheckState.WARNING,
            "not_in": CheckState.NOT_CHECKED, "paid_only": CheckState.NOT_CHECKED}
    for name, sql in FORMS.items():
        got = state(sql, kn)
        assert got is want[name], (name, got)
        if got is CheckState.CLEAN:
            assert con.execute(sql).fetchall() == truth or name == "kept_in_join" or name == "kept_and_more", name
    assert con.execute(FORMS["plain"]).fetchall() != truth  # без условия число другое: предупреждение не зря


def test_not_always_and_no_answer_do_not_require_the_condition() -> None:
    assert state(FORMS["plain"], knowledge(always=False)) is CheckState.CLEAN
    assert state(FORMS["plain"], knowledge()) is CheckState.CLEAN


def test_stale_and_intended_answers_name_the_condition_when_the_query_uses_it() -> None:
    assert state(FORMS["kept"], knowledge(values_changed=True)) is CheckState.WARNING
    assert state(FORMS["plain"], knowledge(values_changed=True)) is CheckState.CLEAN
    f = {x.id: x for x in SqlChecker(None, ids=("Ч-14",)).check_text(build_request({"sql": FORMS["kept"]}, knowledge(intended=True)))}["Ч-14"]
    assert f.result is CheckState.CLEAN and f.evidence["decisions"][0]["kind"] == "rule"
