"""Примеры проверок, записанные данными (tests/checks/cases), и свойства сборки находок."""

from __future__ import annotations

import asyncio
import time
from datetime import date

import pytest

from analyst.checks import ALL_CHECK_IDS, SqlChecker, SqlPassportBuilder, build_passport
from analyst.checks.evaluate import (
    DEFAULT_CASES,
    build_guard,
    build_request,
    load_cases,
    load_knowledge,
    make_result,
    run_cases,
)
from analyst.contracts import (
    STAGE0_CHECKS,
    Author,
    CheckRequest,
    CheckState,
    DateRange,
    FactStatus,
    PassportBuilder,
    Query,
)

KNOWLEDGE = load_knowledge(DEFAULT_CASES)
# Известные пропуски: примеры верные, проверка их не берёт. Описаны в checks/README.md.
KNOWN_GAPS: set[str] = set()

ALL_CASES = [
    (check_id, case) for check_id, cases in load_cases(DEFAULT_CASES) for case in cases
]


@pytest.mark.parametrize("check_id,case", ALL_CASES, ids=[c["id"] for _, c in ALL_CASES])
def test_case(check_id: str, case: dict) -> None:
    if case["id"] in KNOWN_GAPS:
        pytest.xfail("известный пропуск, см. README")
    request = build_request(case, KNOWLEDGE[case.get("knowledge", "full")])
    findings = SqlChecker(build_guard(case), ids=ALL_CHECK_IDS).check_text(request)
    assert [f.id for f in findings] == list(ALL_CHECK_IDS)
    finding = next(f for f in findings if f.id == check_id)
    assert finding.result.value == case["expect"], f"{case['why']} | {finding.message}"
    if finding.result is not CheckState.CLEAN:
        assert finding.message


def test_at_least_five_fire_and_five_silent_per_check() -> None:
    stats = run_cases()
    for check_id in ALL_CHECK_IDS:
        st = stats[check_id]
        assert len(st.of("fire")) >= 5, check_id
        assert len(st.of("silent")) >= 5, check_id


def test_rates_meet_reference_on_own_cases() -> None:
    for check_id, st in run_cases().items():
        found, fire = st.found
        bad, silent = st.false_alarms
        assert found / fire >= 0.9, check_id
        assert bad / silent <= 0.1, check_id  # ориентир 5 %: на малом числе примеров один сбой — 7 %


def test_text_checks_are_fast() -> None:
    assert max(o.ms for st in run_cases().values() for o in st.outcomes) < 300


@pytest.mark.parametrize(
    "sql",
    ["", "SELECT 1; SELECT 2", "DELETE FROM dwh.fact_po", "hello world", "SELECT SUM(", "SELECT {{x"],
)
def test_unparsed_is_never_clean(sql: str) -> None:
    request = CheckRequest(Query(sql, "warehouse", Author.AGENT), KNOWLEDGE["full"])
    findings = SqlChecker(None).check_text(request)
    assert len(findings) == len(STAGE0_CHECKS)
    for f in findings:
        assert f.result is not CheckState.CLEAN, (f.id, sql)
        assert f.message


def test_async_check_ignores_probe_and_returns_all() -> None:
    query = Query("SELECT SUM(amount) FROM dwh.fact_sales", "warehouse", Author.AGENT)
    request = CheckRequest(query, KNOWLEDGE["full"], result=make_result(query), probe=None)
    findings = asyncio.run(SqlChecker(None).check(request))
    assert [f.id for f in findings] == list(STAGE0_CHECKS)
    by_id = {f.id: f for f in findings}
    assert by_id["Ч-01"].result is CheckState.NOT_CHECKED  # защита не передана
    assert by_id["Ч-02"].result is CheckState.CLEAN


def test_without_knowledge_say_so() -> None:
    query = Query("SELECT SUM(qty) FROM dwh.fact_po_item", "warehouse", Author.AGENT)
    findings = SqlChecker(None).check_text(CheckRequest(query, KNOWLEDGE["none"]))
    by_id = {f.id: f for f in findings}
    for check_id in ("Ч-08", "Ч-09"):
        assert by_id[check_id].result is CheckState.NOT_CHECKED
        assert "Знаний" in by_id[check_id].message or "знаний" in by_id[check_id].message


def test_text_alone_never_blocks_fanout_or_units() -> None:
    # без запросов к данным Ч-02 и Ч-08 — не выше предупреждения
    for check_id, cases in load_cases(DEFAULT_CASES):
        if check_id not in ("Ч-02", "Ч-08"):
            continue
        for case in cases:
            request = build_request(case, KNOWLEDGE[case.get("knowledge", "full")])
            finding = next(f for f in SqlChecker(None).check_text(request) if f.id == check_id)
            assert finding.result is not CheckState.BLOCKED


def test_cyrillic_param_names_survive() -> None:
    sql = (
        "SELECT SUM(amount) FROM dwh.fact_po WHERE ordered_at >= {{период.start}} "
        "AND ordered_at < {{период.end}}"
    )
    params = {"период": DateRange(date(2026, 11, 1), date(2026, 12, 1))}
    query = Query(sql, "warehouse", Author.AGENT, params)
    findings = SqlChecker(None).check_text(CheckRequest(query, KNOWLEDGE["full"]))
    assert next(f for f in findings if f.id == "Ч-06").result is CheckState.CLEAN


# --- паспорт --------------------------------------------------------------------------


def _passport(sql: str, knowledge: str = "full", params: dict | None = None):
    query = Query(sql, "warehouse", Author.AGENT, params or {})
    result = make_result(query)
    kn = KNOWLEDGE[knowledge]
    findings = SqlChecker(None).check_text(CheckRequest(query, kn, result=result))
    return build_passport(result, "amount", findings, kn), findings


def test_passport_fields() -> None:
    sql = (
        "SELECT SUM(o.amount) AS amount FROM dwh.fact_po o JOIN dwh.dim_supplier s "
        "ON s.supplier_id = o.supplier_id WHERE o.ordered_at >= {{period.start}} "
        "AND o.ordered_at < {{period.end}} AND o.currency = 'KZT'"
    )
    period = DateRange(date(2026, 11, 1), date(2026, 12, 1))
    p, findings = _passport(sql, params={"period": period})
    assert p.result == "r-0001" and p.column == "amount" and p.unit == "KZT"
    assert p.source == "warehouse"
    assert p.period == period and p.period_column == "ordered_at"
    assert p.filters == ("o.currency = 'KZT'",)
    assert p.tables == ("dwh.fact_po", "dwh.dim_supplier")
    ids = {i for i, _ in p.knowledge}
    assert {"k-20", "k-30"} <= ids
    assert p.checks == tuple(findings) and len(p.checks) == len(STAGE0_CHECKS)
    assert p.truncated is False


def test_passport_assumptions_from_assumed_facts() -> None:
    sql = "SELECT SUM(amount) FROM dwh.fact_po WHERE ordered_at >= '2026-11-01'"
    p, _ = _passport(sql, knowledge="assumed_dates")
    assert ("k-20", FactStatus.ASSUMED) in p.knowledge
    assert any("Главная дата" in a for a in p.assumptions)
    assert p.state is CheckState.WARNING


def test_passport_built_even_if_query_not_parsed() -> None:
    p, _ = _passport("SELECT SUM(")
    assert p.tables == () and p.filters == ()
    assert any("не разобран" in a for a in p.assumptions)
    assert p.state is CheckState.NOT_CHECKED


def test_passport_builder_protocol() -> None:
    builder: PassportBuilder = SqlPassportBuilder()
    query = Query("SELECT SUM(amount) FROM dwh.fact_sales", "warehouse", Author.AGENT)
    result = make_result(query, truncated=True)
    findings = SqlChecker(None).check_text(CheckRequest(query, KNOWLEDGE["full"], result=result))
    passport = builder.build(result, "amount", findings, KNOWLEDGE["full"])
    assert passport.truncated is True
    assert passport.state is CheckState.BLOCKED  # Ч-12: результат обрезан


def test_check_time_budget_for_complex_query() -> None:
    sql = (
        "WITH a AS (SELECT * FROM dwh.fact_po WHERE ordered_at >= {{period.start}}), "
        "b AS (SELECT po_id, SUM(amount) t FROM dwh.fact_po_item GROUP BY po_id) "
        "SELECT s.region, SUM(a.amount) OVER (PARTITION BY s.region) FROM a "
        "JOIN b ON b.po_id = a.po_id JOIN dwh.dim_supplier s ON s.supplier_id = a.supplier_id "
        "UNION ALL SELECT 'x', 1"
    )
    query = Query(sql, "warehouse", Author.AGENT)
    request = CheckRequest(query, KNOWLEDGE["full"])
    started = time.perf_counter()
    SqlChecker(None).check_text(request)
    assert time.perf_counter() - started < 0.3
