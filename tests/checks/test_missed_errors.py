"""Пропущенные ошибки: пять проверок, предупреждения. Каждая сверена с настоящими числами в
DuckDB: проверки молчат ровно на тех формах запроса, которые дали верное число, и предупреждают там, где число неверно.

Темы не из торговли: кадры, учёба, коммунальные тарифы, события.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import duckdb
import pytest

from analyst.checks import SqlChecker
from analyst.checks.evaluate import DEFAULT_CASES, CaseKnowledge, build_request, load_knowledge
from analyst.contracts import CheckState, Column, Fact, FactKind, FactStatus, Table

KN = load_knowledge(DEFAULT_CASES)["full"]
IDS = ("Ч-02", "Ч-03", "Ч-09", "Ч-10", "Ч-14", "Ч-15")


def norm(rows: list) -> list:
    def one(v):
        if isinstance(v, (Decimal, float)):
            return round(float(v), 6)
        return v.isoformat() if isinstance(v, date) else v
    return sorted(tuple(one(v) for v in row) for row in rows)


def verdict(sql: str, knowledge=KN) -> dict[str, CheckState]:
    request = build_request({"sql": sql}, knowledge)
    return {f.id: f.result for f in SqlChecker(None, ids=IDS).check_text(request)}


def quiet(sql: str, knowledge=KN) -> bool:
    return all(r is CheckState.CLEAN for r in verdict(sql, knowledge).values())


def compare(con, truth: str, forms: dict[str, str], knowledge=KN) -> None:
    """Проверки молчат на форме ровно тогда, когда её число равно прямому расчёту."""
    want = norm(con.execute(truth).fetchall())
    equal_seen = unequal_seen = 0
    for name, sql in forms.items():
        equal = norm(con.execute(sql).fetchall()) == want
        equal_seen += equal
        unequal_seen += not equal
        assert quiet(sql, knowledge) == equal, f"{name}: число {'верно' if equal else 'неверно'}, проверки молчат: {quiet(sql, knowledge)} ({verdict(sql, knowledge)})"
    assert equal_seen and unequal_seen, "примеры не различают верные и неверные формы"


# --- 1. период действия не ограничен, в том числе при подсчёте различных -----------------

PERIODS = [  # emp_id, position_id, valid_from, valid_to, salary, grade
    (1, 1, "2026-01-01", "2026-03-01", 100, 1), (1, 2, "2026-03-01", None, 150, 2), (2, 1, "2026-01-01", "2026-02-01", 90, 1),
    (3, 1, "2026-02-01", None, 80, 1), (4, 2, "2026-03-10", None, 70, 2), (5, 1, "2026-01-01", None, 60, 1),
]


@pytest.fixture
def hr() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE SCHEMA hr")
    con.execute("CREATE TABLE hr.position_period (emp_id BIGINT, position_id INTEGER, valid_from DATE, valid_to DATE, salary DECIMAL(18,2), grade INTEGER)")
    for row in PERIODS:
        con.execute("INSERT INTO hr.position_period VALUES (?, ?, ?, ?, ?, ?)", row)
    return con


def test_periods_without_date_restriction_even_when_counting_distinct(hr) -> None:
    on = "DATE '2026-03-15'"
    hr_forms = {
        "range": f"SELECT COUNT(DISTINCT emp_id) FROM hr.position_period WHERE valid_from <= {on} AND (valid_to IS NULL OR valid_to > {on})",
        "coalesce": f"SELECT COUNT(DISTINCT emp_id) FROM hr.position_period WHERE {on} >= valid_from AND {on} < COALESCE(valid_to, DATE '9999-12-31')",
        "rows_in_window": f"SELECT COUNT(*) FROM hr.position_period WHERE valid_from <= {on} AND (valid_to IS NULL OR valid_to > {on})",
        "current": "SELECT COUNT(DISTINCT emp_id) FROM hr.position_period WHERE valid_to IS NULL",
        "overlap_window": "SELECT COUNT(DISTINCT emp_id) FROM hr.position_period WHERE valid_from < DATE '2026-03-16' AND (valid_to IS NULL OR valid_to > DATE '2026-03-15')",
        "everything_distinct": "SELECT COUNT(DISTINCT emp_id) FROM hr.position_period",
        "everything_rows": "SELECT COUNT(*) FROM hr.position_period",
        "other_filter": "SELECT COUNT(DISTINCT emp_id) FROM hr.position_period WHERE grade >= 1",
    }
    compare(hr, f"SELECT COUNT(DISTINCT emp_id) FROM hr.position_period WHERE valid_from <= {on} AND (valid_to IS NULL OR valid_to > {on})", hr_forms)


def test_period_text_names_what_is_missing_and_does_not_demand_a_rewrite() -> None:
    f = {x.id: x for x in SqlChecker(None, ids=("Ч-14",)).check_text(build_request({"sql": "SELECT COUNT(DISTINCT emp_id) FROM hr.position_period"}, KN))}["Ч-14"]
    assert f.result is CheckState.WARNING
    assert "valid_from" in f.message and "сейчас" in f.message and "не ограничен" in f.message


# --- 2. версия закреплена константой или берутся все версии ---------------------------------

ATTEMPTS = [  # student, course, attempt_no, score
    (1, 1, 1, 50), (1, 1, 2, 70), (1, 1, 3, 90), (2, 1, 1, 60), (3, 1, 1, 40), (3, 1, 2, 80),
]


@pytest.fixture
def edu() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE SCHEMA edu")
    con.execute("CREATE TABLE edu.attempt (student_id BIGINT, course_id INTEGER, attempt_no INTEGER, score DECIMAL(5,2), passed_at TIMESTAMPTZ, duration_min DECIMAL(10,2))")
    for s, c, n, sc in ATTEMPTS:
        con.execute("INSERT INTO edu.attempt VALUES (?, ?, ?, ?, NULL, NULL)", (s, c, n, sc))
    return con


def test_version_pinned_by_constant_or_all_versions_but_latest_stays_quiet(edu) -> None:
    latest = "SELECT AVG(score) FROM edu.attempt a WHERE attempt_no = (SELECT MAX(x.attempt_no) FROM edu.attempt x WHERE x.student_id = a.student_id AND x.course_id = a.course_id)"
    forms = {
        "max_subquery": latest,
        "not_exists_newer": "SELECT AVG(score) FROM edu.attempt a WHERE NOT EXISTS (SELECT 1 FROM edu.attempt n WHERE n.student_id = a.student_id AND n.course_id = a.course_id AND n.attempt_no > a.attempt_no)",
        "window": "WITH r AS (SELECT score, row_number() OVER (PARTITION BY student_id, course_id ORDER BY attempt_no DESC) AS rn FROM edu.attempt) SELECT AVG(score) FROM r WHERE rn = 1",
        "distinct_on": "SELECT AVG(score) FROM (SELECT DISTINCT ON (student_id, course_id) score FROM edu.attempt ORDER BY student_id, course_id, attempt_no DESC) t",
        "all_versions": "SELECT AVG(score) FROM edu.attempt",
        "first_only": "SELECT AVG(score) FROM edu.attempt WHERE attempt_no = 1",
        "second_only": "SELECT AVG(score) FROM edu.attempt WHERE attempt_no = 2",
        "no_other_condition": "SELECT AVG(score) FROM edu.attempt WHERE course_id = 1",
    }
    compare(edu, latest, forms)


def test_pinned_version_text() -> None:
    f = {x.id: x for x in SqlChecker(None, ids=("Ч-14",)).check_text(build_request({"sql": "SELECT AVG(score) FROM edu.attempt WHERE attempt_no = 1"}, KN))}["Ч-14"]
    assert f.result is CheckState.WARNING and "константой 1" in f.message and "аудит" in f.message


# --- 3. длина периода: включительный конец и обрезка по окну --------------------------------

LEN_DAYS = [  # service, rate, valid_from, valid_to (конец включительный)
    (1, 10, "2026-01-10", "2026-02-15"), (1, 20, "2026-02-16", "2026-03-20"), (2, 30, "2026-01-01", "2026-12-31"),
]


def tariffs(table: str) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE SCHEMA util")
    con.execute(f"CREATE TABLE util.{table} (service_id INTEGER, rate DOUBLE, valid_from DATE, valid_to DATE)")
    for row in LEN_DAYS:
        con.execute(f"INSERT INTO util.{table} VALUES (?, ?, ?, ?)", row)
    return con


def test_period_length_without_plus_one_when_end_is_inclusive() -> None:
    con = tariffs("tariff_day")  # знание: конец включительный
    t = "util.tariff_day"
    compare(con, f"SELECT SUM(valid_to - valid_from + 1) FROM {t}", {
        "plus_one": f"SELECT SUM(valid_to - valid_from + 1) FROM {t}",
        "plus_one_paren": f"SELECT SUM((valid_to - valid_from) + 1) FROM {t}",
        "one_first": f"SELECT SUM(1 + valid_to - valid_from) FROM {t}",
        "no_correction": f"SELECT SUM(valid_to - valid_from) FROM {t}",
    })


def test_period_length_extra_day_when_end_is_exclusive() -> None:
    con = tariffs("tariff")  # знание: конец не включительный
    t = "util.tariff"
    compare(con, f"SELECT SUM(valid_to - valid_from) FROM {t}", {
        "difference": f"SELECT SUM(valid_to - valid_from) FROM {t}",
        "extra_day": f"SELECT SUM(valid_to - valid_from + 1) FROM {t}",
    })


def test_period_length_clipped_to_the_query_window() -> None:
    con = tariffs("tariff_day")
    t = "util.tariff_day"
    window = "valid_from < DATE '2026-03-01' AND valid_to >= DATE '2026-02-01'"
    clipped = f"SELECT SUM(LEAST(valid_to, DATE '2026-02-28') - GREATEST(valid_from, DATE '2026-02-01') + 1) FROM {t} WHERE {window}"
    compare(con, clipped, {
        "clipped": clipped,
        "unclipped": f"SELECT SUM(valid_to - valid_from + 1) FROM {t} WHERE {window}",
        "clipped_no_plus_one": f"SELECT SUM(LEAST(valid_to, DATE '2026-02-28') - GREATEST(valid_from, DATE '2026-02-01')) FROM {t} WHERE {window}",
    })


def test_period_length_with_unknown_end_is_not_checked_and_says_what_to_find_out() -> None:
    f = {x.id: x for x in SqlChecker(None, ids=("Ч-14",)).check_text(build_request({"sql": "SELECT SUM(valid_to - valid_from) FROM util.tariff_unk"}, KN))}["Ч-14"]
    assert f.result is CheckState.NOT_CHECKED and f.message.key == "pl_unknown"


def test_whole_period_length_without_a_window_is_a_report_about_the_period() -> None:
    assert quiet("SELECT SUM(valid_to - valid_from + 1) FROM util.tariff_day")


# --- 4. литерал времени со смещением, не равным поясу проекта --------------------------------


class ZoneKnowledge(CaseKnowledge):
    def __init__(self, base: CaseKnowledge, zone: str | None) -> None:
        super().__init__(base.tables(), base.facts())
        self.project_timezone = zone


EVENT_TABLES = (Table("ops.event", (Column("event_id", "bigint"), Column("happened_at", "timestamptz"))),)
EVENT_FACTS = (
    Fact("v-1", "ops.event", FactKind.KEY, "Событие", {"columns": ["event_id"], "unique": True}, FactStatus.VERIFIED),
    Fact("v-2", "ops.event", FactKind.DATE, "Время хранится в UTC", {"column": "happened_at", "role": "main", "timezone": "utc_stored"}, FactStatus.CONFIRMED),
)


def events() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.execute("CREATE SCHEMA ops")
    con.execute("CREATE TABLE ops.event (event_id BIGINT, happened_at TIMESTAMPTZ)")
    for i, ts in enumerate(["2026-02-28 18:30:00+00", "2026-02-28 19:30:00+00", "2026-03-01 10:00:00+00",
                            "2026-03-01 18:59:00+00", "2026-03-02 02:00:00+00"], 1):
        con.execute("INSERT INTO ops.event VALUES (?, ?)", (i, ts))
    return con


@pytest.mark.parametrize("zone", ["+05:00", "Asia/Almaty"])
def test_time_literal_with_offset_other_than_the_project_zone(zone: str) -> None:
    kn = ZoneKnowledge(CaseKnowledge(EVENT_TABLES, EVENT_FACTS), zone)
    con = events()
    day = "SELECT COUNT(*) FROM ops.event WHERE happened_at >= '{a}' AND happened_at < '{b}'"
    truth = day.format(a="2026-03-01 00:00:00+05", b="2026-03-02 00:00:00+05")
    compare(con, truth, {
        "local_offset": truth,
        "local_offset_colon": day.format(a="2026-03-01 00:00:00+05:00", b="2026-03-02 00:00:00+05:00"),
        "utc_z": day.format(a="2026-03-01 00:00:00Z", b="2026-03-02 00:00:00Z"),
        "utc_plus_zero": day.format(a="2026-03-01 00:00:00+00", b="2026-03-02 00:00:00+00"),
        "other_offset": day.format(a="2026-03-01 00:00:00+03", b="2026-03-02 00:00:00+03"),
        "at_time_zone": "SELECT COUNT(*) FROM ops.event WHERE CAST(happened_at AT TIME ZONE 'Asia/Almaty' AS DATE) = DATE '2026-03-01'",
    }, kn)


def test_time_literal_offset_without_project_zone_is_not_checked() -> None:
    kn = ZoneKnowledge(CaseKnowledge(EVENT_TABLES, EVENT_FACTS), None)
    f = {x.id: x for x in SqlChecker(None, ids=("Ч-15",)).check_text(build_request({"sql": "SELECT COUNT(*) FROM ops.event WHERE happened_at >= '2026-03-01 00:00:00+00'"}, kn))}["Ч-15"]
    assert f.result is CheckState.NOT_CHECKED and "пояс проекта" in f.message


def test_date_only_literal_and_plain_timestamp_columns_are_quiet() -> None:
    kn = ZoneKnowledge(CaseKnowledge(EVENT_TABLES, EVENT_FACTS), "+05:00")
    assert quiet("SELECT COUNT(*) FROM ops.event WHERE happened_at >= DATE '2026-03-01'", kn)
    assert quiet("SELECT COUNT(*) FROM mfg.shift_log WHERE started_at >= '2026-03-01 00:00:00+00'")  # колонка без пояса


# --- 5. отношение двух колонок внутри AVG -------------------------------------------------------


POINTS_KN = CaseKnowledge(
    (*KN.tables(), Table("edu.points", (Column("id", "bigint"), Column("earned", "numeric(8,2)"), Column("possible", "numeric(8,2)")))),
    (*KN.facts(), Fact("pt-1", "edu.points", FactKind.KEY, "Строка", {"columns": ["id"], "unique": True}, FactStatus.VERIFIED)),
)


@pytest.fixture
def exams() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE SCHEMA edu")
    con.execute("CREATE TABLE edu.points (id BIGINT, earned DECIMAL(8,2), possible DECIMAL(8,2))")
    for i, (sc, mx) in enumerate([(10, 10), (5, 20), (30, 40), (1, 4), (20, 50)], 1):
        con.execute("INSERT INTO edu.points VALUES (?, ?, ?)", (i, sc, mx))
    return con


def test_average_of_row_ratios_against_ratio_of_sums(exams) -> None:
    truth = "SELECT SUM(earned) / SUM(possible) FROM edu.points"
    compare(exams, truth, {
        "ratio_of_sums": truth,
        "ratio_of_sums_cast": "SELECT CAST(SUM(earned) AS DOUBLE) / SUM(possible) FROM edu.points",
        "average_of_ratios": "SELECT AVG(earned / possible) FROM edu.points",
        "average_of_percents": "SELECT AVG(earned * 100.0 / possible) / 100 FROM edu.points",
    }, POINTS_KN)


def test_named_row_percent_and_stored_share_stay_quiet() -> None:
    facts = (*POINTS_KN.facts(), Fact("p-1", "edu.points", FactKind.MEASURE, "Процент по строке", {"name": "pct", "sql": "earned * 100.0 / possible", "table": "edu.points", "additive": "нет"}, FactStatus.CONFIRMED))
    kn = CaseKnowledge(POINTS_KN.tables(), facts)
    assert quiet("SELECT AVG(earned * 100.0 / possible) FROM edu.points", kn)
    assert quiet("SELECT AVG(share) FROM edu.exam")
    assert quiet("SELECT AVG(score / 2) FROM edu.exam")  # делитель — число
