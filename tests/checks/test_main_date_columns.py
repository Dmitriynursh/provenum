"""Ч-07 смотрит на настоящие колонки таблицы: одна колонка-дата — она и главная; несколько и главная не названа — не «чисто»."""

from __future__ import annotations

from analyst.checks import SqlChecker
from analyst.checks.evaluate import CaseKnowledge, build_request
from analyst.contracts import CheckState, Column, Table

TABLES = (
    Table("rates", (Column("cur", "text"), Column("rate_date", "date"), Column("rate", "numeric(10,2)"))),
    Table("orders", (Column("order_id", "bigint"), Column("ordered_at", "date"), Column("shipped_at", "date"), Column("amount", "numeric(10,2)"))),
    Table("audited", (Column("id", "bigint"), Column("happened_on", "date"), Column("created_at", "timestamp"), Column("amount", "numeric(10,2)"))),
)


def state(sql: str) -> CheckState:
    request = build_request({"sql": sql}, CaseKnowledge(TABLES, ()))
    return {f.id: f for f in SqlChecker(None, ids=("Ч-07",)).check_text(request)}["Ч-07"].result


def test_single_date_column_is_the_main_one() -> None:
    assert state("SELECT AVG(rate) FROM rates WHERE rate_date >= DATE '2026-01-01' AND rate_date < DATE '2026-02-01'") is CheckState.CLEAN
    assert state("SELECT rate_date, AVG(rate) FROM rates GROUP BY rate_date") is CheckState.CLEAN


def test_unnamed_second_date_does_not_make_it_clean() -> None:
    assert state("SELECT SUM(amount) FROM orders WHERE ordered_at >= DATE '2026-01-01'") is not CheckState.CLEAN
    # служебная дата (created_at) не соперник главной: так решено раньше
    assert state("SELECT SUM(amount) FROM audited WHERE happened_on >= DATE '2026-01-01'") is CheckState.CLEAN


def test_single_date_column_with_a_non_main_role_fact_is_main() -> None:
    from analyst.contracts import Fact, FactKind, FactStatus

    fact = Fact("d1", "rates", FactKind.DATE, "дата", {"column": "rate_date", "role": "other"}, FactStatus.ASSUMED)
    request = build_request({"sql": "SELECT AVG(rate) FROM rates WHERE rate_date >= DATE '2026-01-01'"}, CaseKnowledge(TABLES, (fact,)))
    assert {f.id: f for f in SqlChecker(None, ids=("Ч-07",)).check_text(request)}["Ч-07"].result is CheckState.CLEAN


def test_date_inside_filter_or_case_counts_as_used() -> None:
    sql_filter = "SELECT SUM(amount) FILTER (WHERE shipped_at >= DATE '2026-01-01') FROM orders"
    sql_case = "SELECT SUM(CASE WHEN shipped_at >= DATE '2026-01-01' THEN amount END) FROM orders"
    for sql in (sql_filter, sql_case):
        assert state(sql) is not CheckState.CLEAN, sql  # orders: две даты, главная не названа


def test_main_date_states_follow_the_status_of_the_main_date_fact() -> None:
    """Главная подтверждена: запрос по ней чисто, по другой предупреждение; только предположена: «не проверено» и мягкий вопрос."""
    from analyst.contracts import Fact, FactKind, FactStatus
    from analyst.knowledge.answers import question_id

    def run(status: FactStatus, column: str):
        facts = (Fact("d1", "orders", FactKind.DATE, "дата", {"column": "ordered_at", "role": "main"}, status),
                 Fact("d2", "orders", FactKind.DATE, "дата", {"column": "shipped_at", "role": "other"}, FactStatus.VERIFIED))
        request = build_request({"sql": f"SELECT SUM(amount) FROM orders WHERE {column} >= DATE '2026-01-01'"}, CaseKnowledge(TABLES, facts))
        return {f.id: f for f in SqlChecker(None, ids=("Ч-07",)).check_text(request)}["Ч-07"]

    assert run(FactStatus.CONFIRMED, "ordered_at").result is CheckState.CLEAN
    f = run(FactStatus.CONFIRMED, "shipped_at")
    assert f.result is CheckState.WARNING and f.message.key == "chk_date_other" and "question" not in f.evidence
    f = run(FactStatus.ASSUMED, "ordered_at")
    assert f.result is CheckState.NOT_CHECKED and f.message.key == "date_main_unconfirmed" and f.evidence["question"] == question_id("main_date", "orders")
    f = run(FactStatus.ASSUMED, "shipped_at")
    assert f.result is CheckState.WARNING and f.message.key == "date_other_assumed" and f.evidence["question"] == question_id("main_date", "orders")
