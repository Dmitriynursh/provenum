"""Ч-04: соединение ищет пару событий, а не подтягивает сведения о строке. Строки без пары — смысл запроса (допущение в паспорте),
кроме дерева с корнями, справочника и суммы меры главной таблицы (там молчать нельзя). Числа из DuckDB."""

from __future__ import annotations

import duckdb
import pytest

from analyst.checks import SqlChecker, build_passport
from analyst.checks.evaluate import CaseKnowledge, build_request, make_result
from analyst.contracts import Author, CheckState, Column, Fact, FactKind, FactStatus, Query, Table

TABLES = (
    Table("stay", (Column("stay_id", "bigint", nullable=False), Column("person", "bigint", nullable=False), Column("start_date", "date", nullable=False), Column("end_date", "date", nullable=False))),
    Table("dept", (Column("dept_id", "bigint", nullable=False), Column("parent_id", "bigint"), Column("budget", "numeric(10,2)"))),
    Table("orders", (Column("order_id", "bigint", nullable=False), Column("amount", "numeric(10,2)"))),
    Table("refunds", (Column("refund_id", "bigint", nullable=False), Column("order_id", "bigint", nullable=False), Column("amount", "numeric(10,2)"))),
    Table("clients", (Column("client_id", "bigint", nullable=False), Column("name", "text"))),
    Table("sales", (Column("sale_id", "bigint", nullable=False), Column("client_id", "bigint"), Column("amount", "numeric(10,2)"))),
)
KEYS = tuple(Fact(f"k{i}", t, FactKind.KEY, "ключ", {"columns": [c], "unique": True}, FactStatus.VERIFIED)
             for i, (t, c) in enumerate([("stay", "stay_id"), ("dept", "dept_id"), ("orders", "order_id"), ("refunds", "refund_id"), ("clients", "client_id"), ("sales", "sale_id")]))
TREE = Fact("r1", "dept", FactKind.RELATION, "отдел — вышестоящему", {"from": ["parent_id"], "to": "dept", "to_columns": ["dept_id"], "type": "many_to_one", "dangling_rows": 0}, FactStatus.VERIFIED, (), True)
LOOKUP = Fact("r2", "sales", FactKind.RELATION, "продажа — клиенту", {"from": ["client_id"], "to": "clients", "to_columns": ["client_id"], "type": "many_to_one", "dangling_rows": 2}, FactStatus.VERIFIED, (), True)
KN = CaseKnowledge(TABLES, (*KEYS, TREE, LOOKUP))


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE stay (stay_id BIGINT, person BIGINT, start_date DATE, end_date DATE)")
    for i, (p, s, e) in enumerate([(1, "2026-01-01", "2026-01-09"), (1, "2026-01-10", "2026-01-20"), (2, "2026-01-01", "2026-01-10"), (3, "2026-02-01", "2026-02-05"), (3, "2026-02-06", "2026-02-08")], 1):
        c.execute("INSERT INTO stay VALUES (?, ?, ?, ?)", (i, p, s, e))
    c.execute("CREATE TABLE dept (dept_id BIGINT, parent_id BIGINT, budget DECIMAL(10,2))")
    for r in [(1, None, 100), (2, 1, 50), (3, 1, 50), (4, 2, 30)]:
        c.execute("INSERT INTO dept VALUES (?, ?, ?)", r)
    c.execute("CREATE TABLE orders (order_id BIGINT, amount DECIMAL(10,2))")
    c.execute("CREATE TABLE refunds (refund_id BIGINT, order_id BIGINT, amount DECIMAL(10,2))")
    for i in range(1, 7):
        c.execute("INSERT INTO orders VALUES (?, ?)", (i, 10 * i))
    for i, o in enumerate([2, 4], 1):
        c.execute("INSERT INTO refunds VALUES (?, ?, ?)", (i, o, 5))
    return c


def finding(sql: str):
    return {f.id: f for f in SqlChecker(None, ids=("Ч-04",)).check_text(build_request({"sql": sql}, KN))}["Ч-04"]


PAIRS = "SELECT count(DISTINCT a.person) FROM stay a JOIN stay b ON b.person = a.person AND b.start_date = a.end_date + 1"
TREE_SUM = "SELECT SUM(c.budget) FROM dept c JOIN dept p ON p.dept_id = c.parent_id"
TREE_COUNT = "SELECT COUNT(*) FROM dept c JOIN dept p ON p.dept_id = c.parent_id"
REFUND_COUNT = "SELECT COUNT(DISTINCT o.order_id) FROM orders o JOIN refunds r ON r.order_id = o.order_id"
REFUND_SUM = "SELECT SUM(o.amount) FROM orders o JOIN refunds r ON r.order_id = o.order_id"
LOOKUP_SUM = "SELECT SUM(s.amount) FROM sales s JOIN clients c ON c.client_id = s.client_id"


def test_pairs_of_events_in_one_table_is_clean_with_a_note(con) -> None:
    f = finding(PAIRS)
    assert f.result is CheckState.CLEAN and f.evidence["decisions"][0]["kind"] == "pairs"
    assert con.execute(PAIRS).fetchall()[0][0] == 2 and con.execute("SELECT COUNT(DISTINCT person) FROM stay").fetchall()[0][0] == 3  # пара и есть смысл
    query = Query(PAIRS, "w", Author.AGENT)
    passport = build_passport(make_result(query, column="count"), "count", (f,), KN)
    assert any(getattr(a, "key", "") == "pass_pairs_decision" for a in passport.assumptions)


def test_tree_with_roots_warns_because_roots_really_drop_out(con) -> None:
    for sql in (TREE_SUM, TREE_COUNT):
        f = finding(sql)
        assert f.result is not CheckState.CLEAN, sql  # корень с пустым parent_id: по знаниям «не проверено», с исполнителем точное предупреждение
    total = con.execute("SELECT SUM(budget) FROM dept").fetchall()[0][0]
    assert con.execute(TREE_SUM).fetchall()[0][0] != total  # корень пропал: число правда другое


def test_two_event_tables_count_is_an_assumption_but_summing_the_main_measure_is_not_silent(con) -> None:
    assert finding(REFUND_COUNT).result is CheckState.CLEAN
    assert finding(REFUND_COUNT).evidence["decisions"][0]["kind"] == "pairs"
    f = finding(REFUND_SUM)
    assert f.result is not CheckState.CLEAN  # SUM по заказам без пары в возвратах: заказы без возврата пропали
    assert con.execute(REFUND_SUM).fetchall()[0][0] != con.execute("SELECT SUM(amount) FROM orders").fetchall()[0][0]


def test_lookup_still_warns() -> None:
    assert finding(LOOKUP_SUM).result is CheckState.WARNING
