"""Заглушки частей, которых ещё нет (Executor, Knowledge, Checker, ShapeClassifier, паспорт, человек)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from analyst.contracts import (
    STAGE0_CHECKS,
    AnalystError,
    Author,
    CheckRequest,
    CheckState,
    Column,
    ErrorCode,
    Fact,
    Finding,
    Limits,
    ModelReply,
    Passport,
    Query,
    Question,
    Result,
    Shape,
    Table,
    ToolCall,
    Usage,
)

NOW = datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc)


def table(name: str, cols: Sequence[tuple[str, str]], comment: str = "") -> Table:
    return Table(name, tuple(Column(n, t) for n, t in cols), comment=comment, rows_estimate=1000)


class StubKnowledge:
    def __init__(self, tables: Sequence[Table], facts: Sequence[Fact] = ()) -> None:
        self._tables = tuple(tables)
        self._facts = tuple(facts)

    def tables(self) -> tuple[Table, ...]:
        return self._tables

    def facts(self, table: str | None = None) -> tuple[Fact, ...]:
        return tuple(f for f in self._facts if table is None or f.table == table)

    def search(self, text: str, limit: int = 20) -> tuple[Fact | Table, ...]:
        needle = text.lower()
        out: list[Fact | Table] = [t for t in self._tables if needle in t.name.lower() or needle in t.comment.lower()]
        out += [f for f in self._facts if needle in f.text.lower()]
        return tuple(out[:limit])


class StubExecutor:
    """sql -> (имена колонок, строки). Ошибка: значение — AnalystError."""

    def __init__(self, scripts: Mapping[str, Any], *, truncated: set[str] | None = None) -> None:
        self.scripts = dict(scripts)
        self.truncated = truncated or set()
        self.stored: dict[str, list[dict[str, Any]]] = {}
        self.queries: list[Query] = []

    async def run(self, query: Query, limits: Limits) -> Result:
        assert query.author is Author.AGENT
        self.queries.append(query)
        script = self.scripts.get(query.sql)
        if script is None:
            # профиль колонки и прочие служебные запросы
            if query.sql.startswith("SELECT count(*)"):
                script = (["n", "non_null", "distinct_values"], [{"n": 10, "non_null": 9, "distinct_values": 3}])
            else:
                raise AnalystError(ErrorCode.SQL, f"нет сценария для {query.sql}")
        if isinstance(script, Exception):
            raise script
        names, rows = script
        ref = f"r-{len(self.stored) + 1:04d}"
        self.stored[ref] = [dict(r) for r in rows]
        return Result(
            ref=ref,
            query=query,
            columns=tuple(Column(n, "text") for n in names),
            rows=len(rows),
            truncated=query.sql in self.truncated,
            executed_at=NOW,
            duration_ms=5,
            fingerprint="fp",
            path=Path("x.parquet"),
        )

    async def read(self, ref: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        return self.stored[ref][offset : offset + limit]


class StubChecker:
    """states: sql -> {id: (состояние, текст)}; остальное CLEAN."""

    def __init__(self, states: Mapping[str, Mapping[str, tuple[CheckState, str]]] | None = None) -> None:
        self.states = dict(states or {})
        self.requests: list[CheckRequest] = []

    async def check(self, request: CheckRequest) -> tuple[Finding, ...]:
        self.requests.append(request)
        spec = self.states.get(request.query.sql, {})
        out = []
        for check_id in STAGE0_CHECKS:
            state, text = spec.get(check_id, (CheckState.CLEAN, ""))
            out.append(
                Finding(check_id, state, text, fix="Сделай одно действие." if text else "", evidence={"n": 3, "values": ["секрет-А", "секрет-Б"]} if text else {})
            )
        return tuple(out)


class StubClassifier:
    def __init__(self, aggregate_marker: str = "GROUP BY") -> None:
        self.marker = aggregate_marker

    async def classify(self, query: Query, knowledge: Any, probe: Any) -> Shape:
        return Shape.AGGREGATE if self.marker in query.sql else Shape.ROWS


class StubPassports:
    def build(self, result: Result, column: str, findings: tuple[Finding, ...], knowledge: Any = None) -> Passport:
        return Passport(
            result=result.ref,
            column=column,
            unit=None,
            source=result.query.source,
            executed_at=result.executed_at,
            period=None,
            period_column=None,
            filters=(),
            tables=(),
            knowledge=(),
            assumptions=(),
            checks=findings,
            truncated=result.truncated,
        )


class ScriptedHuman:
    def __init__(self, answers: Sequence[str] = ()) -> None:
        self.answers = list(answers)
        self.questions: list[Question] = []

    async def answer(self, question: Question) -> str:
        self.questions.append(question)
        if not self.answers:
            raise RuntimeError("ответов больше нет")
        return self.answers.pop(0)


def call(name: str, call_id: str | None = None, **args: Any) -> ToolCall:
    return ToolCall(call_id or f"c-{name}", name, args)


def reply(*calls: ToolCall, text: str = "", stop: str = "tool_use", tokens: int = 100) -> ModelReply:
    return ModelReply(text, tuple(calls), stop, Usage(input_tokens=tokens, output_tokens=10, money=Decimal("0.01")))


def final(text: str) -> ModelReply:
    return ModelReply(text, (), "end_turn", Usage(input_tokens=100, output_tokens=50, money=Decimal("0.01")))


PURCHASES = table(
    "dwh.purchases",
    [("supplier", "text"), ("amount", "numeric(18,2)"), ("ordered_at", "date")],
    "Закупки по поставщикам",
)
SUPPLIERS = table("dwh.suppliers", [("id", "int"), ("name", "text")])
GROUPED = "SELECT supplier, SUM(amount) AS total FROM dwh.purchases GROUP BY supplier"
PLAIN = "SELECT supplier, amount FROM dwh.purchases"
Rows = Callable[[], Any]


class RefGateway:
    """Записанные ответы, где номер результата заранее неизвестен: r-FIRST и r-LAST заменяются по тому, что уже вернул query_run."""

    def __new__(cls, script):
        from dataclasses import replace

        from analyst.models import RecordedGateway

        class _Gw(RecordedGateway):
            async def complete(self, system, messages, tools):
                import json

                refs = []
                for m in messages:
                    if m["role"] == "tool" and m["name"] == "query_run":
                        head = json.loads(str(m["content"]).split("\n", 1)[0])
                        if head.get("ok") and head.get("ref"):
                            refs.append(head["ref"])
                reply_ = await super().complete(system, messages, tools)
                if refs and ("r-FIRST" in reply_.text or "r-LAST" in reply_.text):
                    reply_ = replace(reply_, text=reply_.text.replace("r-FIRST", refs[0]).replace("r-LAST", refs[-1]))
                return reply_

        return _Gw(script)
