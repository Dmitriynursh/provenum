"""Паспорт: фраза «что посчитано» (`reading`) без модели и полнота `filters`. Числа сверены с DuckDB."""

from __future__ import annotations

import duckdb
import pytest

from analyst.checks import SqlChecker, SqlPassportBuilder, StepDef, build_passport, column_reading, with_steps
from analyst.checks.evaluate import DEFAULT_CASES, build_request, load_knowledge, make_result
from analyst.contracts import Author, Query

from .test_steps import BASE as CLINIC
from .test_steps import STEPS

KN = load_knowledge(DEFAULT_CASES)["full"]


def reading(sql: str, column: str | None = None, kn=KN) -> str | None:
    column = column or next(iter(_names(sql)))
    return column_reading(sql, column, kn)


def _names(sql: str) -> list[str]:
    import sqlglot

    return [e.alias_or_name for e in sqlglot.parse_one(sql, dialect="postgres").expressions]


CASES = [
    ("SELECT COUNT(*) AS n FROM dwh.fact_po", "n", "количество строк таблицы dwh.fact_po"),
    ("SELECT COUNT(DISTINCT supplier_id) AS n FROM dwh.fact_po", "n", "количество разных значений колонки «supplier_id»"),
    ("SELECT COUNT(currency) AS n FROM dwh.fact_po", "n", "количество непустых значений колонки «currency»"),
    ("SELECT currency, SUM(amount) AS s FROM dwh.fact_po GROUP BY currency", "s", "сумма по колонке «amount», отдельно по каждому значению «currency»"),
    ("SELECT supplier_id, currency, SUM(amount) AS s FROM dwh.fact_po GROUP BY supplier_id, currency", "s", "отдельно по «supplier_id»"),
    ("SELECT SUM(amount) AS s FROM dwh.fact_po WHERE currency = 'KZT'", "s", "сумма по колонке «amount» при одном значении «currency», выбранном отбором"),
    ("SELECT SUM(amount) AS s FROM dwh.fact_po", "s", "сумма по колонке «amount» по всем значениям «currency» вместе"),
    ("SELECT SUM(amount) AS s FROM dwh.fact_sales", "s", "сумма по колонке «amount» в единице KZT"),
    ("SELECT SUM(qty_on_hand) AS s FROM dwh.stock_balance", "s", "по всем датам среза («snapshot_date») вместе"),
    ("SELECT SUM(qty_on_hand) AS s FROM dwh.stock_balance WHERE snapshot_date = '2026-11-30'", "s", "на одну дату среза"),
    ("SELECT AVG(score / max_score) AS a FROM edu.exam", "a", "среднее отношения «score» к «max_score» по строкам, а не отношение сумм"),
    ("SELECT AVG(score) AS a FROM edu.exam", "a", "среднее по колонке «score» по строкам"),
    ("SELECT SUM(score) / SUM(max_score) AS r FROM edu.exam", "r", "отношение суммы по колонке «score» к сумме по колонке «max_score»"),
    ("SELECT COUNT(*) AS n FROM dwh.fact_po o JOIN dwh.fact_po_item i ON i.po_id = o.po_id", "n", "это строки соединения, а не люди"),
    ("SELECT MIN(ordered_at) AS d FROM dwh.fact_po", "d", "наименьшее значение колонки «ordered_at»"),
    ("SELECT COUNT(*) AS n FROM (SELECT * FROM dwh.fact_po) t", "n", "количество строк промежуточного результата"),
    # частые формы
    ("SELECT COALESCE(SUM(amount), 0) AS s FROM dwh.fact_sales", "s", "сумма по колонке «amount» в единице KZT (если строк нет — 0)"),
    ("SELECT ROUND(SUM(amount), 2) AS s FROM dwh.fact_sales", "s", "сумма по колонке «amount» в единице KZT, округлённая до 2 знаков"),
    ("SELECT COUNT(*) FILTER (WHERE currency = 'KZT') AS n FROM dwh.fact_po", "n", "количество строк таблицы dwh.fact_po, только строки, где currency = 'KZT'"),
    ("SELECT SUM(amount) FILTER (WHERE status = 'closed') AS s FROM dwh.fact_sales", "s", "сумма по колонке «amount» в единице KZT, только строки, где status = 'closed'"),
    ("SELECT SUM(CASE WHEN region = 'N' THEN amount END) AS s FROM dwh.fact_sales", "s", "сумма по колонке «amount» в единице KZT, только строки, где region = 'N'"),
    ("SELECT SUM(CASE WHEN region = 'N' THEN amount ELSE 0 END) AS s FROM dwh.fact_sales", "s", "только строки, где region = 'N'"),
    ("SELECT SUM(amount) / 1000 AS s FROM dwh.fact_sales", "s", "сумма по колонке «amount» в единице KZT, делённая на 1000"),
    ("SELECT SUM(amount) * 2 AS s FROM dwh.fact_sales", "s", "умноженная на 2"),
    # отбор по колонке единицы или даты: «по всем» только без отбора
    ("SELECT SUM(amount) AS s FROM dwh.fact_po WHERE currency <> 'KZT'", "s", "по нескольким значениям «currency» вместе"),
    ("SELECT SUM(amount) AS s FROM dwh.fact_po WHERE currency IN ('KZT', 'USD')", "s", "по нескольким значениям «currency» вместе"),
    ("SELECT SUM(qty_on_hand) AS s FROM dwh.stock_balance WHERE snapshot_date >= '2026-01-01'", "s", "по нескольким датам среза («snapshot_date») вместе"),
    # соединение: строки могут размножиться
    ("SELECT SUM(o.amount) AS s FROM dwh.fact_po o JOIN dwh.fact_po_item i ON i.po_id = o.po_id WHERE o.currency = 'KZT'", "s", "по строкам соединения таблиц"),
    ("SELECT AVG(o.amount) AS s FROM dwh.fact_po o JOIN dwh.fact_po_item i ON i.po_id = o.po_id", "s", "по строкам соединения таблиц"),
]
NONE = [
    "SELECT SUM(amount) OVER () AS s FROM dwh.fact_po",
    "SELECT COUNT(*) AS s FROM dwh.fact_po TABLESAMPLE SYSTEM (10)",
    "SELECT COUNT(*) AS s FROM (SELECT * FROM dwh.fact_po LIMIT 5) t",
    "SELECT COUNT(*) AS s FROM (SELECT * FROM dwh.fact_po OFFSET 5) t",
    "SELECT COUNT(*) AS s FROM (SELECT * FROM dwh.fact_po FETCH FIRST 5 ROWS ONLY) t",
    "SELECT COUNT(*) AS s FROM (SELECT DISTINCT supplier_id FROM dwh.fact_po) t",
    "WITH q AS (SELECT supplier_id, SUM(amount) AS s FROM dwh.fact_po GROUP BY 1 LIMIT 2) SELECT SUM(s) AS s FROM q",
    "WITH q AS (SELECT supplier_id, SUM(amount) AS s FROM dwh.fact_po GROUP BY 1) SELECT SUM(s) AS s FROM q",
    "SELECT supplier_id, SUM(amount) AS s FROM dwh.fact_po GROUP BY supplier_id LIMIT 3",
    "SELECT AVG(a) AS s FROM (SELECT AVG(amount) AS a FROM dwh.fact_po GROUP BY supplier_id) t",
    "SELECT SUM(amount) AS s FROM dwh.fact_po UNION ALL SELECT SUM(amount) FROM dwh.fact_sales",
    "SELECT amount + 1 AS s FROM dwh.fact_po",
    "SELECT SUM( AS s FROM",
    "SELECT SUM(amount * 2) AS s FROM dwh.fact_po",
]


@pytest.mark.parametrize("sql,column,expected", CASES)
def test_reading_phrase(sql: str, column: str, expected: str) -> None:
    got = reading(sql, column)
    assert got is not None and expected in got


@pytest.mark.parametrize("sql", NONE)
def test_reading_is_none_when_not_derivable(sql: str) -> None:
    assert reading(sql, "s") is None
    assert reading("SELECT COUNT(*) AS n FROM dwh.fact_po", "no_such_column") is None


def test_rows_versus_people_numbers_differ_and_so_do_phrases() -> None:
    con = duckdb.connect()
    con.execute("CREATE SCHEMA clinic")
    con.execute("CREATE TABLE clinic.operation (op_id BIGINT, performed_on DATE, surgeon_id INTEGER, patient_id BIGINT, fee DECIMAL(12,2), currency VARCHAR)")
    for i, patient in enumerate([10, 10, 11, 12, 12, 12], 1):
        con.execute("INSERT INTO clinic.operation VALUES (?, DATE '2026-01-01', 1, ?, 1, 'KZT')", (i, patient))
    rows = con.execute("SELECT COUNT(*) FROM clinic.operation").fetchone()[0]
    people = con.execute("SELECT COUNT(DISTINCT patient_id) FROM clinic.operation").fetchone()[0]
    assert rows != people
    a = reading("SELECT COUNT(*) AS n FROM clinic.operation", "n", CLINIC)
    b = reading("SELECT COUNT(DISTINCT patient_id) AS n FROM clinic.operation", "n", CLINIC)
    assert a and "строк" in a and "patient" not in a
    assert b and "разных значений колонки «patient_id»" in b and "строк" not in b


def test_all_values_only_without_a_filter_on_the_column() -> None:
    assert "по всем значениям «currency» вместе" in reading("SELECT SUM(amount) AS s FROM dwh.fact_po", "s")
    assert "по всем значениям" not in reading("SELECT SUM(amount) AS s FROM dwh.fact_po WHERE currency <> 'KZT'", "s")
    assert "по всем датам" in reading("SELECT SUM(qty_on_hand) AS s FROM dwh.stock_balance", "s")
    assert "по всем датам" not in reading("SELECT SUM(qty_on_hand) AS s FROM dwh.stock_balance WHERE snapshot_date >= '2026-01-01'", "s")


def test_join_note_only_when_rows_can_multiply_checked_with_numbers() -> None:
    con = duckdb.connect()
    con.execute("CREATE SCHEMA dwh")
    con.execute("CREATE TABLE dwh.fact_po (po_id BIGINT, supplier_id BIGINT, currency VARCHAR, amount DECIMAL(18,2))")
    con.execute("CREATE TABLE dwh.fact_po_item (po_id BIGINT, line_no INTEGER, qty INTEGER)")
    con.execute("CREATE TABLE dwh.dim_supplier (supplier_id BIGINT, supplier_name VARCHAR, region VARCHAR)")
    for row in [(1, 1, "KZT", 100), (2, 2, "KZT", 200)]:
        con.execute("INSERT INTO dwh.fact_po VALUES (?, ?, ?, ?)", row)
    for row in [(1, 1, 1), (1, 2, 1), (1, 3, 1), (2, 1, 1)]:
        con.execute("INSERT INTO dwh.fact_po_item VALUES (?, ?, ?)", row)
    for row in [(1, "a", "N"), (2, "b", "S")]:
        con.execute("INSERT INTO dwh.dim_supplier VALUES (?, ?, ?)", row)
    plain = con.execute("SELECT SUM(amount) FROM dwh.fact_po WHERE currency = 'KZT'").fetchone()[0]
    fan = "SELECT SUM(o.amount) AS s FROM dwh.fact_po o JOIN dwh.fact_po_item i ON i.po_id = o.po_id WHERE o.currency = 'KZT'"
    lookup = "SELECT SUM(o.amount) AS s FROM dwh.fact_po o JOIN dwh.dim_supplier d ON d.supplier_id = o.supplier_id WHERE o.currency = 'KZT'"
    assert con.execute(fan.replace("AS s", "")).fetchone()[0] != plain  # строки размножились — и фраза об этом говорит
    assert "по строкам соединения таблиц" in reading(fan, "s")
    assert con.execute(lookup.replace("AS s", "")).fetchone()[0] == plain  # справочник уникален по ключу — размножения нет
    assert "по строкам соединения" not in reading(lookup, "s")


def test_reading_for_steps_names_the_step() -> None:
    kn = with_steps(CLINIC, {n: StepDef(n, s, title=f"Шаг {n}") for n, s in STEPS.items()})
    assert "шаг «Шаг ops_by_month»" in reading("SELECT count(*) AS n FROM ops_by_month", "n", kn)
    assert reading("SELECT sum(n) AS s FROM ops_by_month", "s", kn) == "сумма по колонке «n»"


def test_builder_method_and_texts_in_one_place() -> None:
    from analyst.checks import reading as module

    query = Query("SELECT COUNT(*) AS n FROM dwh.fact_po", "w", Author.AGENT)
    assert SqlPassportBuilder().reading(make_result(query, column="n"), "n", KN) == module.say("rows_of_table", table="dwh.fact_po")
    reading = SqlPassportBuilder().reading(make_result(query, column="n"), "n", KN)
    assert reading.key == "rd_rows_of_table" and reading.render("en") == "the number of rows in table dwh.fact_po"


def test_filter_on_the_unit_column_is_stated_as_a_fact_not_as_an_exclusion() -> None:
    # «where currency = 'KZT' or true» ничего не исключает: пишем только то, что известно точно
    from analyst.text import render

    text = render("rd_unit_some", "ru", {"column": "amount", "unit_column": "currency"})
    assert "в запросе есть отбор по currency" in text and "исключил" not in text


# --- полнота filters --------------------------------------------------------------------------------


def passport(sql: str, column: str = "n"):
    query = Query(sql, "w", Author.AGENT)
    result = make_result(query, column=column)
    request = build_request({"sql": sql}, KN)
    findings = SqlChecker(None).check_text(request)
    return build_passport(result, column, findings, KN)


def test_filters_include_where_join_having_cte_and_aggregate_filters() -> None:
    p = passport(
        "WITH c AS (SELECT po_id, amount FROM dwh.fact_po WHERE currency = 'KZT') "
        "SELECT COUNT(*) FILTER (WHERE i.qty > 1) AS n FROM c JOIN dwh.fact_po_item i ON i.po_id = c.po_id AND i.line_no < 5 "
        "WHERE c.amount > 0 GROUP BY i.item_id HAVING COUNT(*) > 2"
    )
    joined = " | ".join(p.filters)
    for part in ("currency = 'KZT'", "c.amount > 0", "в соединении: i.line_no < 5", "после группировки: COUNT(*) > 2", "внутри агрегата: i.qty > 1"):
        assert part in joined, joined
    assert not any("i.po_id = c.po_id" in f for f in p.filters)  # равенство соединения — не отбор


@pytest.mark.parametrize(
    "sql,reason",
    [
        ("SELECT amount AS n FROM dwh.fact_po ORDER BY amount LIMIT 10", "LIMIT"),
        ("SELECT DISTINCT ON (supplier_id) amount AS n FROM dwh.fact_po ORDER BY supplier_id, amount DESC", "DISTINCT ON"),
        ("SELECT SUM(CASE WHEN currency = 'KZT' THEN amount ELSE 0 END) AS n FROM dwh.fact_po", "CASE внутри агрегатов"),
    ],
)
def test_passport_says_when_filters_are_not_complete(sql: str, reason: str) -> None:
    p = passport(sql)
    assert any("показаны не полностью" in a and reason in a for a in p.assumptions), p.assumptions


def test_complete_filters_make_no_such_remark_and_rebuild_the_number() -> None:
    sql = "SELECT COUNT(*) AS n FROM dwh.fact_po WHERE currency = 'KZT' AND amount > 100 AND status <> 'x'"
    p = passport(sql)
    assert not any("показаны не полностью" in a for a in p.assumptions)
    con = duckdb.connect()
    con.execute("CREATE SCHEMA dwh")
    con.execute("CREATE TABLE dwh.fact_po (po_id BIGINT, currency VARCHAR, amount DECIMAL(18,2), status VARCHAR)")
    for i, (cur, amt, st) in enumerate([("KZT", 50, "a"), ("KZT", 150, "a"), ("USD", 500, "a"), ("KZT", 200, "x"), ("KZT", 300, "b")], 1):
        con.execute("INSERT INTO dwh.fact_po VALUES (?, ?, ?, ?)", (i, cur, amt, st))
    original = con.execute(sql).fetchone()[0]
    rebuilt = con.execute("SELECT COUNT(*) FROM dwh.fact_po WHERE " + " AND ".join(p.filters)).fetchone()[0]
    assert rebuilt == original == 2
