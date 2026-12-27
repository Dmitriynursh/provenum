"""Ответ человека `version_pick` (last, first, all, by_question) у ключа с версией: форма запроса сверяется с ответом, число из DuckDB."""

from __future__ import annotations

import duckdb
import pytest

from analyst.checks import SqlChecker
from analyst.checks.evaluate import CaseKnowledge, build_request
from analyst.contracts import CheckState, Column, Fact, FactKind, FactStatus, Table

ATTEMPTS = [(1, 1, 1, 50), (1, 1, 2, 70), (1, 1, 3, 90), (2, 1, 1, 60), (3, 1, 1, 40), (3, 1, 2, 80)]
TABLE = Table("edu.attempt", (Column("student_id", "bigint"), Column("course_id", "bigint"), Column("attempt_no", "integer"), Column("score", "integer")))
SUB = "(SELECT {fn}(attempt_no) FROM edu.attempt b WHERE b.student_id = a.student_id AND b.course_id = a.course_id)"
RN = "(SELECT *, row_number() OVER (PARTITION BY student_id, course_id ORDER BY attempt_no {d}) AS rn FROM edu.attempt) WHERE rn = 1"

FORMS = {
    "max_subquery": f"SELECT SUM(score) FROM edu.attempt a WHERE attempt_no = {SUB.format(fn='MAX')}",
    "min_subquery": f"SELECT SUM(score) FROM edu.attempt a WHERE attempt_no = {SUB.format(fn='MIN')}",
    "row_number_desc": f"SELECT SUM(score) FROM {RN.format(d='DESC')}",
    "row_number_asc": f"SELECT SUM(score) FROM {RN.format(d='ASC')}",
    "distinct_on_desc": "SELECT SUM(score) FROM (SELECT DISTINCT ON (student_id, course_id) * FROM edu.attempt ORDER BY student_id, course_id, attempt_no DESC)",
    "not_exists_newer": "SELECT SUM(score) FROM edu.attempt a WHERE NOT EXISTS (SELECT 1 FROM edu.attempt b WHERE b.student_id = a.student_id AND b.course_id = a.course_id AND b.attempt_no > a.attempt_no)",
    "not_exists_older": "SELECT SUM(score) FROM edu.attempt a WHERE NOT EXISTS (SELECT 1 FROM edu.attempt b WHERE b.student_id = a.student_id AND b.course_id = a.course_id AND b.attempt_no < a.attempt_no)",
    "pinned_first": "SELECT SUM(score) FROM edu.attempt WHERE attempt_no = 1",
    "all_versions": "SELECT SUM(score) FROM edu.attempt",
    "up_to_two": "SELECT SUM(score) FROM edu.attempt WHERE attempt_no <= 2",
}
LAST = {"max_subquery", "row_number_desc", "distinct_on_desc", "not_exists_newer"}
FIRST = {"min_subquery", "row_number_asc", "not_exists_older", "pinned_first"}


def knowledge(pick: str | None) -> CaseKnowledge:
    data = {"columns": ["student_id", "course_id", "attempt_no"], "unique": True, "entity": ["student_id", "course_id"], "version": "attempt_no", "multi_share": 0.5}
    if pick:
        data["version_pick"] = pick
    return CaseKnowledge((TABLE,), (Fact("k1", "edu.attempt", FactKind.KEY, "версии", data, FactStatus.CONFIRMED if pick else FactStatus.ASSUMED, (), True),))


@pytest.fixture
def con() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE SCHEMA edu")
    c.execute("CREATE TABLE edu.attempt (student_id BIGINT, course_id BIGINT, attempt_no INTEGER, score INTEGER)")
    for r in ATTEMPTS:
        c.execute("INSERT INTO edu.attempt VALUES (?, ?, ?, ?)", r)
    return c


def state(sql: str, pick: str | None) -> CheckState:
    return {f.id: f for f in SqlChecker(None, ids=("Ч-14",)).check_text(build_request({"sql": sql}, knowledge(pick)))}["Ч-14"].result


def expected(pick: str, name: str) -> CheckState:
    if pick == "last":
        return CheckState.CLEAN if name in LAST else CheckState.WARNING if name in FIRST | {"all_versions"} else CheckState.NOT_CHECKED
    if pick == "first":
        return CheckState.CLEAN if name in FIRST else CheckState.WARNING if name in LAST | {"all_versions"} else CheckState.NOT_CHECKED
    return CheckState.CLEAN if name == "all_versions" else CheckState.WARNING if name in LAST | FIRST else CheckState.NOT_CHECKED


@pytest.mark.parametrize("pick", ["last", "first", "all"])
def test_each_answer_accepts_only_the_forms_that_follow_it(con, pick) -> None:
    truth = {"last": 230, "first": 150, "all": 390}[pick]
    for name, sql in FORMS.items():
        got = state(sql, pick)
        assert got is expected(pick, name), (pick, name, got)
        if got is CheckState.CLEAN:
            assert con.execute(sql).fetchall()[0][0] == truth, (pick, name)  # «чисто» только на верном числе


def test_numbers_of_the_forms_differ_so_a_wrong_form_cannot_pass_by_chance(con) -> None:
    assert {con.execute(FORMS[n]).fetchall()[0][0] for n in ("max_subquery", "min_subquery", "all_versions")} == {230, 150, 390}


def test_by_question_and_no_answer_keep_the_general_rule() -> None:
    assert state(FORMS["all_versions"], "by_question") is CheckState.WARNING and state(FORMS["all_versions"], None) is CheckState.WARNING
