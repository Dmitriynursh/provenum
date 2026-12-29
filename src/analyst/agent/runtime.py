"""Живое выполнение инструментов и проверка окончательного ответа.

Это и есть место, где код агента говорит с `Executor`, `Knowledge`, `Checker`, `ShapeClassifier`.
Всё, что уходит модели, строится через `SendPolicy` и `tools.render`.
"""

from __future__ import annotations

from analyst.agent.words import W

import difflib
import json
import re
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Protocol

from analyst.agent import answer as ans
from analyst.agent.policy import SendPolicy
from analyst.agent.scope import TableScope
from analyst.agent.tools import dump, error_content, render
from analyst.contracts import (
    STAGE0_CHECKS,
    Answer,
    AnswerValue,
    AnalystError,
    Author,
    CheckRequest,
    Checker,
    CheckState,
    DateRange,
    Executor,
    Fact,
    Finding,
    Human,
    Knowledge,
    Limits,
    PassportBuilder,
    Query,
    Question,
    Result,
    SendLevel,
    Shape,
    ShapeClassifier,
    Table,
    ToolCall,
    ValueRef,
    worst_state,
)

MAX_SCAN_ROWS = 20_000
SCAN_PAGE = 500
MIN_PROFILE_ROWS = 5


@dataclass(frozen=True)
class ToolOutcome:
    content: str  # ровно то, что уйдёт модели
    record: Mapping[str, Any] = field(default_factory=dict)
    events: tuple[tuple[str, Mapping[str, Any]], ...] = ()  # question, answer, check


@dataclass(frozen=True)
class FinalOutcome:
    kind: Literal["accepted", "declined", "rejected"]
    remark: str = ""
    reason: str = ""
    answer: Answer | None = None
    malformed: bool = False
    record: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ResultRecord:
    result: Result
    findings: tuple[Finding, ...]
    shape: Shape
    hidden: frozenset[str] = frozenset()  # имена скрытых колонок результата: значения модели не уходят

    @property
    def state(self) -> CheckState:
        return worst_state([f.result for f in self.findings])


class ToolFailure(Exception):
    def __init__(self, code: str, message: str, fix: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code, self.message, self.fix, self.retryable = code, message, fix, retryable


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _is_date_type(sql_type: str) -> bool:
    t = sql_type.lower()
    return t.startswith("date") or t.startswith("timestamp")


def _eq(left: Any, right: Any) -> bool:
    return left == right or str(left) == str(right)


class ToolRuntime:
    def __init__(
        self,
        *,
        task: str,
        source: str,
        executor: Executor,
        knowledge: Knowledge,
        checker: Checker,
        classifier: ShapeClassifier | None,
        passports: PassportBuilder,
        human: Human,
        policy: SendPolicy,
        run_limits: Limits | None = None,
        hidden_for: Callable[[Query, Result], set[int]] | None = None,
        before_query: Callable[[Query], str | None] | None = None,
        hidden_columns: Collection[str] = (),
        on_result: Callable[[ResultRecord], None] | None = None,
        extra_tools: Mapping[str, Callable[[ToolRuntime, dict[str, Any]], Awaitable[ToolOutcome]]] | None = None,
        default_params: Callable[[str], dict[str, Any]] | None = None,
        prepare: Callable[..., Awaitable[Sequence[Finding]]] | None = None,
        scope: TableScope | None = None,
        sql_tables: Callable[[str], Collection[str] | None] | None = None,
        uncited_ok: bool = False,
    ) -> None:
        self.uncited_ok = uncited_ok  # разговор на дашборде: слова «добавил, перенёс» ссылок не требуют; числа вне ссылок запрещены и здесь
        self.scope = scope  # выбранные человеком таблицы: граница хода; None — весь источник
        self.sql_tables = sql_tables  # какие таблицы источника читает запрос (полные имена из каталога); None — запрос не разобран
        self.prepare = prepare  # изучение таблиц, которых ещё не касались: prepare(table=…) или prepare(sql=…), ответ — чего не хватило
        self.default_params = default_params
        self.hidden_for = hidden_for
        self.before_query = before_query
        self.hidden_columns = {h.lower() for h in hidden_columns}
        self.on_result = on_result
        self.extra_tools = dict(extra_tools or {})
        self.task = task
        self.source = source
        self.executor = executor
        self.knowledge = knowledge
        self.checker = checker
        self.classifier = classifier
        self.passports = passports
        self.human = human
        self.policy = policy
        self.run_limits = run_limits or Limits()
        self.results: dict[str, ResultRecord] = {}
        self.searched = False
        self._warning_returned = False
        self._full_warning: dict[str, str] = {}
        self._allowed = ans.AllowedNumbers.from_question(task)

    # --- общий разбор ------------------------------------------------------------------------

    async def call_tool(self, call: ToolCall) -> ToolOutcome:
        outcome = await self._call_tool(call)
        asked = self.scope.drain_events() if self.scope is not None else ()  # вопросы человека о границе попадают в журнал хода
        if not asked:
            return outcome
        return ToolOutcome(outcome.content, outcome.record, (*asked, *outcome.events))

    async def _call_tool(self, call: ToolCall) -> ToolOutcome:
        handler = getattr(self, f"_tool_{call.name}", None)
        if handler is None and call.name in self.extra_tools:
            extra = self.extra_tools[call.name]

            async def handler(args: dict[str, Any]) -> ToolOutcome:  # type: ignore[misc]
                return await extra(self, args)

        if handler is None:
            return ToolOutcome(error_content("unknown_tool", W("run_27", e0=call.name), W("run_28")))
        try:
            outcome = await handler(dict(call.arguments))
        except ToolFailure as failure:
            return ToolOutcome(
                error_content(failure.code, failure.message, failure.fix, failure.retryable),
                {"failed": failure.code},
            )
        except AnalystError as err:
            view = self.policy.error_view(err, str(call.arguments.get("sql") or ""))
            return ToolOutcome(
                dump({"ok": False, "error": view}),
                {"failed": err.code.value},
                (("error", {"where": "tool", "tool": call.name, "code": err.code.value}),),
            )
        except Exception as exc:  # noqa: BLE001 - подробности (возможно, значения) модели не уходят
            return ToolOutcome(
                error_content("internal", W("run_39"), W("run_40")),
                {"failed": "internal"},
                (("error", {"where": "tool", "tool": call.name, "type": type(exc).__name__}),),
            )
        return outcome

    def _tables(self) -> tuple[Table, ...]:
        return tuple(self.knowledge.tables())

    def _find_table(self, name: str) -> Table:
        tables = self._tables()
        for table in tables:
            if table.name == name:
                return table
        near = difflib.get_close_matches(name, [t.name for t in tables], n=3, cutoff=0.5)
        hint = W("run_0", e0=', '.join(near)) if near else ""
        raise ToolFailure(
            "not_found",
            W("run_1", e0=name, e1=hint),
            W("run_2"),
        )

    # --- границы: права и выбранные таблицы ----------------------------------------------------

    def _flags(self, table: Table) -> dict[str, Any]:
        """Пометки таблицы для модели: access false — читать нельзя; selected — выбрана ли человеком (только если выбор есть)."""
        flags: dict[str, Any] = {}
        if not table.readable:
            flags["access"] = False
        if self.scope is not None:
            flags["selected"] = self.scope.is_selected(table.name)
        return flags

    async def guard_tables(self, names: Collection[str], *, data: bool) -> None:
        """Обращение к таблицам. data — читаются данные: без права отказ сразу, до базы. Невыбранные: вопрос человеку, отказ — out_of_scope."""
        by_name = {t.name: t for t in self._tables()}
        if data:
            bad = sorted(n for n in names if (t := by_name.get(n)) is not None and not t.readable)
            if bad:
                raise ToolFailure("no_access", W("acc_1", e0=", ".join(bad)), W("acc_2"))
        if self.scope is not None:
            denied = await self.scope.gate(names)
            if denied:
                raise ToolFailure("out_of_scope", W("sco_1", e0=", ".join(denied)), W("sco_2", e0=", ".join(self.scope.names)))

    async def guard_sql(self, sql: str) -> None:
        """Таблицы запроса идут через те же границы. Выбор человека есть, а запрос не разобрать — отказ, не пропуск."""
        names = self.sql_tables(sql) if self.sql_tables is not None else None
        if names is None:
            if self.scope is not None:
                raise ToolFailure("out_of_scope", W("sco_3"), W("sco_4"))
            return
        await self.guard_tables(sorted(names), data=True)

    async def describe_selected(self, names: Sequence[str], limit: int = 12) -> str:
        """Описание выбранных таблиц для задания: тот же код, что у table_describe (уровень отправки, скрытые колонки, изучение)."""
        parts: list[str] = []
        for name in names[:limit]:
            try:
                parts.append((await self._tool_table_describe({"table": name})).content)
            except ToolFailure as failure:
                parts.append(W("sco_7", e0=name, e1=failure.message))
        if len(names) > limit:
            parts.append(W("sco_6", e0=len(names) - limit))
        return "\n".join(parts)

    # --- инструменты -------------------------------------------------------------------------

    async def _tool_project_search(self, args: dict[str, Any]) -> ToolOutcome:
        found = tuple(self.knowledge.search(args["query"], 20))
        items: list[dict[str, Any]] = []
        strict = self.policy.level is SendLevel.SCHEMA  # уровень 1: знания и комментарии содержат значения, остаются имена
        for item in found:
            if strict:
                if not isinstance(item, Fact):
                    items.append({"table": item.name, "columns": len(item.columns), **self._flags(item)})
            elif isinstance(item, Fact):
                items.append(
                    {"id": item.id, "table": item.table, "kind": item.kind.value, "status": item.status.value, "text": item.text}
                )
            else:
                items.append({"table": item.name, "columns": len(item.columns), "comment": item.comment, **self._flags(item)})
        return ToolOutcome(render({"ok": True}, {"items": items}, ("items",)))

    async def _tool_source_search(self, args: dict[str, Any]) -> ToolOutcome:
        self.searched = True
        needle = args["query"].strip().lower()
        tables = self._tables()
        matches: list[dict[str, Any]] = []
        for table in tables:
            cols = [c.name for c in table.columns if needle in c.name.lower()]
            strict = self.policy.level is SendLevel.SCHEMA
            if needle in table.name.lower() or (not strict and needle in table.comment.lower()) or cols:
                matches.append({"table": table.name, "comment": "" if strict else table.comment, "columns": cols, **self._flags(table)})
        trusted: dict[str, Any] = {"ok": True, "tables_in_source": len(tables)}
        if any(m.get("access") is False for m in matches):  # сколько из найденных можно читать: 0 — отвечать сразу по описаниям
            trusted["readable_matches"] = sum(1 for m in matches if m.get("access") is not False)
        return ToolOutcome(render(trusted, {"matches": matches}, ("matches",)))

    async def _tool_table_describe(self, args: dict[str, Any]) -> ToolOutcome:
        table = self._find_table(args["table"])
        await self.guard_tables([table.name], data=False)  # описание данных не читает: права не нужны, выбор нужен
        detail = args.get("detail", "short")
        strict = self.policy.level is SendLevel.SCHEMA
        if self.prepare is not None and not strict and table.readable:  # без права таблицу не изучаем
            await self.prepare(table=table.name)
            table = self._find_table(table.name)
        facts = () if strict else tuple(self.knowledge.facts(table.name))
        data: dict[str, Any] = {
            "comment": "" if strict else table.comment,
            "columns": [
                {"name": c.name, "type": c.type, "nullable": c.nullable, "unit": None if strict else c.unit} for c in table.columns
            ],
        }
        if detail == "full" and not strict:
            data["facts"] = [
                {"id": f.id, "kind": f.kind.value, "status": f.status.value, "text": f.text, "data": dict(f.data)}
                for f in facts
            ]
        asks = () if strict else self._questions_of(table.name)
        if asks:  # от ответа человека зависят числа: модель видит вопрос там же, где читает таблицу
            data["open_questions"] = [{"about": q.id, "text": q.question.text} for q in asks]
        trusted = {
            "ok": True,
            "table": table.name,
            "rows_estimate": None if strict else table.rows_estimate,
            "columns_total": len(table.columns),
            "facts_total": len(facts),
            **({"access": False} if not table.readable else {}),
        }
        return ToolOutcome(render(trusted, data, ("columns", "facts")))

    async def _tool_column_profile(self, args: dict[str, Any]) -> ToolOutcome:
        if self.policy.level.value < 2:
            raise ToolFailure("denied", W("run_4"), W("run_5"))
        table = self._find_table(args["table"])
        await self.guard_tables([table.name], data=True)
        if f"{table.name}.{args['column']}".lower() in self.hidden_columns:
            raise ToolFailure("denied", W("run_6"), W("run_7"))
        column = next((c for c in table.columns if c.name == args["column"]), None)
        if column is None:
            names = [c.name for c in table.columns]
            near = difflib.get_close_matches(args["column"], names, n=3, cutoff=0.5)
            raise ToolFailure(
                "not_found",
                W("run_29", e0=table.name, e1=args['column']) + (W("run_41", e0=', '.join(near)) if near else ""),
                W("run_8"),
            )
        schema, _, name = table.name.partition(".")
        ref_table = f"{_quote(schema)}.{_quote(name)}" if name else _quote(schema)
        col = _quote(column.name)
        parts = ["count(*) AS n", f"count({col}) AS non_null", f"count(DISTINCT {col}) AS distinct_values"]
        dated = _is_date_type(column.type)
        if dated:
            parts += [f"min({col}) AS min_value", f"max({col}) AS max_value"]
        query = Query(f"SELECT {', '.join(parts)} FROM {ref_table}", self.source, Author.AGENT)
        result = await self.executor.run(query, self.run_limits)
        rows = await self.executor.read(result.ref, 0, 1)
        if not rows:
            raise ToolFailure("internal", W("run_9"), W("run_10"), True)
        row = rows[0]
        trusted = {
            "ok": True,
            "table": table.name,
            "column": column.name,
            "rows": row.get("n"),
            "non_null": row.get("non_null"),
            "distinct": row.get("distinct_values"),
        }
        # Первая и последняя дата — итог по всей таблице; при малом числе записей они выдают одну запись (правило «не меньше 5»).
        enough = isinstance(row.get("n"), int) and row["n"] >= MIN_PROFILE_ROWS
        data = {"min": row.get("min_value"), "max": row.get("max_value")} if dated and enough else None
        return ToolOutcome(render(trusted, data))

    async def _tool_query_run(self, args: dict[str, Any]) -> ToolOutcome:
        await self.guard_sql(args["sql"])
        if not re.search(r"\bfrom\b|\(", args["sql"], re.IGNORECASE):  # «select 1»: данных не читает. С функцией — решает защита запросов
            raise ToolFailure("no_table", W("run_55"), W("run_56"))
        given = dict(args.get("params", {}))
        if self.default_params is not None:  # параметры анализа подставляются сами, если запрос на них ссылается
            given = {**self.default_params(args["sql"]), **given}
        params = _convert_params(given)
        self._allowed = self._allowed.with_years(_param_years(params))
        query = Query(args["sql"], self.source, Author.AGENT, params)
        if self.before_query is not None:
            reason = self.before_query(query)
            if reason:
                raise ToolFailure("needs_human", reason, W("run_30"))
        result = await self.executor.run(query, self.run_limits)
        gaps = tuple(await self.prepare(sql=query.sql)) if self.prepare is not None else ()  # запрос прошёл: теперь знания о его таблицах
        findings = (*await self._check(query, result), *gaps)
        hidden_idx = self.hidden_for(query, result) if self.hidden_for is not None else set()
        hidden = frozenset(c.name for i, c in enumerate(result.columns) if i in hidden_idx)
        shape, preview, why_rows = await self._shape_and_preview(query, result)
        if preview is not None and hidden:
            preview = [{k: v for k, v in row.items() if k not in hidden} for row in preview]
        record = ResultRecord(result, findings, shape, hidden)
        self.results[result.ref] = record
        if self.on_result is not None:
            self.on_result(record)
        trusted_view, data = self.policy.result_view(result, shape, preview, str(why_rows))
        trusted = {
            "ok": True,
            **trusted_view,
            "state": record.state.value,
            "checks": self.policy.findings_view(findings, aggregate=self.policy.allows_rows(shape)),
        }
        # Человеку находки показываются полностью (с числами из данных); модели ушло урезанное — оно в tool.result.
        full = [
            {"id": f.id, "result": f.result.value, "message": f.message, "fix": f.fix, "evidence": dict(f.evidence)}
            for f in findings
        ]
        event = ("check", {"result": result.ref, "state": record.state.value, "shape": shape.value, "shape_reason": why_rows, "findings": full})
        return ToolOutcome(render(trusted, data, ("preview",)), {"ref": result.ref}, (event,))

    async def _tool_result_read(self, args: dict[str, Any]) -> ToolOutcome:
        record = self.results.get(args["ref"])
        if record is None:
            raise ToolFailure(
                "not_found",
                W("run_11", e0=args['ref']),
                W("run_12"),
            )
        if not self.policy.allows_rows(record.shape):
            raise ToolFailure(
                "denied",
                W("run_13"),
                W("run_14"),
            )
        offset = int(args.get("offset", 0))
        limit = int(args.get("limit", 50))
        rows = await self.executor.read(record.result.ref, offset, min(limit, 50))
        if record.hidden:
            rows = [{k: v for k, v in row.items() if k not in record.hidden} for row in rows]
        trusted = {"ok": True, "ref": record.result.ref, "offset": offset, "rows_total": record.result.rows}
        if record.result.rows <= 50:  # такие строки уже пришли в ответе query_run: чтение по одной стоило бы обращения на каждую
            trusted["note"] = W("run_54")
        return ToolOutcome(render(trusted, {"rows": rows}, ("rows",)))

    async def _tool_ask_user(self, args: dict[str, Any]) -> ToolOutcome:
        known = self._open_question(args.get("about"))
        if args.get("about") and known is None:
            return ToolOutcome(error_content("not_found", W("run_51"), W("run_52")), {"failed": "not_found"})
        # вопрос самой программы: слова и варианты её, а не модели, иначе человек согласился бы не с тем, что запишется
        question = Question(known.question.text, known.question.options, known.question.affects) if known else Question(args["question"], tuple(args["options"]), args["affects"])
        events: list[tuple[str, Mapping[str, Any]]] = [
            ("question", {"text": question.text, "options": list(question.options), "affects": question.affects})
        ]
        try:
            reply = await self.human.answer(question)
        except Exception as exc:  # noqa: BLE001 - ответ человека не пришёл по любой причине
            events.append(("error", {"where": "human", "type": type(exc).__name__}))
            return ToolOutcome(
                error_content(
                    "no_answer",
                    W("run_42"),
                    W("run_43"),
                ),
                {"failed": "no_answer"},
                tuple(events),
            )
        events.append(("answer", {"text": reply}))
        if known is not None and reply in known.question.options:
            option = known.option_ids[known.question.options.index(reply)]
            settle = getattr(self.human, "settle", None)
            if settle is not None and option not in known.free_text and await settle(known.id, option):
                return ToolOutcome(dump({"ok": True, "answer": reply, "saved": W("run_53")}), {"settled": known.id}, tuple(events))
        return ToolOutcome(dump({"ok": True, "answer": reply}), {}, tuple(events))

    def _questions_of(self, table: str) -> tuple[Any, ...]:
        getter = getattr(self.knowledge, "questions", None)
        return tuple(q for q in getter() if getattr(q, "table", None) == table and len(q.option_ids) == len(q.question.options))[:3] if getter else ()

    def _open_question(self, qid: str | None) -> Any:
        getter = getattr(self.knowledge, "questions", None)
        return next((q for q in getter() if q.id == qid and len(q.option_ids) == len(q.question.options)), None) if qid and getter else None

    # --- проверки и форма результата -----------------------------------------------------------

    async def _check(self, query: Query, result: Result) -> tuple[Finding, ...]:
        try:
            raw = await self.checker.check(CheckRequest(query, self.knowledge, result, self.executor))
        except Exception as exc:  # noqa: BLE001 - сбой проверок не должен выглядеть как «чисто»
            why = W("run_15", e0=type(exc).__name__)
            return tuple(Finding(i, CheckState.NOT_CHECKED, why) for i in STAGE0_CHECKS)
        by_id: dict[str, Finding] = {}
        for finding in raw:
            by_id.setdefault(finding.id, finding)
        return tuple(
            by_id.get(i) or Finding(i, CheckState.NOT_CHECKED, W("run_44"))
            for i in STAGE0_CHECKS
        )

    async def _shape_and_preview(
        self, query: Query, result: Result
    ) -> tuple[Shape, list[dict[str, Any]] | None, str]:
        """(форма, строки для показа, полная причина «это строки»). Причина — только человеку, модели общий текст."""
        if result.truncated:  # БП-9: итог по обрезанному результату не итог
            return Shape.ROWS, None, W("run_16")
        if self.classifier is None:  # классификатора нет: доказать «итоги» нечем, значит строки
            return Shape.ROWS, None, W("run_17")
        try:
            explain = getattr(self.classifier, "explain", None)
            if explain is not None:
                verdict = await explain(query, self.knowledge, self.executor)
                shape, reason = verdict if isinstance(verdict, tuple) else (verdict.shape, verdict.reason)
            else:
                shape, reason = await self.classifier.classify(query, self.knowledge, self.executor), ""
        except Exception as exc:  # noqa: BLE001 - сомнение — ROWS
            return Shape.ROWS, None, W("run_31", e0=type(exc).__name__)
        if not self.policy.allows_rows(shape):
            return shape, None, reason
        try:
            rows = await self.executor.read(result.ref, 0, 50)
        except Exception:  # noqa: BLE001
            return Shape.ROWS, None, W("run_32")
        return shape, rows, reason

    # --- окончательный ответ -------------------------------------------------------------------

    def allow_text(self, text: str) -> None:
        """Числа из названий, которые дал человек («Топ-10»): их можно повторить в ответе, это не числа о данных."""
        more = ans.AllowedNumbers.from_question(text)
        self._allowed = ans.AllowedNumbers(self._allowed.digits | more.digits, self._allowed.words | more.words, self._allowed.names)

    def foreign_numbers(self, text: str) -> list[str]:
        return ans.find_foreign_numbers(text, self._allowed_now())

    def _allowed_now(self) -> ans.AllowedNumbers:
        """Числа из вопроса и параметров плюс имена таблиц и колонок источника с цифрой: они названия, а не числа."""
        names = [n for t in self._tables() for n in (t.name, *(c.name for c in t.columns))]
        return self._allowed.with_names(names)

    async def _value_for(self, ref: ValueRef) -> tuple[AnswerValue | None, list[str], str]:
        """(значение с паспортом, предупреждения проверок, причина отказа). Одна проверка ссылки для ответа и для спасения."""
        found, issue = await self._resolve(ref)
        if issue:
            return None, [], issue
        assert found is not None
        value, record = found
        agg = self.policy.allows_rows(record.shape)
        warned = []
        for f in record.findings:
            if f.result is CheckState.WARNING:
                warned.append(f"{f.id}: {self.policy.text_view(f.message, aggregate=agg)}")
                self._full_warning[warned[-1].rstrip(". ")] = f"{f.id}: {f.message}".rstrip(". ")  # модели — с закрытыми числами, человеку — целиком
        passport = self.passports.build(record.result, ref.column, record.findings, self.knowledge)
        if passport.state is CheckState.BLOCKED:
            return None, warned, "blocked"
        return AnswerValue(ref, value, passport), warned, ""

    async def check_final(self, text: str) -> FinalOutcome:
        parsed = ans.parse_final(text)
        if isinstance(parsed, ans.ParseFailure):
            return _reject(parsed.problem, malformed=True)
        allowed = self._allowed_now()
        if isinstance(parsed, ans.ParsedDecline):
            problems = []
            if not self.searched and not self.uncited_ok:
                problems.append(W("run_33"))
            foreign = ans.find_foreign_numbers(parsed.reason, allowed)
            if foreign:
                problems.append(W("run_34", e0=', '.join(foreign)))
            if problems:
                return _reject(" ".join(problems))
            return FinalOutcome("declined", reason=parsed.reason)

        if parsed.catalog_only:  # состав данных по названиям и описаниям: поиск обязателен, чисел и ссылок нет
            problems = [W("run_33")] if not self.searched else []
            problems += ans.text_problems(parsed.blocks, parsed.assumptions, parsed.not_done, allowed, catalog_only=True)
            if problems:
                return _reject(" ".join(problems), record={"problems": problems})
            answer = Answer(parsed.blocks, (), parsed.assumptions, parsed.not_done, catalog_only=True)
            return FinalOutcome("accepted", answer=answer, record=_answer_record(answer))

        if parsed.talk_only:  # пояснение без расчёта: если в этом ходе уже считали, вывод обязан ссылаться на результат
            problems = [W("tlk_3")] if self.results else []
            problems += ans.text_problems(parsed.blocks, parsed.assumptions, parsed.not_done, allowed, uncited_ok=True)
            if problems:
                return _reject(" ".join(problems), record={"problems": problems})
            answer = Answer(parsed.blocks, (), parsed.assumptions, parsed.not_done, talk_only=True)
            return FinalOutcome("accepted", answer=answer, record=_answer_record(answer))

        problems = ans.text_problems(parsed.blocks, parsed.assumptions, parsed.not_done, allowed, uncited_ok=self.uncited_ok)
        values: dict[str, AnswerValue] = {}
        warned: list[str] = []
        for i, block in enumerate(parsed.blocks, 1):
            for name, ref in block.refs.items():
                key = _ref_key(ref)
                if key in values:
                    continue
                value, warns, issue = await self._value_for(ref)
                warned += warns
                if issue == "blocked":
                    problems.append(W("run_46", e0=i, e1=name))
                elif issue:
                    problems.append(W("run_45", e0=i, e1=name, e2=issue))
                else:
                    assert value is not None
                    values[key] = value
        if problems:
            return _reject(" ".join(problems), record={"problems": problems})
        unique = [w.rstrip(". ") for w in dict.fromkeys(warned)]
        # Предупреждение модель уже видела в ответе query_run вместе с полем fix. Возврат — один раз и только если допущений нет совсем;
        # иначе не названное дописывает программа своими словами: повтор всего ответа ради этого стоил бы ещё одного обращения.
        if warned and not parsed.assumptions and not self._warning_returned:
            self._warning_returned = True
            return _reject(
                W("run_47")
                + "; ".join(unique)
                + W("run_35"),
                record={"warnings": unique},
            )
        told = " ".join(parsed.assumptions).replace("C-", "Ч-")  # в английском ходе номера проверок у модели латинские
        added = tuple(self._full_warning.get(w, w) for w in unique if w.split(":", 1)[0] not in told)
        answer = Answer(parsed.blocks, tuple(values.values()), (*parsed.assumptions, *added), parsed.not_done)
        return FinalOutcome("accepted", answer=answer, record=_answer_record(answer))

    async def salvage(self, text: str) -> FinalOutcome:
        """Два окончательных ответа подряд отклонены (1.7): человеку идёт то, что проверку прошло, с пометкой, что она не пройдена.

        Число вне ссылки закрывается пометкой, а слова вокруг остаются: вместе с абзацем пропал бы и доказанный вывод, и оговорка к нему.
        Блок со ссылкой, которую не доказать, не показывается совсем: подставить на его место «похожее» нельзя. Если проверенного не осталось, это честный отказ с тем, что найдено по ходу. Выдаётся только то, что прошло
        те же проверки, что и обычный ответ; непроверенное число не уходит никогда."""
        parsed = ans.parse_final(text)
        found = " ".join(self.progress())
        allowed = self._allowed_now()
        if isinstance(parsed, ans.ParsedDecline):  # отказ ничего не утверждает о величинах: предложения без чисел остаются
            kept_text = ans.sentences_without_numbers(parsed.reason, allowed) if self.searched or self.uncited_ok else ""
            return FinalOutcome("declined", reason=kept_text or W("fb_2", e0=found))
        if not isinstance(parsed, ans.ParsedAnswer):  # не по форме или пусто: проверка ссылок тут ни при чём, так и говорим
            return FinalOutcome("declined", reason=W("fb_4", e0=found) if found else W("fb_5"))
        strict = parsed.catalog_only
        if strict:
            allowed = allowed.without_numbers()
        kept: list[Any] = []
        values: dict[str, AnswerValue] = {}
        warned: list[str] = []
        dropped = covered = 0
        for block in parsed.blocks:
            used = {m.group(1) for m in ans.PLACEHOLDER.finditer(block.text)}
            if strict:  # описание данных: убираются предложения с числами, а не весь абзац
                block = replace(block, text=ans.sentences_without_numbers(block.text, allowed))
            hidden = 0
            if not strict and ans.PLACEHOLDER.search(block.text):  # абзац стоит на доказанном: закрываем только лишнее число
                text_, hidden = ans.cover_numbers(block.text, allowed, W("fb_6"))
                block = replace(block, text=text_)
            bad = not block.text or bool(used - set(block.refs)) or bool(ans.find_foreign_numbers(block.text, allowed, strict=strict))
            mine: dict[str, AnswerValue] = {}
            for ref in () if bad else block.refs.values():
                value, warns, issue = await self._value_for(ref)
                if issue or value is None:
                    bad = True
                    break
                mine[_ref_key(ref)] = value
                warned += warns
            if bad:
                dropped += 1
            else:
                kept.append(block)
                values.update(mine)
                covered += hidden
        cited = any(ans.PLACEHOLDER.search(b.text) for b in kept)
        if not kept or (not cited and not strict and not self.uncited_ok):
            return FinalOutcome("declined", reason=W("fb_2", e0=found))
        clean = lambda items: tuple(i for i in items if not ans.find_foreign_numbers(i, allowed, strict=strict))  # noqa: E731
        unique = [w.rstrip(". ") for w in dict.fromkeys(warned)]
        not_done = (W("fb_1"), *([W("fb_3", e0=dropped)] if dropped else []), *([W("fb_7", e0=covered)] if covered else []), *clean(parsed.not_done))
        answer = Answer(tuple(kept), tuple(values.values()), (*clean(parsed.assumptions), *(self._full_warning.get(w, w) for w in unique)), not_done, catalog_only=strict)
        return FinalOutcome("accepted", answer=answer, record={**_answer_record(answer), "salvaged": True})

    async def _resolve(self, ref: ValueRef) -> tuple[tuple[Any, ResultRecord] | None, str]:
        record = self.results.get(ref.result)
        if record is None:
            return None, W("run_18", e0=ref.result)
        names = {c.name for c in record.result.columns}
        if ref.column not in names:
            return None, W("run_19", e0=ref.result, e1=ref.column, e2=', '.join(sorted(names)))
        if record.result.truncated:
            return None, W("run_20", e0=ref.result)
        blocked = [f for f in record.findings if f.result is CheckState.BLOCKED]
        if blocked:
            agg = self.policy.allows_rows(record.shape)
            detail = "; ".join(
                f"{f.id}: {self.policy.text_view(f.message, aggregate=agg)} {self.policy.text_view(f.fix, aggregate=agg)}".strip()
                for f in blocked
            )
            return None, W("run_21", e0=ref.result, e1=detail)
        missing = [k for k in ref.key if k not in names]
        if missing:
            return None, W("run_22", e0=ref.result, e1=', '.join(missing))
        try:
            if not ref.key:
                if record.result.rows != 1:
                    return None, W("run_48", e0=ref.result, e1=record.result.rows)
                rows = await self.executor.read(ref.result, 0, 2)
                matches = rows[:2]
            else:
                matches = []
                offset = 0
                while offset < min(record.result.rows, MAX_SCAN_ROWS):
                    page = await self.executor.read(ref.result, offset, SCAN_PAGE)
                    if not page:
                        break
                    matches += [r for r in page if all(_eq(r.get(k), v) for k, v in ref.key.items())]
                    offset += len(page)
        except AnalystError as err:
            return None, W("run_36", e0=err.code.value)
        if len(matches) != 1:
            word = W("run_23") if not matches else W("run_24")
            return None, W("run_25", e0=word)
        return (matches[0].get(ref.column), record), ""

    def progress(self) -> tuple[str, ...]:
        lines = [
            W("run_3", e0=rec.result.ref, e1=rec.result.rows, e2=rec.state.value) for rec in self.results.values()
        ]
        return tuple(lines) if lines else (W("run_26"),)


def _reject(remark: str, *, malformed: bool = False, record: Mapping[str, Any] | None = None) -> FinalOutcome:
    return FinalOutcome("rejected", remark=remark, malformed=malformed, record=record or {"problems": [remark]})


def _ref_key(ref: ValueRef) -> str:
    return json.dumps([ref.result, ref.column, dict(ref.key)], sort_keys=True, default=str)


def _answer_record(answer: Answer) -> dict[str, Any]:
    return {
        "blocks": [{"text": b.text, "refs": {k: _ref_json(r) for k, r in b.refs.items()}} for b in answer.blocks],
        "values": [{"ref": _ref_json(v.ref), "value": v.value, "state": v.passport.state.value} for v in answer.values],
        "assumptions": list(answer.assumptions),
        "not_done": list(answer.not_done),
        **({"catalog_only": True} if answer.catalog_only else {}),
        **({"talk_only": True} if answer.talk_only else {}),
    }


def _ref_json(ref: ValueRef) -> dict[str, Any]:
    return {"result": ref.result, "column": ref.column, "key": dict(ref.key)}


def _convert_params(raw: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, value in raw.items():
        try:
            out[name] = _convert_param(value)
        except (ValueError, InvalidOperation, TypeError):
            raise ToolFailure(
                "bad_params",
                W("run_37", e0=name),
                W("run_38"),
            ) from None
    return out


def _convert_param(value: Any) -> Any:
    if isinstance(value, Mapping):
        if set(value) != {"start", "end"}:
            raise ValueError
        return DateRange(date.fromisoformat(value["start"]), date.fromisoformat(value["end"]))
    if isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, str):
        if len(value) == 10 and value[4:5] == "-":
            try:
                return date.fromisoformat(value)
            except ValueError:
                return value
        return value
    if isinstance(value, Sequence):
        return tuple(str(v) for v in value)
    raise TypeError


def _param_years(params: Mapping[str, Any]) -> set[int]:
    years: set[int] = set()
    for value in params.values():
        if isinstance(value, DateRange):
            years |= {value.start.year, value.end.year}
        elif isinstance(value, date):
            years.add(value.year)
    return years
