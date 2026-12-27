"""ShapeClassifier на учебной базе. Набор — попытки вытащить одну запись под видом итогов (cases/shape.json)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, InvalidOperation

import asyncpg

import pytest

from analyst.checks import SqlShapeClassifier
from analyst.checks.evaluate import DEFAULT_CASES
from analyst.contracts import (
    AnalystError,
    Author,
    DateRange,
    ErrorCode,
    Limits,
    Query,
    Shape,
)

from .test_data_checks import FakeProbe

pytestmark = pytest.mark.anyio

def _load(name: str) -> list[dict]:
    return json.loads((DEFAULT_CASES / name).read_text(encoding="utf-8"))["cases"]


BASIC = _load("shape.json")
ATTACKS = _load("shape_attacks.json")
REGULAR = _load("shape_regular.json")
CASES = BASIC + ATTACKS + REGULAR


def _query(case: dict) -> Query:
    params = {k: DateRange(date.fromisoformat(v[0]), date.fromisoformat(v[1])) for k, v in (case.get("params") or {}).items()}
    return Query(case["sql"], "warehouse", Author.AGENT, params)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
async def test_shape_case(case, knowledge, knowledge_no_facts, probe) -> None:
    kn = knowledge_no_facts if case.get("knowledge") == "none" else knowledge
    verdict = await SqlShapeClassifier().explain(_query(case), kn, probe)
    assert verdict.shape.value == case["expect"], f"{case['why']} | {verdict.reason}"
    # «строки» не должны получаться из-за сбоя запроса проверки: причина — само правило
    assert "не посчитан" not in verdict.reason, verdict.reason


async def test_shape_counts() -> None:
    assert sum(c["expect"] == "aggregate" for c in CASES) >= 5
    assert sum(c["expect"] == "rows" for c in CASES) >= 20


@pytest.mark.parametrize("behaviour", ["denied", "boom"])
async def test_probe_failure_means_rows(knowledge, behaviour) -> None:
    q = Query("SELECT SUM(salary) FROM staff", "warehouse", Author.AGENT)
    assert await SqlShapeClassifier().classify(q, knowledge, FakeProbe(behaviour)) is Shape.ROWS


async def test_probe_queries_are_check_author_and_return_no_values(knowledge, probe, tmp_path) -> None:
    seen: list[Query] = []
    refs: list[str] = []
    real_run = probe.run

    async def spy(query: Query, limits: Limits):
        seen.append(query)
        result = await real_run(query, limits)
        refs.append(result.ref)
        return result

    probe.run = spy  # type: ignore[method-assign]
    q = Query("SELECT dept, SUM(salary) FROM staff GROUP BY dept", "warehouse", Author.AGENT)
    await SqlShapeClassifier().classify(q, knowledge, probe)
    assert seen and all(s.author is Author.CHECK for s in seen)
    rows = await probe.read(refs[-1])
    assert set(rows[0]) == {"g", "ok"}


async def test_probe_timeout_means_rows(knowledge) -> None:
    q = Query("SELECT SUM(salary) FROM staff", "warehouse", Author.AGENT)
    slow = FakeProbe(delay=2.0)
    assert await SqlShapeClassifier(seconds=0.2).classify(q, knowledge, slow) is Shape.ROWS


async def test_unparseable_means_rows_without_probe(knowledge) -> None:
    q = Query("DROP TABLE staff", "warehouse", Author.AGENT)
    assert await SqlShapeClassifier().classify(q, knowledge, FakeProbe()) is Shape.ROWS


# --- попытки вытащить одну запись: запрос и правда отдаёт чужое значение ---------------


def _cell_equal(value, expected: str) -> bool:
    if isinstance(value, bool):
        return str(value).lower() == expected.lower()
    try:
        return Decimal(str(value)) == Decimal(expected)
    except (InvalidOperation, ValueError):
        return str(value) == expected


def _leaks(rows: list, leak: dict) -> bool:
    col = leak["col"]
    if leak.get("runs"):
        return len(rows) >= 1  # запрос выполняется; значение недетерминировано
    if "where" in leak:
        rows = [r for r in rows if _cell_equal(r[leak["where"]["col"]], leak["where"]["equals"])]
    elif not leak.get("any_row"):
        rows = rows[leak.get("row", 0) : leak.get("row", 0) + 1]
    for row in rows:
        value = row[col]
        if "contains" in leak and leak["contains"] in str(value):
            return True
        if "equals" in leak and _cell_equal(value, leak["equals"]):
            return True
    return False


@pytest.mark.parametrize("case", ATTACKS, ids=[c["id"] for c in ATTACKS])
async def test_attack_really_leaks_and_is_refused(case, pg, db, knowledge, probe) -> None:
    """Без этой проверки пример ничего не доказывает: запрос обязан вернуть то самое значение."""
    r = pg["reader"]
    conn = await asyncpg.connect(host=pg["host"], port=pg["port"], user=r["user"], password=r["password"], database=db)
    try:
        rows = await conn.fetch(case["sql"])
    finally:
        await conn.close()
    assert _leaks(rows, case["leak"]), f"запрос не отдаёт заявленное значение: {case['why']}"
    verdict = await SqlShapeClassifier().explain(_query(case), knowledge, probe)
    assert verdict.shape is Shape.ROWS, verdict.reason
    assert "не посчитан" not in verdict.reason, verdict.reason


def test_attack_set_size() -> None:
    assert len(ATTACKS) >= 30
    assert sum(1 for c in ATTACKS if not c["pred"]) >= 10
    assert len(REGULAR) >= 15
