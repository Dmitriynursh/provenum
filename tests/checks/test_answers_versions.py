"""Ответ человека про выбор версии у связи (`version_choice`: latest, at_date + date_column): верный запрос и неверный дают разные числа."""

from __future__ import annotations

import duckdb
import pytest

from analyst.checks import SqlChecker
from analyst.checks.evaluate import CaseKnowledge, build_request
from analyst.contracts import CheckState, Column, Fact, FactKind, FactStatus, Table

OPS = [(1, "2026-01-05", "2026-01-25", "USD", 1), (2, "2026-01-20", "2026-02-10", "USD", 2), (3, "2026-02-05", "2026-02-20", "USD", 3),
       (4, "2026-01-05", "2026-01-25", "EUR", 1), (5, "2026-02-20", "2026-03-01", "EUR", 2)]
RATES = [("USD", "2026-01-01", 100), ("USD", "2026-01-15", 110), ("USD", "2026-02-01", 130), ("EUR", "2026-01-01", 200), ("EUR", "2026-02-01", 230)]
TABLES = (
    Table("ops", (Column("op_id", "bigint"), Column("op_date", "date"), Column("ship_date", "date"), Column("cur", "text"), Column("qty", "integer"))),
    Table("rates", (Column("cur", "text"), Column("rate_date", "date"), Column("rate", "numeric(10,2)"))),
)


def knowledge(choice: str | None, date_column: str = "ops.op_date") -> CaseKnowledge:
    rel = {"from": ["cur"], "to": "rates", "to_columns": ["cur"], "type": "many_to_many", "versioned_by": ["rate_date"], "only_with_date": True}
    if choice:
        rel["version_choice"] = choice
        if choice == "at_date":
            rel["date_column"] = date_column
    return CaseKnowledge(TABLES, (
        Fact("k1", "ops", FactKind.KEY, "ключ", {"columns": ["op_id"], "unique": True}, FactStatus.VERIFIED),
        Fact("k2", "rates", FactKind.KEY, "ключ", {"columns": ["cur", "rate_date"], "unique": True}, FactStatus.VERIFIED),
        Fact("r1", "ops", FactKind.RELATION, "курс по валюте", rel, FactStatus.CONFIRMED if choice else FactStatus.VERIFIED, (), True),
    ))


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE ops (op_id BIGINT, op_date DATE, ship_date DATE, cur TEXT, qty INTEGER)")
    c.execute("CREATE TABLE rates (cur TEXT, rate_date DATE, rate DECIMAL(10,2))")
    for r in OPS:
        c.execute("INSERT INTO ops VALUES (?, ?, ?, ?, ?)", r)
    for r in RATES:
        c.execute("INSERT INTO rates VALUES (?, ?, ?)", r)
    return c


HEAD = "SELECT SUM(o.qty * r.rate) FROM ops o JOIN rates r ON r.cur = o.cur AND "
AT_OP_DATE = HEAD + "r.rate_date = (SELECT MAX(r2.rate_date) FROM rates r2 WHERE r2.cur = o.cur AND r2.rate_date <= o.op_date)"
AT_SHIP_DATE = HEAD + "r.rate_date = (SELECT MAX(r2.rate_date) FROM rates r2 WHERE r2.cur = o.cur AND r2.rate_date <= o.ship_date)"
LATEST = HEAD + "r.rate_date = (SELECT MAX(r2.rate_date) FROM rates r2 WHERE r2.cur = r.cur)"
FIXED = HEAD + "r.rate_date = DATE '2026-01-15'"
NO_DATE = "SELECT SUM(o.qty * r.rate) FROM ops o JOIN rates r ON r.cur = o.cur"
FORMS = {"at_op_date": AT_OP_DATE, "at_ship_date": AT_SHIP_DATE, "latest": LATEST, "fixed": FIXED}

#: ответ -> форма -> состояние; число формы совпадает с верным для ответа только у «чисто»
EXPECT = {
    "latest": {"latest": CheckState.CLEAN, "at_op_date": CheckState.WARNING, "at_ship_date": CheckState.WARNING, "fixed": CheckState.WARNING},
    "at_date": {"at_op_date": CheckState.CLEAN, "latest": CheckState.WARNING, "at_ship_date": CheckState.WARNING, "fixed": CheckState.WARNING},
}


def state(sql: str, kn: CaseKnowledge) -> CheckState:
    return {f.id: f for f in SqlChecker(None, ids=("Ч-03",)).check_text(build_request({"sql": sql}, kn))}["Ч-03"].result


@pytest.mark.parametrize("choice", ["latest", "at_date"])
def test_answer_decides_which_version_choice_is_right(con, choice) -> None:
    truth = con.execute(LATEST if choice == "latest" else AT_OP_DATE).fetchall()
    kn = knowledge(choice)
    numbers = {name: con.execute(sql).fetchall() for name, sql in FORMS.items()}
    assert len({tuple(v[0]) for v in numbers.values()}) == len(FORMS), "данные должны различать формы"
    for name, sql in FORMS.items():
        got = state(sql, kn)
        assert got is EXPECT[choice][name], (choice, name, got)
        if got is CheckState.CLEAN:
            assert numbers[name] == truth, (choice, name)


def test_at_date_answer_names_the_date_column_and_other_date_is_a_mismatch() -> None:
    kn = knowledge("at_date", "ops.ship_date")
    assert state(AT_SHIP_DATE, kn) is CheckState.CLEAN and state(AT_OP_DATE, kn) is CheckState.WARNING


def test_unknown_form_with_an_answer_is_not_checked_not_clean() -> None:
    kn = knowledge("latest")
    odd = HEAD + "(r.rate_date = DATE '2026-02-01' OR r.rate_date = DATE '2026-01-01')"
    assert state(odd, kn) is not CheckState.CLEAN  # OR вместо одного условия: доказать нечем
    derived = "SELECT SUM(o.qty * r.rate) FROM ops o JOIN (SELECT * FROM rates WHERE rate_date > DATE '2026-01-01') r ON r.cur = o.cur"
    assert state(derived, kn) is not CheckState.CLEAN


def test_no_answer_keeps_old_behaviour() -> None:
    assert state(NO_DATE, knowledge(None)) is CheckState.WARNING
    assert state(AT_OP_DATE, knowledge(None)) is CheckState.CLEAN
