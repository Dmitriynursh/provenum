"""Предел одного запроса проверки: втрое от времени самого запроса (не меньше двух секунд); дольше — «не проверено» с причиной."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest

from analyst.checks import SqlChecker, data_checks
from analyst.checks.evaluate import CaseKnowledge
from analyst.contracts import Author, CheckRequest, CheckState, Column, Fact, FactKind, FactStatus, Query, Result, Table

pytestmark = pytest.mark.anyio

TABLES = (
    Table("orders", (Column("order_id", "bigint", nullable=False), Column("amount", "numeric(10,2)"), Column("currency", "text"))),
)
FACTS = (
    Fact("k1", "orders", FactKind.KEY, "ключ", {"columns": ["order_id"], "unique": True}, FactStatus.VERIFIED),
    Fact("u1", "orders", FactKind.UNIT, "валюта", {"column": "amount", "unit_column": "currency"}, FactStatus.CONFIRMED),
)


class SlowProbe:
    def __init__(self, delay: float) -> None:
        self.delay, self.calls = delay, 0

    async def run(self, query, limits):
        self.calls += 1
        await asyncio.sleep(self.delay)
        return Result("r", query, (Column("units", "int"),), 1, False, datetime.now(UTC), 1, "f", Path("x"))

    async def read(self, ref, offset, n):
        return [{"units": 3}]


def request(probe, duration_ms: int) -> CheckRequest:
    query = Query("SELECT SUM(amount) FROM orders", "d", Author.AGENT)
    result = Result("r0", query, (Column("s", "numeric"),), 1, False, datetime.now(UTC), duration_ms, "f", Path("x"))
    return CheckRequest(query, CaseKnowledge(TABLES, FACTS), result=result, probe=probe, seconds=30)


def test_cap_is_three_times_the_query_but_not_below_the_floor() -> None:
    assert data_checks.probe_cap(request(None, 100)) == data_checks.MIN_CAP_S
    assert data_checks.probe_cap(request(None, 5000)) == 15.0


async def test_slow_probe_is_stopped_and_the_check_says_why(monkeypatch) -> None:
    monkeypatch.setattr(data_checks, "MIN_CAP_S", 0.05)
    slow = SlowProbe(0.5)
    findings = {f.id: f for f in await SqlChecker(None).check(request(slow, 1))}
    f = findings["Ч-08"]
    assert f.result is CheckState.WARNING and f.evidence["probe_failed"] == ["slow"]  # текст нашёл подозрение, данные за срок не ответили
    assert "дольше" in str(f.message)


async def test_fast_probe_proves_as_before(monkeypatch) -> None:
    monkeypatch.setattr(data_checks, "MIN_CAP_S", 0.5)
    f = {x.id: x for x in await SqlChecker(None).check(request(SlowProbe(0.0), 1))}["Ч-08"]
    assert f.result is CheckState.BLOCKED
