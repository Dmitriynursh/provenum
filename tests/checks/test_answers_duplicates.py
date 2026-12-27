"""Ответы человека про повторы строк: факт таблицы `duplicate_rows` и `duplicates_policy`.

Ответ подтверждает смысл, а не выключает проверку. Таблица «вопрос → вариант → запрос по ответу и против ответа → состояние»
проверена на настоящих числах в DuckDB (учебный «Прокат»: часть поездок записана дважды).
"""

from __future__ import annotations

import duckdb
import pytest

from analyst.checks import SqlChecker, build_passport
from analyst.checks.evaluate import CaseKnowledge, build_request, make_result
from analyst.contracts import CheckState, Column, Fact, FactKind, FactStatus, Table

# суммы намеренно совпадают (10, 10, 30, 30, 50): иначе «случайно верное» число прячет ошибку. Поездки 1 и 2 выгружены дважды.
RIDES = [(1, "2026-01-05", 10), (2, "2026-01-06", 10), (3, "2026-01-07", 30), (4, "2026-02-01", 30), (5, "2026-02-02", 50)]
ROWS = RIDES + RIDES[:2]

TABLE = Table("rentals", (Column("rental_id", "bigint"), Column("ride_date", "date"), Column("amount", "numeric(10,2)")))
STATIONS = Table("stations", (Column("station_code", "text"), Column("name", "text")))


def knowledge(policy: str | None, duplicates: int = 2) -> CaseKnowledge:
    data = {"duplicate_rows": duplicates, "rows": 7, "distinct_rows": 5}
    if policy:
        data["duplicates_policy"] = policy
    fact = Fact("d-1", "rentals", FactKind.TABLE, "В таблице есть повторы строк", data, FactStatus.CONFIRMED if policy else FactStatus.ASSUMED, (), True)
    return CaseKnowledge((TABLE, STATIONS), (fact,))


def finding(sql: str, kn: CaseKnowledge):
    request = build_request({"sql": sql}, kn)
    return next(f for f in SqlChecker(None, ids=("Ч-02",)).check_text(request))


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE rentals (rental_id BIGINT, ride_date DATE, amount DECIMAL(10,2))")
    for row in ROWS:
        c.execute("INSERT INTO rentals VALUES (?, ?, ?)", row)
    c.execute("CREATE TABLE stations (station_code TEXT, name TEXT)")
    for i in range(1, 6):
        c.execute("INSERT INTO stations VALUES (?, ?)", (str(i), f"s{i}"))
    return c


TRUE_RIDES = "SELECT COUNT(DISTINCT rental_id) FROM rentals"
TRUE_SUM = "SELECT SUM(amount) FROM (SELECT DISTINCT * FROM rentals)"  # 130
TRUE_AVG = "SELECT AVG(amount) FROM (SELECT DISTINCT * FROM rentals)"  # 26
TRUE_MEDIAN = "SELECT MEDIAN(amount) FROM (SELECT DISTINCT * FROM rentals)"  # 30
JAN = "SELECT * FROM rentals WHERE ride_date < DATE '2026-02-01'"
FEB = "SELECT * FROM rentals WHERE ride_date >= DATE '2026-02-01'"
RN = "SELECT * FROM (SELECT *, row_number() OVER (PARTITION BY rental_id ORDER BY ride_date) AS rn FROM rentals) WHERE rn = 1"

FORMS = {  # форма -> (истина, запрос)
    "count_distinct_key": (TRUE_RIDES, TRUE_RIDES),
    "count_star": (TRUE_RIDES, "SELECT COUNT(*) FROM rentals"),
    "count_column": (TRUE_RIDES, "SELECT COUNT(rental_id) FROM rentals"),
    "count_over_distinct_star": (TRUE_RIDES, "SELECT COUNT(*) FROM (SELECT DISTINCT * FROM rentals)"),
    "count_over_cte_distinct": (TRUE_RIDES, "WITH r AS (SELECT DISTINCT * FROM rentals) SELECT COUNT(*) FROM r"),
    "count_over_group_by_key": (TRUE_RIDES, "SELECT COUNT(*) FROM (SELECT rental_id FROM rentals GROUP BY rental_id)"),
    "count_with_period": (TRUE_RIDES, "SELECT COUNT(*) FROM rentals WHERE ride_date >= DATE '2026-01-01'"),
    "sum_raw": (TRUE_SUM, "SELECT SUM(amount) FROM rentals"),
    "sum_distinct_star": (TRUE_SUM, TRUE_SUM),
    "sum_distinct_value": (TRUE_SUM, "SELECT SUM(DISTINCT amount) FROM rentals"),
    "sum_from_distinct_amount": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT DISTINCT amount FROM rentals)"),
    "sum_from_group_by_month_amount": (
        TRUE_SUM, "SELECT SUM(amount) FROM (SELECT date_trunc('month', ride_date) AS m, amount FROM rentals GROUP BY 1, 2)"),
    "sum_from_group_by_all_columns": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT rental_id, ride_date, amount FROM rentals GROUP BY 1, 2, 3)"),
    "sum_from_distinct_all_columns": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT DISTINCT rental_id, ride_date, amount FROM rentals)"),
    "sum_union_all_raw": (TRUE_SUM, f"SELECT SUM(amount) FROM ({JAN} UNION ALL {FEB} UNION ALL {JAN})"),
    "sum_union_all_slices_raw": (TRUE_SUM, f"SELECT SUM(amount) FROM ({JAN} UNION ALL {FEB})"),
    "sum_union_all_distinct_branches": (
        TRUE_SUM, f"SELECT SUM(amount) FROM ({JAN.replace('SELECT *', 'SELECT DISTINCT *')} UNION ALL {FEB.replace('SELECT *', 'SELECT DISTINCT *')})"),
    "sum_row_number": (TRUE_SUM, f"SELECT SUM(amount) FROM ({RN})"),
    "sum_distinct_on": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT DISTINCT ON (rental_id) * FROM rentals ORDER BY rental_id, ride_date)"),
    "avg_raw": (TRUE_AVG, "SELECT AVG(amount) FROM rentals"),
    "avg_distinct_star": (TRUE_AVG, TRUE_AVG),
    "avg_distinct_value": (TRUE_AVG, "SELECT AVG(DISTINCT amount) FROM rentals"),
    "median_raw": (TRUE_MEDIAN, "SELECT MEDIAN(amount) FROM rentals"),
    "median_distinct_star": (TRUE_MEDIAN, TRUE_MEDIAN),
    "min_raw": ("SELECT MIN(amount) FROM (SELECT DISTINCT * FROM rentals)", "SELECT MIN(amount) FROM rentals"),
    "max_raw": ("SELECT MAX(amount) FROM (SELECT DISTINCT * FROM rentals)", "SELECT MAX(amount) FROM rentals"),
}
RN_KEY = "row_number() OVER (PARTITION BY rental_id ORDER BY ride_date)"
FORMS.update({
    # формы против списка доказанного: ранги с ничьей, отбор не «один», без отбора, оконный агрегат (150 вместо 130)
    "rank_rn1": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT *, rank() OVER (PARTITION BY rental_id ORDER BY ride_date) AS rn FROM rentals) WHERE rn = 1"),
    "dense_rank_rn1": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT *, dense_rank() OVER (PARTITION BY rental_id ORDER BY ride_date) AS rn FROM rentals) WHERE rn = 1"),
    "row_number_rn_le_2": (TRUE_SUM, f"SELECT SUM(amount) FROM (SELECT *, {RN_KEY} AS rn FROM rentals) WHERE rn <= 2"),
    "row_number_no_filter": (TRUE_SUM, f"SELECT SUM(amount) FROM (SELECT *, {RN_KEY} AS rn FROM rentals)"),
    "window_sum_over_raw": (TRUE_SUM, "SELECT SUM(amount) OVER () FROM rentals LIMIT 1"),
    "window_avg_over_raw": (TRUE_AVG, "SELECT AVG(amount) OVER () FROM rentals LIMIT 1"),
    # ещё формы, придуманные отдельно
    "qualify_rn1": (TRUE_SUM, f"SELECT SUM(amount) FROM (SELECT * FROM rentals QUALIFY {RN_KEY} = 1)"),
    "rn1_partition_by_amount": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT *, row_number() OVER (PARTITION BY amount ORDER BY ride_date) AS rn FROM rentals) WHERE rn = 1"),
    "rn1_partition_by_date": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT *, row_number() OVER (PARTITION BY ride_date ORDER BY rental_id) AS rn FROM rentals) WHERE rn = 1"),
    "rn1_or_other": (TRUE_SUM, f"SELECT SUM(amount) FROM (SELECT *, {RN_KEY} AS rn FROM rentals) WHERE rn = 1 OR amount > 100"),
    "rn1_in_outer_level": (TRUE_SUM, f"SELECT SUM(amount) FROM (SELECT * FROM (SELECT *, {RN_KEY} AS rn FROM rentals)) WHERE rn = 1"),
    "rn_lt_2": (TRUE_SUM, f"SELECT SUM(amount) FROM (SELECT *, {RN_KEY} AS rn FROM rentals) WHERE rn < 2"),
    "union_of_distinct_slices": (TRUE_SUM, f"SELECT SUM(amount) FROM ({JAN} UNION {FEB})"),
    "union_of_amounts": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT amount FROM rentals UNION SELECT amount FROM rentals)"),
    "except_branch": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT * FROM rentals EXCEPT SELECT * FROM rentals WHERE amount > 40)"),
    "distinct_on_all_columns": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT DISTINCT ON (rental_id, ride_date, amount) * FROM rentals)"),
    "distinct_with_literal": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT DISTINCT rental_id, ride_date, amount, 1 AS one FROM rentals)"),
    "distinct_with_alias": (TRUE_SUM, "SELECT SUM(amount) FROM (SELECT DISTINCT rental_id AS id, ride_date, amount FROM rentals)"),
    "median_within_group": (TRUE_MEDIAN, "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY amount) FROM rentals"),
})
# Ожидание по списку доказанного (ключа после удаления повторов в знаниях нет); остальное по умолчанию «чисто».
EXPECT_NOT_CHECKED = {
    "sum_row_number", "sum_distinct_on", "qualify_rn1", "rn1_partition_by_amount", "rn1_partition_by_date", "rn1_or_other",
    "rn1_in_outer_level", "rn_lt_2", "except_branch",
}
EXPECT_WARNING = {
    "count_star", "count_column", "count_with_period", "sum_raw", "sum_distinct_value", "sum_from_distinct_amount", "sum_from_group_by_month_amount",
    "sum_union_all_raw", "sum_union_all_slices_raw", "avg_raw", "avg_distinct_value", "median_raw", "rank_rn1", "dense_rank_rn1",
    "row_number_rn_le_2", "row_number_no_filter", "window_sum_over_raw", "window_avg_over_raw", "union_of_amounts",
    "median_within_group",
}


def expected(name: str) -> CheckState:
    return CheckState.WARNING if name in EXPECT_WARNING else CheckState.NOT_CHECKED if name in EXPECT_NOT_CHECKED else CheckState.CLEAN


def test_every_form_is_judged_from_the_list_of_proven_forms(con) -> None:
    """Ожидание по списку доказанного, число из DuckDB его подтверждает: «чисто» не бывает на неверном числе; чего в списке
    доказанного нет, то «не проверено», а не «чисто»."""
    kn = knowledge(None)
    clean_right = warned = 0
    for name, (truth, sql) in FORMS.items():
        equal = con.execute(sql).fetchall() == con.execute(truth).fetchall()
        state = finding(sql, kn).result
        assert state is expected(name), (name, state, expected(name))
        if state is CheckState.CLEAN:
            assert equal, f"{name}: чисто на неверном числе"
            clean_right += 1
        warned += state is CheckState.WARNING
    assert clean_right >= 12 and warned >= 15


def test_key_after_removing_repeats_proves_only_exactly_one_row_per_record() -> None:
    def kn(status: str | None) -> CaseKnowledge:
        data = {"duplicate_rows": 2, "rows": 7, "key_after_dedup": [["rental_id"]]}
        if status:
            data["key_after_dedup_status"] = status
        fact = Fact("d-1", "rentals", FactKind.TABLE, "повторы", data, FactStatus.VERIFIED, (), True)
        return CaseKnowledge((TABLE, STATIONS), (fact,))

    for name in ("sum_row_number", "sum_distinct_on", "qualify_rn1", "rn_lt_2", "sum_from_distinct_all_columns"):
        assert finding(FORMS[name][1], kn("verified")).result is CheckState.CLEAN, name
    f = finding(FORMS["sum_row_number"][1], kn("assumed"))  # ключ только предположен: «не проверено» с причиной
    assert f.result is CheckState.NOT_CHECKED and f.message.key == "dup_unproven_assumed"
    assert finding(FORMS["sum_distinct_on"][1], kn(None)).result is CheckState.NOT_CHECKED
    for name in ("rank_rn1", "dense_rank_rn1", "row_number_rn_le_2", "row_number_no_filter", "window_sum_over_raw"):
        assert finding(FORMS[name][1], kn("verified")).result is CheckState.WARNING, name  # ключ не делает форму верной
    for name in ("rn1_or_other", "rn1_in_outer_level", "rn1_partition_by_amount", "rn1_partition_by_date"):
        assert finding(FORMS[name][1], kn("verified")).result is CheckState.NOT_CHECKED, name


def test_union_all_of_sibling_tables_with_overlap_warns() -> None:
    a = Table("exp.part_a", (Column("id", "bigint"), Column("amount", "numeric(10,2)")))
    b = Table("exp.part_b", (Column("id", "bigint"), Column("amount", "numeric(10,2)")))

    def kn(overlap: int) -> CaseKnowledge:
        fact = Fact("s-1", "exp.part_a", FactKind.TABLE, "часть набора", {"sibling": "exp.part_b", "overlap_rows": overlap}, FactStatus.VERIFIED)
        return CaseKnowledge((a, b), (fact,))

    c = duckdb.connect()
    c.execute("CREATE SCHEMA exp")
    for name, rows in (("part_a", [(1, 10), (2, 20), (3, 30)]), ("part_b", [(2, 20), (3, 30), (4, 40)])):
        c.execute(f"CREATE TABLE exp.{name} (id BIGINT, amount DECIMAL(10,2))")
        for r in rows:
            c.execute(f"INSERT INTO exp.{name} VALUES (?, ?)", r)
    union_all = "SELECT SUM(amount) FROM (SELECT * FROM exp.part_a UNION ALL SELECT * FROM exp.part_b)"
    union = "SELECT SUM(amount) FROM (SELECT * FROM exp.part_a UNION SELECT * FROM exp.part_b)"
    assert c.execute(union_all).fetchall() != c.execute(union).fetchall()
    assert finding(union_all, kn(2)).message.key == "dup_overlap"
    assert finding(union, kn(2)).result is CheckState.CLEAN
    assert finding(union_all, kn(0)).result is CheckState.CLEAN  # перекрытия нет: UNION ALL верен


def test_distinct_of_a_measure_is_wrong_on_any_table_while_count_distinct_key_is_fine() -> None:
    orders = Table("sales.orders", (Column("order_id", "bigint"), Column("amount", "numeric(10,2)")))
    key = Fact("k-1", "sales.orders", FactKind.KEY, "ключ", {"columns": ["order_id"], "unique": True}, FactStatus.VERIFIED)
    kn = CaseKnowledge((orders,), (key,))
    rows = [(1, 10), (2, 10), (3, 30)]
    c = duckdb.connect()
    c.execute("CREATE SCHEMA sales")
    c.execute("CREATE TABLE sales.orders (order_id BIGINT, amount DECIMAL(10,2))")
    for r in rows:
        c.execute("INSERT INTO sales.orders VALUES (?, ?)", r)
    truth = c.execute("SELECT SUM(amount) FROM sales.orders").fetchall()
    for sql, ok in (
        ("SELECT SUM(amount) FROM sales.orders", True),
        ("SELECT SUM(DISTINCT amount) FROM sales.orders", False),
        ("SELECT AVG(DISTINCT amount) FROM sales.orders", False),
        ("SELECT SUM(amount) FROM (SELECT DISTINCT amount FROM sales.orders)", False),
        ("SELECT SUM(amount) FROM (SELECT DISTINCT order_id, amount FROM sales.orders)", True),
        ("SELECT COUNT(DISTINCT order_id) FROM sales.orders", True),
    ):
        if "SUM(" in sql:
            assert (c.execute(sql).fetchall() == truth) is ok, sql
        assert (finding(sql, kn).result is CheckState.CLEAN) is ok, sql


def test_the_unanswered_warning_names_the_repeats_and_how_to_remove_them() -> None:
    f = finding("SELECT COUNT(*) AS rides, SUM(amount) AS revenue FROM rentals", knowledge(None))
    assert f.result is CheckState.WARNING and f.message.key == "dup_rows" and f.message.params["table"] == "rentals"
    assert f.fix.key == "fix_dup_rows" and "DISTINCT" in f.fix.render("en")


# вид вопроса duplicate_rows: ответ -> (запрос по ответу, состояние), (запрос против ответа, состояние)
ANSWER_TABLE = [
    ("count_once", "SELECT COUNT(*) FROM (SELECT DISTINCT * FROM rentals)", CheckState.CLEAN, "SELECT COUNT(*) FROM rentals", CheckState.WARNING),
    ("count_all", "SELECT COUNT(*) FROM rentals", CheckState.CLEAN, "SELECT COUNT(*) FROM (SELECT DISTINCT * FROM rentals)", CheckState.WARNING),
    (None, "SELECT COUNT(*) FROM (SELECT DISTINCT * FROM rentals)", CheckState.CLEAN, "SELECT COUNT(*) FROM rentals", CheckState.WARNING),
]


@pytest.mark.parametrize("policy,agree,agree_state,against,against_state", ANSWER_TABLE)
def test_answer_table_on_a_query_that_follows_the_answer_and_one_that_does_not(policy, agree, agree_state, against, against_state) -> None:
    kn = knowledge(policy)
    assert finding(agree, kn).result is agree_state, (policy, agree)
    assert finding(against, kn).result is against_state, (policy, against)


def test_count_once_answer_does_not_switch_the_warning_off_and_is_named() -> None:
    f = finding("SELECT SUM(amount) FROM rentals", knowledge("count_once"))
    assert f.result is CheckState.WARNING and f.message.key == "dup_rows_answer"


def test_count_all_answer_is_clean_with_a_mark_for_the_passport() -> None:
    kn = knowledge("count_all")
    f = finding("SELECT COUNT(*), SUM(amount) FROM rentals", kn)
    assert f.result is CheckState.CLEAN and f.evidence["decisions"] == [{"kind": "duplicates", "table": "rentals", "answer": "count_all"}]
    query = build_request({"sql": "SELECT COUNT(*) AS n FROM rentals"}, kn).query
    passport = build_passport(make_result(query, column="n"), "n", (f,), kn)
    assert any(getattr(a, "key", "") == "pass_dup_decision" for a in passport.assumptions)


def test_against_the_answer_message_names_the_answer() -> None:
    f = finding("SELECT COUNT(*) FROM (SELECT DISTINCT * FROM rentals)", knowledge("count_all"))
    assert f.message.key == "dup_removed_answer" and "DISTINCT" in f.fix.render("en")


def test_table_without_repeats_and_other_tables_are_not_touched() -> None:
    kn = CaseKnowledge((TABLE, STATIONS), ())
    assert finding("SELECT COUNT(*) FROM rentals", kn).result is not CheckState.WARNING
    assert finding("SELECT COUNT(*) FROM stations", knowledge(None)).result is not CheckState.WARNING
    assert finding("SELECT MIN(ride_date), MAX(amount) FROM rentals", knowledge(None)).result is not CheckState.WARNING


def test_demo_steps_of_the_training_project() -> None:
    """«Всего за период» предупреждает, «Поездки без повторов» и «Выручка без повторов» нет (запросы учебного проекта)."""
    kn = knowledge(None, duplicates=90)
    wp = "ride_date >= DATE '2026-01-01' AND ride_date < DATE '2026-03-01'"
    total = f"SELECT count(*) AS rides, sum(amount) AS revenue FROM rentals WHERE {wp}"
    uniq = f"SELECT count(DISTINCT rental_id) AS rides FROM rentals WHERE {wp}"
    fixed = f"SELECT sum(amount) AS revenue FROM (SELECT DISTINCT * FROM rentals) WHERE {wp}"
    by_month = f"SELECT date_trunc('month', ride_date) AS month, count(*) AS rides FROM rentals WHERE {wp} GROUP BY 1"
    assert finding(total, kn).result is CheckState.WARNING
    assert finding(uniq, kn).result is CheckState.CLEAN
    assert finding(fixed, kn).result is CheckState.CLEAN
    assert finding(by_month, kn).result is CheckState.WARNING
