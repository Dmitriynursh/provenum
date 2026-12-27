"""Шаг 2: доказательство Ч-02 и Ч-08 запросами к учебной базе, Ч-03 вместе с Ч-02, предел времени."""

from __future__ import annotations

from analyst.contracts import STAGE0_CHECKS

import asyncio
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from analyst.checks import SqlChecker
from analyst.checks.evaluate import make_result
from analyst.contracts import (
    AnalystError,
    Author,
    CheckRequest,
    CheckState,
    ErrorCode,
    Limits,
    Query,
    Result,
)
from analyst.guard import SqlGuard

pytestmark = pytest.mark.anyio


def Q(sql: str, **params) -> Query:
    return Query(sql, "warehouse", Author.AGENT, params)


async def run(sql, knowledge, probe, seconds=30.0, guard=None):
    query = Q(sql)
    request = CheckRequest(query, knowledge, result=make_result(query), probe=probe, seconds=seconds)
    findings = await SqlChecker(guard or SqlGuard()).check(request)
    assert len(findings) == len(STAGE0_CHECKS)
    return {f.id: f for f in findings}


async def test_fanout_proven_blocks(knowledge, probe) -> None:
    f = await run("SELECT SUM(o.amount) FROM orders o JOIN items i ON i.po_id = o.po_id WHERE o.currency = 'KZT'", knowledge, probe)
    f2 = f["Ч-02"]
    assert f2.result is CheckState.BLOCKED
    # заказы 1..10 в тенге: сумма 100+…+1000 = 5500; строк у заказов 1..6 по 3, у 7..10 по 1
    assert Decimal(f2.evidence["before"]) == Decimal("5500.00")
    assert Decimal(f2.evidence["after"]) == Decimal(100 * 3 + 200 * 3 + 300 * 3 + 400 * 3 + 500 * 3 + 600 * 3 + 700 + 800 + 900 + 1000)
    assert f2.evidence["proof"] == "data"
    assert "Доказано" in f2.message and f2.fix


async def test_fanout_not_proven_in_data_is_clean(knowledge, probe) -> None:
    # текст: items не уникальна по po_id; но у заказа 9 одна строка — размножения в этих данных нет
    f = await run("SELECT SUM(o.amount) FROM orders o JOIN items i ON i.po_id = o.po_id WHERE o.po_id = 9 AND o.currency = 'KZT'", knowledge, probe)
    assert f["Ч-02"].result is CheckState.CLEAN
    assert f["Ч-02"].evidence["proof"] == "data"


async def test_fanout_without_probe_is_warning_only(knowledge) -> None:
    query = Q("SELECT SUM(o.amount) FROM orders o JOIN items i ON i.po_id = o.po_id")
    f = await SqlChecker(None).check(CheckRequest(query, knowledge, result=make_result(query)))
    assert {x.id: x for x in f}["Ч-02"].result is CheckState.WARNING


async def test_fanout_count_proven(knowledge, probe) -> None:
    f = await run("SELECT COUNT(o.amount) FROM orders o JOIN items i ON i.po_id = o.po_id", knowledge, probe)
    assert f["Ч-02"].result is CheckState.BLOCKED


async def test_fanout_inside_cte_proven(knowledge, probe) -> None:
    sql = ("WITH x AS (SELECT o.po_id, o.amount FROM orders o JOIN payments p ON p.po_id = o.po_id) "
           "SELECT SUM(amount) FROM x")
    f = await run(sql, knowledge, probe)
    assert f["Ч-02"].result is CheckState.BLOCKED


async def test_unknown_keys_cannot_be_proven(knowledge_no_facts, probe) -> None:
    f = await run("SELECT SUM(o.amount) FROM orders o JOIN items i ON i.po_id = o.po_id", knowledge_no_facts, probe)
    assert f["Ч-02"].result is CheckState.NOT_CHECKED
    assert f["Ч-02"].message.key == "proof_note"  # «по данным доказать не удалось»


async def test_partial_key_with_proven_fanout_blocks(knowledge, probe) -> None:
    f = await run("SELECT SUM(p.amount) FROM payments p JOIN items i ON i.po_id = p.po_id", knowledge, probe)
    assert f["Ч-02"].result is CheckState.BLOCKED
    assert f["Ч-03"].result is CheckState.BLOCKED


async def test_partial_key_without_proof_stays_warning(knowledge, probe) -> None:
    # у платежей заказа 12 нет, у строк — есть: платёж 9 в данных нет; фильтр оставляет пустое множество
    f = await run("SELECT SUM(p.amount) FROM payments p JOIN items i ON i.po_id = p.po_id WHERE p.po_id = 99", knowledge, probe)
    assert f["Ч-03"].result is CheckState.WARNING
    assert f["Ч-02"].result is CheckState.WARNING  # строк нет — сравнить нечего, не «чисто»


async def test_units_proven_blocks(knowledge, probe) -> None:
    f = await run("SELECT SUM(amount) FROM orders", knowledge, probe)
    assert f["Ч-08"].result is CheckState.BLOCKED
    assert f["Ч-08"].evidence["units_in_group"] == 2


async def test_units_single_in_data_is_clean(knowledge, probe) -> None:
    f = await run("SELECT SUM(amount) FROM orders WHERE po_id <= 10", knowledge, probe)
    assert f["Ч-08"].result is CheckState.CLEAN


async def test_units_per_group_is_what_counts(knowledge, probe) -> None:
    # supplier 1+g%4: заказы 11 и 12 (USD) у поставщиков 4 и 1; группа поставщика 1 = {4, 8, 12} — две валюты
    f = await run("SELECT supplier_id, SUM(amount) FROM orders GROUP BY supplier_id", knowledge, probe)
    assert f["Ч-08"].result is CheckState.BLOCKED
    f = await run("SELECT supplier_id, SUM(amount) FROM orders WHERE po_id <= 10 GROUP BY supplier_id", knowledge, probe)
    assert f["Ч-08"].result is CheckState.CLEAN


async def test_units_through_subquery(knowledge, probe) -> None:
    f = await run("SELECT SUM(x.net) FROM (SELECT amount * 0.9 AS net, currency FROM orders) x", knowledge, probe)
    assert f["Ч-08"].result is CheckState.BLOCKED


# --- заглушки: предел времени, сбои, автор CHECK ---------------------------------------


class FakeProbe:
    def __init__(self, behaviour: str = "ok", delay: float = 0.0) -> None:
        self.queries: list[Query] = []
        self.behaviour = behaviour
        self.delay = delay

    async def run(self, query: Query, limits: Limits) -> Result:
        self.queries.append(query)
        await asyncio.sleep(self.delay)
        if self.behaviour == "denied":
            raise AnalystError(ErrorCode.DENIED, "нельзя 'секретное значение'")
        if self.behaviour == "boom":
            raise RuntimeError("секрет")
        return make_result(query)

    async def read(self, ref, offset=0, limit=50):
        return [{"after_join": Decimal("300"), "before_join": Decimal("100"), "units": 2}]


FAN = "SELECT SUM(o.amount) FROM orders o JOIN items i ON i.po_id = o.po_id"


async def test_probe_queries_use_check_author_and_params(knowledge) -> None:
    fake = FakeProbe()
    query = Q(FAN + " WHERE o.ordered_at >= {{period.start}}")
    request = CheckRequest(query, knowledge, result=make_result(query), probe=fake)
    findings = {f.id: f for f in await SqlChecker(None).check(request)}
    assert fake.queries and all(q.author is Author.CHECK for q in fake.queries)
    assert all("{{period.start}}" in q.sql for q in fake.queries)
    assert findings["Ч-02"].result is CheckState.BLOCKED


async def test_budget_exhausted_keeps_text_state_with_reason(knowledge) -> None:
    fake = FakeProbe(delay=2.0)
    started = time.monotonic()
    f = await run(FAN, knowledge, fake, seconds=0.3)
    assert time.monotonic() - started < 1.5
    assert f["Ч-02"].result is CheckState.WARNING
    assert "предел" in f["Ч-02"].message


async def test_zero_budget(knowledge) -> None:
    f = await run(FAN, knowledge, FakeProbe(), seconds=0.0)
    assert f["Ч-02"].result is CheckState.WARNING and "общий предел" in f["Ч-02"].message


@pytest.mark.parametrize("behaviour", ["denied", "boom"])
async def test_probe_failure_is_not_clean_and_leaks_no_values(knowledge, behaviour) -> None:
    f = await run(FAN, knowledge, FakeProbe(behaviour))
    assert f["Ч-02"].result in (CheckState.WARNING, CheckState.NOT_CHECKED)
    assert "секрет" not in f["Ч-02"].message


async def test_failure_without_text_warning_is_not_checked(knowledge_no_facts) -> None:
    f = await run(FAN, knowledge_no_facts, FakeProbe("boom"))
    assert f["Ч-02"].result is CheckState.NOT_CHECKED


async def test_time_with_probes(knowledge, probe) -> None:
    """Время вызова `check` с запросами к данным на учебной базе (малой). Печатается с -s."""
    sqls = [
        "SELECT SUM(o.amount) FROM orders o JOIN items i ON i.po_id = o.po_id",
        "SELECT supplier_id, SUM(amount) FROM orders GROUP BY supplier_id",
        "SELECT SUM(p.amount) FROM payments p JOIN items i ON i.po_id = p.po_id",
        "SELECT SUM(salary) FROM staff",
    ]
    await run(sqls[3], knowledge, probe)  # прогрев соединения
    times = []
    for sql in sqls:
        started = time.perf_counter()
        await run(sql, knowledge, probe)
        times.append(time.perf_counter() - started)
    print("время check с запросами к данным, с:", [round(t, 3) for t in times])
    assert max(times) < 3.0
