"""Сбой запроса проверки: три вида (обрыв соединения, просрочка, отказ в подключении) различимы, повтор только
для связи, итог при неудаче прежний — «строки» или «не проверено», но не «итоги» и не «чисто»."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from decimal import Decimal

import asyncpg
import pytest

from analyst.agent.policy import SendPolicy
from analyst.agent.runtime import ToolRuntime
from analyst.checks import SqlChecker, SqlPassportBuilder, SqlShapeClassifier
from analyst.checks.data_checks import Budget, run_probe
from analyst.checks.evaluate import CaseKnowledge, make_result
from analyst.contracts import (
    AnalystError,
    Author,
    CheckRequest,
    CheckState,
    ErrorCode,
    Limits,
    Query,
    SendLevel,
    Shape,
    ToolCall,
)
from analyst.guard import SqlGuard
from analyst.sources import PostgresConfig, PostgresExecutor

from .conftest import FACTS, TABLES

pytestmark = pytest.mark.anyio

SHAPE_SQL = "SELECT dept, SUM(salary) FROM staff WHERE dept IN ('A', 'B', 'C') GROUP BY dept"
FAN_SQL = "SELECT SUM(o.amount) FROM orders o JOIN items i ON i.po_id = o.po_id"


def Q(sql: str) -> Query:
    return Query(sql, "warehouse", Author.AGENT)


class ScriptedProbe:
    """Проба с записанными исходами: исключение — сбой, None — настоящий ответ от `inner`."""

    def __init__(self, inner, outcomes: list[Exception | None]) -> None:
        self.inner, self.outcomes, self.calls = inner, list(outcomes), 0

    async def run(self, query: Query, limits: Limits):
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        return await self.inner.run(query, limits)

    async def read(self, ref: str, offset: int = 0, limit: int = 50):
        return await self.inner.read(ref, offset, limit)


def connection_lost() -> AnalystError:
    return AnalystError(ErrorCode.CONNECTION, "Соединение с базой оборвалось.", retryable=True)


def timeout() -> AnalystError:
    return AnalystError(ErrorCode.TIMEOUT, "Запрос не уложился", retryable=True)


def sql_error() -> AnalystError:
    return AnalystError(ErrorCode.SQL, "Ошибка SQL (UndefinedColumnError): …")


def denied() -> AnalystError:
    return AnalystError(ErrorCode.DENIED, "нельзя")


# --- повтор -------------------------------------------------------------------------


async def probe_once(probe, sql: str = "SELECT 1 AS g") -> object:
    request = CheckRequest(Q(sql), None, probe=probe)  # type: ignore[arg-type]
    return await run_probe(request, sql, Budget(5.0))


async def test_connection_loss_is_retried_once_and_recovers(probe) -> None:
    flaky = ScriptedProbe(probe, [connection_lost()])
    res = await probe_once(flaky)
    assert res.ok and res.attempts == 2 and flaky.calls == 2


async def test_connection_loss_twice_fails_after_two_attempts(probe) -> None:
    flaky = ScriptedProbe(probe, [connection_lost(), connection_lost(), connection_lost()])
    res = await probe_once(flaky)
    assert not res.ok and res.kind == "connection" and res.attempts == 2 and flaky.calls == 2


@pytest.mark.parametrize(
    "failure,kind",
    [(timeout(), "timeout"), (sql_error(), "sql"), (denied(), "denied")],
)
async def test_other_failures_are_not_retried(probe, failure, kind) -> None:
    flaky = ScriptedProbe(probe, [failure])
    res = await probe_once(flaky)
    assert not res.ok and res.kind == kind and res.attempts == 1 and flaky.calls == 1


async def test_server_side_shutdown_counts_as_connection(probe) -> None:
    flaky = ScriptedProbe(probe, [AnalystError(ErrorCode.SQL, "Ошибка SQL (AdminShutdownError): …")])
    res = await probe_once(flaky)
    assert res.ok and res.attempts == 2  # повтор: это обрыв связи, а не ошибка запроса


async def test_retry_stays_inside_the_same_budget(probe) -> None:
    flaky = ScriptedProbe(probe, [connection_lost(), connection_lost()])
    started = time.monotonic()
    request = CheckRequest(Q("SELECT 1"), None, probe=flaky)  # type: ignore[arg-type]
    res = await run_probe(request, "SELECT 1 AS g", Budget(0.2))
    assert not res.ok and time.monotonic() - started < 1.0
    assert res.kind in ("connection", "budget")


# --- три вида сбоя на настоящем сервере ------------------------------------------------


async def test_real_connection_drop_is_seen_as_connection_and_recovered(pg, db, probe) -> None:
    """Сеанс проверки убит на сервере посреди запроса: тег connection, повтор отрабатывает."""

    class KillFirst:
        def __init__(self) -> None:
            self.calls = 0

        async def run(self, query: Query, limits: Limits):
            self.calls += 1
            if self.calls > 1:
                return await probe.run(query, limits)

            async def killer() -> None:
                await asyncio.sleep(0.8)
                c = await asyncpg.connect(
                    host=pg["host"], port=pg["port"], user=pg["admin"]["user"],
                    password=pg["admin"]["password"], database="postgres",
                )
                await c.fetch(
                    "select pg_terminate_backend(pid) from pg_stat_activity "
                    "where datname = $1 and query like '%generate_series%' and pid <> pg_backend_pid()", db,
                )
                await c.close()

            task = asyncio.create_task(killer())
            try:
                heavy = Query("SELECT count(*) FROM generate_series(1, 400000000)", query.source, Author.CHECK)
                return await probe.run(heavy, limits)
            finally:
                await task

        async def read(self, ref: str, offset: int = 0, limit: int = 50):
            return await probe.read(ref, offset, limit)

    flaky = KillFirst()
    res = await probe_once(flaky)
    assert res.ok and res.attempts == 2 and flaky.calls == 2


async def test_real_timeout_is_seen_as_timeout_and_not_retried(db, probe) -> None:
    spy = ScriptedProbe(probe, [])
    request = CheckRequest(Q("x"), None, probe=spy)  # type: ignore[arg-type]
    res = await run_probe(request, "SELECT count(*) AS g FROM generate_series(1, 400000000)", Budget(1.0))
    assert not res.ok and res.kind in ("timeout", "budget") and res.attempts == 1 and spy.calls == 1


async def test_real_connection_refused_is_seen_as_connection(pg, db, tmp_path) -> None:
    r = pg["reader"]
    cfg = PostgresConfig(host=pg["host"], port=1, database=db, user=r["user"], password=r["password"],
                         ssl="disable", connect_timeout=1.0)
    dead = PostgresExecutor(cfg, "warehouse", tmp_path / "r", SqlGuard())
    spy = ScriptedProbe(dead, [])
    request = CheckRequest(Q("x"), None, probe=spy)  # type: ignore[arg-type]
    res = await run_probe(request, "SELECT 1 AS g", Budget(10.0))
    assert not res.ok and res.kind == "connection" and res.attempts == 2 and spy.calls == 2


# --- что видят классификатор, проверки и журнал ---------------------------------------


@pytest.mark.parametrize(
    "failure,kind",
    [(timeout(), "timeout"), (connection_lost(), "connection"), (sql_error(), "sql"), (denied(), "denied")],
)
async def test_shape_distinguishes_check_failure_from_size(knowledge, probe, failure, kind) -> None:
    failing = ScriptedProbe(probe, [failure] * 3)
    verdict = await SqlShapeClassifier().explain(Q(SHAPE_SQL), knowledge, failing)
    assert verdict.shape is Shape.ROWS and verdict.kind == "check" and verdict.fail == kind
    assert verdict.reason.startswith(f"[check/{kind}]")


async def test_size_failure_has_its_own_tag(knowledge, probe) -> None:
    verdict = await SqlShapeClassifier().explain(Q("SELECT SUM(salary) FROM staff WHERE id = 7"), knowledge, probe)
    assert verdict.shape is Shape.ROWS and verdict.kind == "size" and verdict.reason.startswith("[size]")
    ok = await SqlShapeClassifier().explain(Q(SHAPE_SQL), knowledge, probe)
    assert ok.shape is Shape.AGGREGATE and ok.kind == "ok"
    failed = await SqlShapeClassifier().explain(Q(SHAPE_SQL), knowledge, ScriptedProbe(probe, [timeout()]))
    assert failed.model_reason != verdict.model_reason  # модель тоже различает «не доказано» и «не удалось проверить»
    assert "staff" not in failed.model_reason and "salary" not in failed.model_reason


async def test_shape_recovers_after_one_connection_loss(knowledge, probe) -> None:
    flaky = ScriptedProbe(probe, [connection_lost()])
    assert await SqlShapeClassifier().classify(Q(SHAPE_SQL), knowledge, flaky) is Shape.AGGREGATE


@pytest.mark.parametrize("failure,kind", [(timeout(), "timeout"), (connection_lost(), "connection"), (denied(), "denied")])
async def test_failed_fanout_proof_is_never_clean(knowledge, probe, failure, kind) -> None:
    failing = ScriptedProbe(probe, [failure] * 3)
    query = Q(FAN_SQL)
    request = CheckRequest(query, knowledge, result=make_result(query), probe=failing)
    found = {f.id: f for f in await SqlChecker(SqlGuard()).check(request)}
    f2 = found["Ч-02"]
    assert f2.result is CheckState.WARNING  # текст нашёл подозрение, данные его не опровергли и не доказали
    assert f2.evidence["probe_failed"] == [kind]
    assert f2.message.key == "proof_note"


async def test_failed_proof_without_text_finding_stays_not_checked(probe) -> None:
    # ключ есть только у orders: размножение по тексту не решается (NOT_CHECKED), а доказать запросом можно
    only_orders = CaseKnowledge(TABLES, tuple(f for f in FACTS if f.id == "k-1"))
    failing = ScriptedProbe(probe, [timeout()] * 3)
    query = Q(FAN_SQL)
    request = CheckRequest(query, only_orders, result=make_result(query), probe=failing)
    f2 = {f.id: f for f in await SqlChecker(SqlGuard()).check(request)}["Ч-02"]
    assert f2.result is CheckState.NOT_CHECKED and f2.evidence["probe_failed"] == ["timeout"]


async def test_failed_units_proof_is_not_clean(knowledge, probe) -> None:
    failing = ScriptedProbe(probe, [connection_lost()] * 3)
    query = Q("SELECT SUM(amount) FROM orders")
    request = CheckRequest(query, knowledge, result=make_result(query), probe=failing)
    f8 = {f.id: f for f in await SqlChecker(SqlGuard()).check(request)}["Ч-08"]
    assert f8.result is CheckState.WARNING and f8.evidence["probe_failed"] == ["connection"]


async def test_journal_event_carries_the_tag_and_the_probe_failure(knowledge, probe) -> None:
    """Через настоящий `ToolRuntime`: событие `check` пишется в журнал с `shape_reason` и находками с `evidence`."""
    class Silent:
        async def answer(self, question):  # pragma: no cover - вопросов нет
            raise AssertionError

    class FailChecks:
        """Запросы агента идут как есть, запросы проверок падают обрывом связи."""

        async def run(self, query: Query, limits: Limits):
            if query.author is Author.CHECK:
                raise connection_lost()
            return await probe.run(query, limits)

        async def read(self, ref: str, offset: int = 0, limit: int = 50):
            return await probe.read(ref, offset, limit)

    executor = FailChecks()
    runtime = ToolRuntime(
        task="Тест", source="warehouse", executor=executor, knowledge=knowledge,  # type: ignore[arg-type]
        checker=SqlChecker(SqlGuard()), classifier=SqlShapeClassifier(), passports=SqlPassportBuilder(),
        human=Silent(), policy=SendPolicy(SendLevel.AGGREGATES),  # type: ignore[arg-type]
    )
    outcome = await runtime.call_tool(ToolCall("t1", "query_run", {"sql": FAN_SQL}))
    (name, event), = outcome.events
    assert name == "check" and event["shape"] == "rows"
    assert event["shape_reason"].startswith("[check/connection]")
    by_id = {f["id"]: f for f in event["findings"]}
    assert by_id["Ч-02"]["result"] == "warning" and by_id["Ч-02"]["evidence"]["probe_failed"] == ["connection"]
    assert "staff" not in outcome.content and "[check/" not in outcome.content  # модель получает общий текст
