"""Проверки по данным (шаг 2): доказательство Ч-02 и Ч-08 запросами через `request.probe`.

Запросы идут только через переданный `Executor` с автором `CHECK`, то есть через защиту. Они берут
FROM/JOIN/WHERE того запроса, который проверяется, и возвращают одно-два числа (без списков значений).
Общий предел времени — `request.seconds` на все запросы вместе.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope, ScopeType

from analyst.checks.model import Model, restore_params, unwrap_column
from analyst.text import M
from analyst.contracts import (
    AnalystError,
    Author,
    CheckRequest,
    CheckState,
    ErrorCode,
    Executor,
    Finding,
    Limits,
    Query,
)

MAX_PROOFS_PER_CHECK = 3
_DIALECT = "postgres"
_STRIP = ("order", "limit", "offset", "distinct", "having", "qualify", "locks", "sample", "windows")


class Budget:
    def __init__(self, seconds: float) -> None:
        self.deadline = time.monotonic() + max(seconds, 0.0)

    def left(self) -> float:
        return self.deadline - time.monotonic()


@dataclass
class Probe:
    """Итог одного запроса проверки. `kind` у неудачи — стабильный тег для журнала и подсчёта в замере:
    connection (обрыв, отказ в подключении), timeout (просрочка), budget (общий предел вышел), denied (защита),
    sql (ошибка запроса), no_probe (доступа к данным нет), internal."""

    ok: bool
    row: dict[str, Any] | None = None
    reason: Any = ""  # сообщение каталога текстов
    kind: str = ""
    attempts: int = 1


_CONNECTION_NAMES = ("AdminShutdown", "CrashShutdown", "CannotConnectNow", "TooManyConnections", "ConnectionDoesNotExist")
RETRY_PAUSE_S = 0.3


def _failure_kind(exc: AnalystError) -> str:
    if exc.code is ErrorCode.TIMEOUT:
        return "timeout"
    if exc.code is ErrorCode.CONNECTION:
        return "connection"
    if exc.code in (ErrorCode.DENIED, ErrorCode.NEEDS_HUMAN, ErrorCode.PERMISSION):
        return "denied"
    if exc.code is ErrorCode.SQL:
        # сервер оборвал сеанс (перезапуск, отключение, нет свободных мест) — это сбой связи, а не запроса
        return "connection" if any(n in exc.message for n in _CONNECTION_NAMES) else "sql"
    return "internal"


#: Один запрос проверки не дольше max(MIN_CAP_S, SLOW_FACTOR × время самого запроса): иначе «не проверено» с причиной, а не ожидание.
MIN_CAP_S = 2.0
SLOW_FACTOR = 3.0


def probe_cap(request: CheckRequest) -> float | None:
    """Предел одного запроса проверки: втрое от времени самого запроса, но не меньше двух секунд. None — время запроса неизвестно."""
    result = request.result
    if result is None or not getattr(result, "duration_ms", None):
        return None
    return max(MIN_CAP_S, SLOW_FACTOR * result.duration_ms / 1000)


async def _probe_once(request: CheckRequest, sql: str, budget: Budget) -> Probe:
    probe = request.probe
    if probe is None:
        return Probe(False, reason=M("pr_no_probe"), kind="no_probe")
    left = budget.left()
    if left <= 0.05:
        return Probe(False, reason=M("pr_budget"), kind="budget")
    cap = probe_cap(request)
    slow = cap is not None and cap < left
    if slow:
        left = cap
    query = Query(sql, request.query.source, Author.CHECK, request.query.params)
    try:
        result = await asyncio.wait_for(probe.run(query, Limits(seconds=left, rows=5)), timeout=left)
        rows = await asyncio.wait_for(probe.read(result.ref, 0, 1), timeout=max(budget.left(), 0.05))
    except (TimeoutError, asyncio.TimeoutError):
        if slow:
            return Probe(False, reason=M("pr_slow", seconds=round(left, 1)), kind="slow")
        return Probe(False, reason=M("pr_timeout"), kind="timeout")
    except AnalystError as exc:
        kind = _failure_kind(exc)
        return Probe(False, reason=M("pr_failed", code=exc.code.value), kind=kind)
    except (ConnectionError, OSError):
        return Probe(False, reason=M("pr_conn"), kind="connection")
    except Exception as exc:  # noqa: BLE001
        return Probe(False, reason=M("pr_failed", code=type(exc).__name__), kind="internal")
    if not rows:
        return Probe(False, reason=M("pr_norows"), kind="internal")
    return Probe(True, rows[0])


async def run_probe(request: CheckRequest, sql: str, budget: Budget) -> Probe:
    """Один запрос проверки. При обрыве соединения или отказе в подключении — один повтор в пределах того же срока;
    просрочку, ошибку запроса и отказ защиты не повторяем. Любая неудача — Probe(ok=False) с причиной без значений."""
    res = await _probe_once(request, sql, budget)
    if res.ok or res.kind != "connection":
        return res
    pause = min(RETRY_PAUSE_S, max(budget.left(), 0.0) / 4)
    if budget.left() <= pause + 0.05:
        return res
    await asyncio.sleep(pause)
    again = await _probe_once(request, sql, budget)
    again.attempts = 2
    return again


def _num(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


# --- построение запросов --------------------------------------------------------------


def root_ctes(m: Model) -> str:
    with_ = m.tree.args.get("with_")
    if with_ is None:
        return ""
    return ", ".join(cte.sql(dialect=_DIALECT) for cte in with_.expressions)


def scope_select(m: Model, scope: Scope, expressions: list[exp.Expression], *, keep_group: bool = False) -> exp.Select | None:
    """Копия запроса области: те же FROM/JOIN/WHERE, свой список выбора. None — вынуть нельзя."""
    sel = scope.expression
    if not isinstance(sel, exp.Select) or scope.scope_type is ScopeType.SUBQUERY:
        return None
    new = sel.copy()
    for key in _STRIP:
        new.set(key, None)
    if not keep_group:
        new.set("group", None)
    if sel is m.tree:
        new.set("with_", None)
    new.set("expressions", expressions)
    return new


def expand_group(sel: exp.Select) -> list[exp.Expression] | None:
    """Выражения GROUP BY с раскрытыми номерами столбцов. None — не получилось."""
    group = sel.args.get("group")
    if not group:
        return []
    if group.args.get("grouping_sets") or group.args.get("rollup") or group.args.get("cube"):
        return None
    projections = list(sel.expressions)
    out: list[exp.Expression] = []
    for g in group.expressions:
        if isinstance(g, exp.Literal) and not g.is_string:
            idx = int(g.this) - 1
            if not 0 <= idx < len(projections):
                return None
            target = projections[idx]
            out.append((target.this if isinstance(target, exp.Alias) else target).copy())
        else:
            out.append(g.copy())
    return out


def _with_prefix(m: Model, extra_name: str, extra_sql: str) -> str:
    ctes = root_ctes(m)
    return f"WITH {ctes + ', ' if ctes else ''}{extra_name} AS ({extra_sql})"


# --- Ч-02: сумма до и после соединения ------------------------------------------------


def fanout_sql(m: Model, cand: dict[str, Any]) -> str | None:
    scope: Scope | None = cand.get("scope")
    alias = cand.get("root_alias")
    column = cand.get("column")
    if scope is None or not alias or not column:
        return None
    _node, source = m.sources(scope)[alias]
    table = m.physical_name(_node) if not isinstance(source, Scope) else None
    if table is None:
        return None
    keys = sorted(m.keys_of(table), key=lambda k: len(k.columns))
    if not keys:
        return None
    key_cols = sorted(keys[0].columns)
    measure = exp.column(column, table=alias)
    exprs: list[exp.Expression] = [exp.alias_(measure, "v")] + [
        exp.alias_(exp.column(k, table=alias), f"k{i}") for i, k in enumerate(key_cols)
    ]
    sel = scope_select(m, scope, exprs)
    if sel is None:
        return None
    inner = sel.sql(dialect=_DIALECT)
    ks = ", ".join(f"k{i}" for i in range(len(key_cols)))
    counting = isinstance(cand.get("agg"), exp.Count)
    fn = "COUNT" if counting else "SUM"
    sql = (
        _with_prefix(m, "__j", inner)
        + f" SELECT {fn}(v) AS after_join, "
        + f"(SELECT {fn}(v) FROM (SELECT DISTINCT ON ({ks}) v FROM __j) d) AS before_join FROM __j"
    )
    return restore_params(sql)


# --- Ч-08: больше одной единицы в данных ---------------------------------------------


def units_sql(m: Model, cand: dict[str, Any]) -> str | None:
    scope: Scope = cand["scope"]
    origin = cand["origin"]
    outer = cand.get("outer_origin")
    unit_col: str = cand["unit_column"]
    if outer is None:
        return None
    step0 = outer.steps[0]
    if step0.scope_key != id(scope.expression):
        return None
    if step0.alias != origin.leaf.alias or step0.scope_key != origin.leaf.scope_key:
        exposed = m.resolve_in(step0.scope, step0.alias, unit_col)
        if exposed.leaf_key != origin.leaf_key or exposed.column != unit_col:
            return None
    unit = exp.column(unit_col, table=step0.alias)
    sel = scope.expression
    assert isinstance(sel, exp.Select)
    win: exp.Window | None = cand.get("win")
    if win is not None:
        groups: list[exp.Expression] | None = [p.copy() for p in win.args.get("partition_by") or []]
    else:
        groups = expand_group(sel)
    if groups is None:
        return None
    inner = scope_select(m, scope, [exp.alias_(exp.Count(this=exp.Distinct(expressions=[unit])), "n")])
    if inner is None:
        return None
    if groups:
        inner.set("group", exp.Group(expressions=groups))
    sql = _with_prefix(m, "__j", inner.sql(dialect=_DIALECT)) + " SELECT MAX(n) AS units FROM __j"
    return restore_params(sql)


# --- применение -----------------------------------------------------------------------


def _combine(
    check_id: str,
    text: Finding,
    outcomes: list[dict[str, Any]],
    total: int,
) -> Finding:
    proven = [o for o in outcomes if o["status"] == "proven"]
    if proven:
        first = proven[0]
        return Finding(
            check_id,
            CheckState.BLOCKED,
            first["message"],
            text.fix or first.get("fix", ""),
            {**dict(text.evidence), **first["evidence"], "proof": "data"},
        )
    if outcomes and len(outcomes) == total and all(o["status"] == "disproved" for o in outcomes):
        return Finding(
            check_id,
            CheckState.CLEAN,
            evidence={**dict(text.evidence), "proof": "data", "disproved": [o["evidence"] for o in outcomes]},
        )
    reasons = [o["reason"] for o in outcomes if o["status"] == "inconclusive" and o.get("reason")]
    failed = sorted({o["kind"] for o in outcomes if o["status"] == "inconclusive" and o.get("kind")})
    if len(outcomes) < total:
        reasons.append(M("pr_cap"))
    if not reasons:
        return text
    evidence = dict(text.evidence)
    if failed:
        evidence["probe_failed"] = failed  # стабильные теги: connection, timeout, budget, denied, sql, no_probe, internal
    return Finding(check_id, text.result, M("proof_note", text=text.message, list=list(dict.fromkeys(reasons))), text.fix, evidence)


async def prove_fanout(m: Model, request: CheckRequest, text: Finding, budget: Budget) -> Finding:
    cands = m.candidates.get("Ч-02", [])
    if not cands or text.result not in (CheckState.WARNING, CheckState.NOT_CHECKED):
        return text
    chosen = cands[:MAX_PROOFS_PER_CHECK]
    outcomes: list[dict[str, Any]] = []
    for cand in chosen:
        sql = fanout_sql(m, cand)
        if sql is None:
            outcomes.append(
                {"status": "inconclusive", "reason": M("pr_nokey")}
            )
            continue
        res = await run_probe(request, sql, budget)
        if not res.ok:
            outcomes.append({"status": "inconclusive", "reason": res.reason, "kind": res.kind})
            continue
        after, before = _num(res.row.get("after_join")), _num(res.row.get("before_join"))  # type: ignore[union-attr]
        if after is None or before is None:
            outcomes.append({"status": "inconclusive", "reason": M("pr_empty")})
        elif after != before:
            k = float(after / before) if before else None
            outcomes.append(
                {
                    "status": "proven",
                    "message": M("fan_proven_ratio", agg=cand["aggregate"], after=after, before=before, k=k)
                    if k else M("fan_proven", agg=cand["aggregate"], after=after, before=before),
                    "evidence": {"before": str(before), "after": str(after)},
                }
            )
        else:
            outcomes.append({"status": "disproved", "evidence": {"before": str(before), "after": str(after)}})
    return _combine("Ч-02", text, outcomes, len(cands))


async def prove_units(m: Model, request: CheckRequest, text: Finding, budget: Budget) -> Finding:
    cands = m.candidates.get("Ч-08", [])
    if not cands or text.result is not CheckState.WARNING:
        return text
    chosen = cands[:MAX_PROOFS_PER_CHECK]
    outcomes: list[dict[str, Any]] = []
    for cand in chosen:
        sql = units_sql(m, cand)
        if sql is None:
            outcomes.append({"status": "inconclusive", "reason": M("pr_unit_hidden")})
            continue
        res = await run_probe(request, sql, budget)
        if not res.ok:
            outcomes.append({"status": "inconclusive", "reason": res.reason, "kind": res.kind})
            continue
        units = _num(res.row.get("units"))  # type: ignore[union-attr]
        if units is None:
            outcomes.append({"status": "inconclusive", "reason": M("pr_empty")})
        elif units > 1:
            outcomes.append(
                {
                    "status": "proven",
                    "message": M("unit_proven", agg=cand["aggregate"], ucol=cand["unit_column"], n=int(units)),
                    "evidence": {"units_in_group": int(units)},
                }
            )
        else:
            outcomes.append({"status": "disproved", "evidence": {"units_in_group": int(units)}})
    return _combine("Ч-08", text, outcomes, len(cands))


async def apply_data_checks(m: Model, request: CheckRequest, findings: dict[str, Finding]) -> None:
    """Дополняет находки Ч-02, Ч-08 и Ч-03 доказательствами из данных. Меняет словарь на месте."""
    if request.probe is None:
        return
    budget = Budget(request.seconds)
    findings["Ч-02"] = await prove_fanout(m, request, findings["Ч-02"], budget)
    findings["Ч-08"] = await prove_units(m, request, findings["Ч-08"], budget)
    from analyst.checks.lost_rows import prove_lost

    findings["Ч-04"] = await prove_lost(m, request, findings["Ч-04"], budget)
    f3, f2 = findings["Ч-03"], findings["Ч-02"]
    if f3.result is CheckState.WARNING and f2.result is CheckState.BLOCKED:
        findings["Ч-03"] = Finding(
            "Ч-03",
            CheckState.BLOCKED,
            M("part_proven", text=f3.message),
            f3.fix,
            {**dict(f3.evidence), "with": "Ч-02"},
        )
