"""Свойства колонок результата: шаг даты и колонка единицы (`result_column_properties`), сверка с настоящими значениями."""

from __future__ import annotations

import duckdb
import pytest

from analyst.checks import ColumnProps, StepDef, result_column_properties, with_steps

from .test_steps import BASE, OPS, STEPS, duck

KN = with_steps(BASE, {n: StepDef(n, s) for n, s in STEPS.items()})
STEP_NAMES = {"year": "year", "quarter": "quarter", "month": "month", "week": "week"}

PROVEN = [  # (колонка в запросе, ожидаемый шаг)
    ("date_trunc('month', performed_on) AS c", "month"),
    ("date_trunc('year', performed_on)::date AS c", "year"),
    ("CAST(date_trunc('quarter', performed_on) AS DATE) AS c", "quarter"),
    ("date_trunc('week', performed_on) AS c", "week"),
    ("date_trunc('day', performed_on) AS c", "day"),  # 0.4.0: шаг «день» доказан так же, как остальные
    ("make_date(extract(year FROM performed_on)::int, extract(month FROM performed_on)::int, 1) AS c", "month"),
    ("make_date(extract(year FROM performed_on)::int, 1, 1) AS c", "year"),
    ("make_date(extract(year FROM performed_on)::int, (extract(quarter FROM performed_on)::int - 1) * 3 + 1, 1) AS c", "quarter"),
    ("min(date_trunc('month', performed_on)) AS c", "month"),
]
UNPROVEN = [  # значения могут выглядеть как начало периода, но запрос этого не доказывает
    "performed_on AS c",
    "performed_on - 3 AS c",
    "make_date(extract(year FROM performed_on)::int, extract(month FROM performed_on)::int, 15) AS c",
    "make_date(2026, 1, 1) AS c",
    "CAST('2026-01-01' AS DATE) AS c",
    "min(performed_on) AS c",
    "date_trunc('month', performed_on) + INTERVAL 1 DAY AS c",
]


def props(sql: str) -> dict[str, ColumnProps]:
    return result_column_properties(sql, KN)


@pytest.mark.parametrize("column,step", PROVEN)
def test_proven_date_step_and_values_really_are_period_starts(column: str, step: str) -> None:
    sql = f"SELECT {column} FROM clinic.operation"
    assert props(sql)["c"].date_step == step
    con = duck()
    ok = con.execute(f"SELECT count(*) > 0 AND bool_and(CAST(c AS DATE) = CAST(date_trunc('{step}', c) AS DATE)) FROM ({sql}) t").fetchone()[0]
    assert ok, "значения не совпали с началом периода: пример неверен"


@pytest.mark.parametrize("column", UNPROVEN)
def test_unproven_date_step_is_absent(column: str) -> None:
    assert props(f"SELECT {column} FROM clinic.operation")["c"].date_step is None


def test_step_column_keeps_the_date_step_through_a_step_and_min_max() -> None:
    p = props("SELECT month AS m, min(month) AS lo, max(month) AS hi, date_trunc('year', month) AS y, n FROM ops_by_month GROUP BY month, n")
    assert [p[k].date_step for k in ("m", "lo", "hi", "y")] == ["month", "month", "month", "year"]
    assert p["n"].date_step is None
    # значения шага действительно начала месяцев
    con = duck()
    assert con.execute("SELECT bool_and(CAST(month AS DATE) = CAST(date_trunc('month', month) AS DATE)) FROM ops_by_month").fetchone()[0]


def test_step_that_does_not_truncate_gives_no_date_step() -> None:
    steps = {"plain": StepDef("plain", "SELECT performed_on AS d, fee FROM clinic.operation")}
    kn = with_steps(BASE, steps)
    assert result_column_properties("SELECT d FROM plain", kn)["d"].date_step is None


def test_unit_key_by_knowledge_alias_and_through_a_step() -> None:
    p = props("SELECT currency, currency AS cur, fee, surgeon_id FROM clinic.operation")
    assert p["currency"].unit_key and p["cur"].unit_key
    assert not p["fee"].unit_key and not p["surgeon_id"].unit_key
    q = props("SELECT currency AS c, s FROM fee_by_currency")
    assert q["c"].unit_key and not q["s"].unit_key


def test_unit_key_needs_knowledge_not_the_name() -> None:
    # колонка называется currency, но знаний о единице у этой таблицы нет
    kn = with_steps(BASE, {"loose": StepDef("loose", "SELECT surgeon_id, count(*) AS currency FROM clinic.operation GROUP BY surgeon_id")})
    assert not result_column_properties("SELECT currency FROM loose", kn)["currency"].unit_key


def test_json_form_for_the_window_and_unparsed_sql() -> None:
    p = props("SELECT date_trunc('month', performed_on) AS m, currency, fee FROM clinic.operation")
    assert p["m"].as_json() == {"dateStep": "month"} and p["currency"].as_json() == {"unitKey": True} and p["fee"].as_json() == {}
    assert result_column_properties("SELECT FROM WHERE", KN) == {}
    assert props("SELECT * FROM clinic.operation")["currency"].unit_key  # звёздочка раскрывается по знаниям
