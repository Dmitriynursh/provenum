"""Цикл агента (ТЗ 3.4): контекст, модель, инструменты, проверка ответа, журнал, пределы.

`run_turn` один и тот же в живом ходе и при воспроизведении: меняются только модель (записанные
ответы), инструменты (записанные результаты) и часы. Поэтому воспроизведение сверяет всё, что ушло модели.
"""

from __future__ import annotations

from analyst.agent import words
from analyst.agent.words import W

import asyncio
import inspect
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from analyst.agent.context import (
    ContextInputs,
    build_context,
    initial_history,
    instructions_version,
    limit_notice,
    load_instructions,
)
from analyst.agent.journal import Journal, MemoryJournal, read_journal, utc_now
from analyst.agent.policy import SendPolicy
from analyst.agent.runtime import FinalOutcome, ToolOutcome, ToolRuntime
from analyst.agent.tools import (
    TOOL_SPECS,
    specs_for,
    TOOLS_VERSION,
    canonical_args,
    content_digest,
    dump,
    error_content,
    spec_for,
    validate_args,
)
from analyst.contracts import (
    STAGE0_CHECKS,
    Answer,
    Checker,
    Executor,
    Human,
    Knowledge,
    KnowledgeMode,
    PassportBuilder,
    SendLevel,
    ShapeClassifier,
    ToolCall,
    TurnLimits,
    TurnResult,
    TurnStatus,
    Usage,
)
from analyst.models.base import JournaledGateway, ModelError
from analyst.models.recorded import RecordedGateway, reply_to_dict, usage_to_dict

APP_VERSION = "0.6.0"
MAX_LOOP_BLOCKS = 3
# Правила хода, которые менялись между версиями; номер пишется в журнал (`versions.rules`), воспроизведение берёт тот, что в записи.
# 1 — токены хода считают весь вход вместе с кэшем, отклонённые ответы повторяются до пределов; 2 — только новые токены (вход минус кэш плюс выход),
# после двух отклонённых окончательных ответов подряд человек получает проверенное с пометкой (раздел 1 спецификации 0.3.0).
# 3 — в длинном ходе модель получает напоминание о пройденных шагах.
RULES = 3
PACE_FROM, PACE_EVERY = 8, 5  # с какого шага и как часто напоминать модели, что всё посчитанное уже доступно
MAX_REJECTED_FINALS = 2


class Backend(Protocol):
    async def call_tool(self, call: ToolCall) -> ToolOutcome: ...

    async def check_final(self, text: str) -> FinalOutcome: ...

    async def salvage(self, text: str) -> FinalOutcome: ...

    def progress(self) -> tuple[str, ...]: ...


class ReplayDivergence(Exception):
    """Воспроизведение дошло до места, которого нет в журнале."""


@dataclass(frozen=True)
class TurnParams:
    task: str
    source: str
    mode: KnowledgeMode
    level: SendLevel
    limits: TurnLimits
    today: date
    notes: str = ""
    dialect: str = "PostgreSQL"
    lang: str = "ru"  # язык текстов модели: берётся один раз в начале хода и пишется в журнал
    rules: int = RULES  # правила хода (см. RULES): старые записи воспроизводятся по своим


@dataclass(frozen=True)
class TurnOutcome:
    status: TurnStatus
    answer: Answer | None
    reason: str
    usage: Usage


class Ticker:
    """Часы хода. Каждый отсчёт пишется в журнал (`budget`), чтобы воспроизведение повторило пределы."""

    def __init__(self, journal: Any, source: Callable[[], float]) -> None:
        self._journal = journal
        self._source = source

    def __call__(self) -> float:
        value = float(self._source())
        self._journal.append("budget", elapsed=value)
        return value


def new_tokens(used: Usage, rules: int = RULES) -> int:
    """Токены хода для предела. С правил 2 только новые: вход без взятого из кэша плюс выход (кэш не тратит предел, хотя вход его включает)."""
    if rules < 2:
        return used.input_tokens + used.output_tokens
    return max(used.input_tokens - used.cached_tokens, 0) + used.output_tokens


def limit_reason(limits: TurnLimits, used: Usage, rules: int = RULES) -> str:
    if used.steps >= limits.steps:
        return "шаги"
    if new_tokens(used, rules) >= limits.tokens:
        return "токены"
    if used.money >= limits.money:
        return "деньги"
    if used.seconds >= limits.seconds:
        return "время"
    return ""


def _limits_json(limits: TurnLimits) -> dict[str, Any]:
    return {"steps": limits.steps, "tokens": limits.tokens, "money": str(limits.money), "seconds": limits.seconds}


def _limits_from_json(data: Mapping[str, Any]) -> TurnLimits:
    return TurnLimits(int(data["steps"]), int(data["tokens"]), Decimal(str(data["money"])), float(data["seconds"]))


@dataclass
class _State:
    history: list[dict[str, Any]]
    plan_steps: int = 0
    notices: int = 0
    steps: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    money: Decimal = Decimal(0)
    seen: dict[str, list[str]] = field(default_factory=dict)
    loop_blocks: int = 0
    invalid_streak: int = 0
    rejected_streak: int = 0  # подряд отклонённых окончательных ответов; новая работа с инструментами обнуляет

    def usage(self, seconds: float) -> Usage:
        return Usage(self.steps, self.input_tokens, self.cached_tokens, self.output_tokens, self.money, seconds)


async def run_turn(
    params: TurnParams,
    *,
    gateway: JournaledGateway,
    backend: Backend,
    knowledge: Knowledge,
    journal: Any,
    tick: Callable[[], float],
    sleep: Callable[[float], Awaitable[None]],
    retries: int = 2,
    max_invalid: int = 3,
    on_state: Callable[[_State], None] | None = None,
    tools: Sequence[Any] = TOOL_SPECS,
    steering: Callable[[], list[str]] | None = None,
) -> TurnOutcome:
    journal.append(
        "turn.start",
        task=params.task,
        source=params.source,
        knowledge=params.mode.value,
        level=int(params.level),
        limits=_limits_json(params.limits),
        today=params.today.isoformat(),
        notes=params.notes,
        lang=params.lang,
        dialect=params.dialect,
    )
    journal.append(
        "versions",
        app=APP_VERSION,
        rules=params.rules,
        instructions=instructions_version(),
        tools=TOOLS_VERSION,
        checks=list(STAGE0_CHECKS),
    )
    inputs = context_inputs(params, knowledge)
    st = _State(history=initial_history(params.task, params.today, params.limits))
    if on_state:
        on_state(st)
    seconds = 0.0

    def finish(status: TurnStatus, reason: str, answer: Answer | None = None) -> TurnOutcome:
        nonlocal seconds
        seconds = tick()
        used = st.usage(seconds)
        not_done: tuple[str, ...] = ()
        if status is TurnStatus.LIMIT:
            not_done = (W("loo_4", e0=reason), *backend.progress())
            answer = Answer(blocks=(), values=(), assumptions=(), not_done=not_done)
        journal.append(
            "turn.end", status=status.value, reason=reason, usage=usage_to_dict(used), not_done=list(not_done)
        )
        return TurnOutcome(status, answer, reason, used)

    async def dispatch(call: ToolCall) -> str:
        journal.append("tool.call", id=call.id, name=call.name, arguments=dict(call.arguments))
        by = "loop"
        record: Mapping[str, Any] = {}
        events: tuple[tuple[str, Mapping[str, Any]], ...] = ()
        spec = next((t for t in tools if t.name == call.name), None)
        signature = f"{call.name}:{canonical_args(call.arguments)}"
        error = validate_args(spec.schema, call.arguments) if spec else None
        previous = st.seen.get(signature, [])
        if spec is None:
            content = error_content("unknown_tool", W("loo_5", e0=call.name), W("loo_6"))
        elif error:
            content = error_content("bad_arguments", error, W("loo_19"))
        elif len(previous) >= 2 and previous[-1] == previous[-2]:
            st.loop_blocks += 1
            record = {"blocked": "loop"}
            content = error_content(
                "loop",
                W("loo_24"),
                W("loo_25"),
            )
            journal.append("tool.result", id=call.id, name=call.name, by=by, content=content, **record)
            return content
        elif call.name == "plan_update":
            st.plan_steps = len(call.arguments["steps"])
            content = dump({"ok": True, "steps": st.plan_steps})
        else:
            by = "tool"
            outcome = await backend.call_tool(call)
            content, record, events = outcome.content, outcome.record, outcome.events
        st.seen.setdefault(signature, []).append(content_digest(content))
        for kind, data in events:
            journal.append(kind, **data)
        journal.append("tool.result", id=call.id, name=call.name, by=by, content=content, **record)
        return content

    while True:
        elapsed = tick()
        used = st.usage(elapsed)
        stop = limit_reason(params.limits, used, params.rules)
        if stop:
            return finish(TurnStatus.LIMIT, f"предел хода исчерпан: {stop}")
        if st.loop_blocks >= MAX_LOOP_BLOCKS:
            return finish(TurnStatus.LIMIT, "хождение по кругу: одинаковые вызовы повторяются")

        for text in (steering() if steering else ()):  # дополнение человека на ходу: дописывается, прошлое не меняется
            journal.append("steer", text=text)
            st.history.append({"role": "user", "content": W("loo_20", e0=text)})
        notice, st.notices = limit_notice(params.limits, used, st.notices, params.rules)
        if notice:  # дописывается и остаётся в истории; прошлое не меняется
            st.history.append({"role": "user", "content": notice})
        if params.rules >= 3 and st.steps >= PACE_FROM and (st.steps - PACE_FROM) % PACE_EVERY == 0:  # длинный ход: напомнить, что пора отвечать
            st.history.append({"role": "user", "content": W("loo_31", e0=st.steps)})
        built = build_context(inputs, st.history)
        reply = None
        for attempt in range(retries + 1):
            try:
                # Вызов модели не длиннее остатка времени хода: предел хода обязан останавливать ход и посреди вызова.
                remaining = max(params.limits.seconds - elapsed, 0.1)
                try:
                    reply = await asyncio.wait_for(
                        gateway.complete(built.system, built.messages, tools), timeout=remaining
                    )
                except TimeoutError:
                    raise ModelError("turn_timeout", "вышло время хода во время вызова модели") from None
                break
            except ModelError as err:
                journal.append(
                    "error",
                    where="model",
                    code=err.code,
                    message=err.message,
                    retryable=err.retryable,
                    attempt=attempt,
                )
                if err.code == "turn_timeout":
                    return finish(TurnStatus.LIMIT, "предел хода исчерпан: время")
                if err.retryable and attempt < retries:
                    await sleep(max(0.5 * 2**attempt, err.retry_after or 0.0))
                    continue
                return finish(TurnStatus.ERROR, f"модель недоступна: {err.message}")
        assert reply is not None
        st.steps += 1
        st.input_tokens += reply.usage.input_tokens
        st.cached_tokens += reply.usage.cached_tokens
        st.output_tokens += reply.usage.output_tokens
        st.money += reply.usage.money
        journal.append(
            "model.call",
            level=int(params.level),
            fingerprint=built.fingerprint,
            usage=usage_to_dict(reply.usage),
            step=st.steps,
        )
        journal.append("model.response", **reply_to_dict(reply))

        truncated = reply.stop_reason == "max_tokens"
        if reply.calls and truncated:
            # Оборванный вызов не выполняется и в историю как вызов не попадает.
            st.invalid_streak += 1
            st.history.append(_assistant_entry(reply, drop_calls=True))
            st.history.append(
                {
                    "role": "user",
                    "content": W("loo_21"),
                }
            )
        elif reply.calls:
            st.invalid_streak = 0
            st.rejected_streak = 0
            st.history.append(_assistant_entry(reply))
            for call in reply.calls:
                content = await dispatch(call)
                st.history.append({"role": "tool", "tool_call_id": call.id, "name": call.name, "content": content})
        elif truncated:
            st.invalid_streak += 1
            st.history.append(_assistant_entry(reply))
            st.history.append(
                {"role": "user", "content": W("loo_29")}
            )
        else:
            st.history.append(_assistant_entry(reply))
            final = await backend.check_final(reply.text)
            journal.append(
                "answer.check",
                outcome=final.kind,
                remark=final.remark,
                reason=final.reason,
                malformed=final.malformed,
                **final.record,
            )
            if final.kind == "accepted":
                return finish(TurnStatus.ANSWERED, "", final.answer)
            if final.kind == "declined":
                return finish(TurnStatus.DECLINED, final.reason)
            st.invalid_streak = st.invalid_streak + 1 if final.malformed else 0
            if params.rules >= 2 and "warnings" not in final.record:  # возврат из-за предупреждений проверок отказом не считается
                st.rejected_streak += 1
                if st.rejected_streak >= MAX_REJECTED_FINALS:
                    saved = await backend.salvage(reply.text)
                    journal.append(
                        "answer.salvage", outcome=saved.kind, reason=saved.reason, **saved.record,
                    )
                    if saved.kind == "accepted":
                        return finish(TurnStatus.ANSWERED, "", saved.answer)
                    return finish(TurnStatus.DECLINED, saved.reason)
            st.history.append({"role": "user", "content": W("loo_30", e0=final.remark)})
        if st.invalid_streak >= max_invalid:
            return finish(TurnStatus.ERROR, "модель не выдаёт разбираемого вызова или ответа")


def _assistant_entry(reply: Any, *, drop_calls: bool = False) -> dict[str, Any]:
    """Ход ассистента в историю. `raw` (размышления с подписями и т. п.) кладётся как пришёл: модель его вернёт.

    Оборванный вызов (`drop_calls`): блоки tool_use убираются, остальное (размышления, текст) остаётся нетронутым,
    а следом идёт сообщение человека. Документация: оборванный блок с сообщением user после него принимается,
    а вызов без tool_result не принимается.
    """
    entry: dict[str, Any] = {"role": "assistant", "content": reply.text}
    if reply.raw:
        raw = [dict(b) for b in reply.raw]
        if drop_calls:
            raw = [b for b in raw if b.get("type") != "tool_use"]
        entry["raw"] = raw
    if reply.calls and not drop_calls:
        entry["tool_calls"] = [{"id": c.id, "name": c.name, "arguments": dict(c.arguments)} for c in reply.calls]
    return entry


# --- воспроизведение ----------------------------------------------------------------------


class ReplayBackend:
    """Отдаёт записанные результаты инструментов и решения проверки ответа."""

    def __init__(self, records: Sequence[Mapping[str, Any]]) -> None:
        self._results = [r for r in records if r["kind"] == "tool.result" and r.get("by") == "tool"]
        self._checks = [r for r in records if r["kind"] == "answer.check"]
        self._salvages = [r for r in records if r["kind"] == "answer.salvage"]
        ends = [r for r in records if r["kind"] == "turn.end"]
        self._not_done = tuple(ends[-1].get("not_done", ())) if ends else ()

    async def call_tool(self, call: ToolCall) -> ToolOutcome:
        if not self._results:
            raise ReplayDivergence(f"в журнале нет результата для вызова {call.name}")
        rec = self._results.pop(0)
        if rec["name"] != call.name:
            raise ReplayDivergence(f"вызван {call.name}, а в журнале {rec['name']}")
        return ToolOutcome(rec["content"])

    async def check_final(self, text: str) -> FinalOutcome:
        if not self._checks:
            raise ReplayDivergence("в журнале нет решения по ответу")
        rec = self._checks.pop(0)
        return FinalOutcome(
            rec["outcome"],
            remark=rec.get("remark", ""),
            reason=rec.get("reason", ""),
            answer=Answer((), ()) if rec["outcome"] == "accepted" else None,
            malformed=bool(rec.get("malformed", False)),
            record={k: rec[k] for k in ("problems", "warnings") if k in rec},
        )

    async def salvage(self, text: str) -> FinalOutcome:
        if not self._salvages:
            raise ReplayDivergence("в журнале нет решения о спасении ответа")
        rec = self._salvages.pop(0)
        return FinalOutcome(
            rec["outcome"], reason=rec.get("reason", ""), answer=Answer((), ()) if rec["outcome"] == "accepted" else None,
        )

    def progress(self) -> tuple[str, ...]:
        return self._not_done[1:] if self._not_done else ()


@dataclass(frozen=True)
class ReplayReport:
    identical: bool
    differences: tuple[str, ...]
    calls: tuple[tuple[str, Mapping[str, Any]], ...]
    status: str


_COMPARED = ("model.sent", "tool.call", "answer.check", "answer.salvage", "turn.end")


def _project(records: Sequence[Mapping[str, Any]]) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for r in records:
        kind = r["kind"]
        if kind == "model.sent":
            out.append((kind, (r["system"], r["messages"], [t["name"] for t in r["tools"]])))
        elif kind == "tool.call":
            out.append((kind, (r["id"], r["name"], r["arguments"])))
        elif kind in ("answer.check", "answer.salvage"):
            out.append((kind, r["outcome"]))
        elif kind == "turn.end":
            out.append((kind, r["status"]))
    return out


def compare_records(old: Sequence[Mapping[str, Any]], new: Sequence[Mapping[str, Any]]) -> list[str]:
    a, b = _project(old), _project(new)
    diffs: list[str] = []
    for i in range(max(len(a), len(b))):
        if i >= len(a):
            diffs.append(f"запись {i + 1}: в повторе лишнее {b[i][0]}")
            break
        if i >= len(b):
            diffs.append(f"запись {i + 1}: в повторе нет {a[i][0]}")
            break
        if a[i] != b[i]:
            diffs.append(f"запись {i + 1}: {a[i][0]} отличается")
            break
    return diffs


def context_inputs(params: TurnParams, knowledge: Any) -> ContextInputs:
    """Единственное место, где из знаний и параметров хода собираются входы контекста: ход и предпросмотр отправки идут через неё."""
    return ContextInputs(
        instructions=load_instructions(params.lang),
        project_notes=params.notes,
        source=params.source,
        mode=params.mode,
        level=params.level,
        tables=tuple(knowledge.tables()),
        facts=tuple(knowledge.facts()),
        task=params.task,
        questions=_open_questions(knowledge, params),
        dialect=params.dialect,
        lang=params.lang,
    )


def _open_questions(knowledge: Any, params: TurnParams) -> tuple[str, ...]:
    """Вопросы человеку без ответа (если у знаний они есть): модель видит их как неизвестное. В none и на уровне 1 их нет."""
    if params.mode is KnowledgeMode.NONE or params.level is SendLevel.SCHEMA:
        return ()
    getter = getattr(knowledge, "questions", None)
    if getter is None:
        return ()
    return tuple(f"[{q.id}] {q.question.text}" + (W("loo_22", e0=q.why[:160]) if q.why else "") for q in getter()[:10])


async def _resolve(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


async def replay_turn(
    path: Any,
    *,
    knowledge_for: Callable[[str, KnowledgeMode], Any],
    tools: Sequence[Any] = TOOL_SPECS,
) -> ReplayReport:
    """Прогоняет ход по журналу (файл JSONL или список записей): записанные ответы модели и результаты инструментов."""
    records = list(path) if isinstance(path, list) else read_journal(path)
    starts = [r for r in records if r["kind"] == "turn.start"]
    if not starts:
        return ReplayReport(False, ("в журнале нет turn.start",), (), "")
    s = starts[0]
    params = TurnParams(
        task=s["task"],
        source=s["source"],
        mode=KnowledgeMode(s["knowledge"]),
        level=SendLevel(s["level"]),
        limits=_limits_from_json(s["limits"]),
        today=date.fromisoformat(s["today"]),
        notes=s.get("notes", ""),
        dialect=s.get("dialect", "PostgreSQL"),
        lang=s.get("lang", "ru"),  # старые записи без языка русские
        rules=int(next((r.get("rules", 1) for r in records if r["kind"] == "versions"), 1)),  # старые записи шли по правилам 1
    )
    prev_lang = words.lang()
    words.use(params.lang)  # воспроизведение говорит на языке записи
    if tools is TOOL_SPECS:
        sent = next((r for r in records if r["kind"] == "model.sent"), {})
        names = {t["name"] for t in sent.get("tools", [])}
        tools = specs_for(params.dialect, "step_write" in names, params.lang, "dashboard_change" in names)
    mem = MemoryJournal()
    gateway = RecordedGateway.from_records(records)
    gateway.bind(mem)
    elapsed = iter([float(r["elapsed"]) for r in records if r["kind"] == "budget"])
    last = 0.0

    def source() -> float:
        nonlocal last
        last = next(elapsed, last)
        return last

    async def no_sleep(_: float) -> None:
        return None

    diffs: list[str] = []
    status = ""
    try:
        outcome = await run_turn(
            params,
            gateway=gateway,
            backend=ReplayBackend(records),
            knowledge=await _resolve(knowledge_for(params.source, params.mode)),
            journal=mem,
            tick=Ticker(mem, source),
            sleep=no_sleep,
            tools=tools,
        )
        status = outcome.status.value
    except Exception as exc:  # noqa: BLE001 - любое расхождение — отчёт, не падение
        diffs.append(f"воспроизведение остановилось: {type(exc).__name__}: {exc}")
    words.use(prev_lang)
    diffs += compare_records(records, mem.records)
    calls = tuple((r["name"], r["arguments"]) for r in mem.records if r["kind"] == "tool.call")
    return ReplayReport(not diffs, tuple(diffs), calls, status)


# --- Agent -----------------------------------------------------------------------------------


class Agent:
    """Реализует AgentRunner. Все части приходят снаружи; заглушек в этом пакете нет."""

    def __init__(
        self,
        *,
        gateway: JournaledGateway,
        executor: Executor,
        knowledge_for: Callable[[str, KnowledgeMode], Knowledge | Awaitable[Knowledge]],
        checker: Checker,
        classifier: ShapeClassifier | None = None,
        passports: PassportBuilder,
        journal_dir: Path,
        project_notes: str = "",
        clock: Callable[[], datetime] = utc_now,
        today: Callable[[], date] = date.today,
        new_turn_id: Callable[[], str] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        stopwatch: Callable[[], float] = time.monotonic,
        observer: Callable[[dict[str, Any]], None] | None = None,
        model_retries: int = 2,
        max_invalid_replies: int = 3,
        tools: Sequence[Any] | None = None,
        journal_factory: Callable[[str], Any] | None = None,
        steering: Callable[[], list[str]] | None = None,
        runtime_options: Callable[[], Mapping[str, Any]] | None = None,
        dialect: str = "PostgreSQL",
        lang: str = "ru",
        task_extra: Callable[[ToolRuntime], Awaitable[str]] | None = None,
        rules: int = RULES,
    ) -> None:
        self._task_extra = task_extra  # дописывает к вопросу то, что известно до первого обращения к модели (описание выбранных таблиц)
        self._rules = rules
        if not isinstance(gateway, JournaledGateway):
            raise TypeError("шлюз должен уметь писать в журнал хода (bind)")
        self._gateway = gateway
        self._executor = executor
        self._knowledge_for = knowledge_for
        self._checker = checker
        self._classifier = classifier
        self._passports = passports
        self._dir = journal_dir
        self._notes = project_notes
        self._clock = clock
        self._today = today
        self._new_id = new_turn_id or (lambda: f"turn-{utc_now():%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}")
        self._sleep = sleep
        self._stopwatch = stopwatch
        self._observer = observer
        self._retries = model_retries
        self._max_invalid = max_invalid_replies
        self._lang = "en" if lang == "en" else "ru"
        self._tools = tuple(tools) if tools is not None else specs_for(dialect, False, self._lang)  # описания инструментов на языке и диалекте хода
        self._journal_factory = journal_factory
        self._steering = steering
        self._runtime_options = runtime_options
        self._dialect = dialect
        self._lang = "en" if lang == "en" else "ru"
        self._lock = asyncio.Lock()  # шлюз привязан к журналу одного хода

    async def run(
        self,
        task: str,
        *,
        source: str,
        knowledge: KnowledgeMode,
        level: SendLevel,
        human: Human,
        limits: TurnLimits,
    ) -> TurnResult:
        async with self._lock:
            turn_id = self._new_id()
            path = self._dir / f"{turn_id}.jsonl"
            journal = self._journal_factory(turn_id) if self._journal_factory else Journal(path, turn_id, self._clock, self._observer)
            path = getattr(journal, "path", path)
            self._gateway.bind(journal)
            words.use(self._lang)  # язык берётся один раз в начале хода
            started = self._stopwatch()
            holder: list[_State] = []
            try:
                kn = await _resolve(self._knowledge_for(source, knowledge))
                known = {t.name for t in kn.tables()}
                known |= {part for name in known for part in name.split(".")}
                known |= {c.name for t in kn.tables() for c in t.columns}
                runtime = ToolRuntime(
                    task=task,
                    source=source,
                    executor=self._executor,
                    knowledge=kn,
                    checker=self._checker,
                    classifier=self._classifier,
                    passports=self._passports,
                    human=human,
                    policy=SendPolicy(level, known),
                    **(dict(self._runtime_options()) if self._runtime_options else {}),
                )
                if self._task_extra is not None:
                    task += await self._task_extra(runtime)
                params = TurnParams(task, source, knowledge, level, limits, self._today(), self._notes, self._dialect, self._lang, self._rules)
                outcome = await run_turn(
                    params,
                    gateway=self._gateway,
                    backend=runtime,
                    knowledge=kn,
                    journal=journal,
                    tick=Ticker(journal, lambda: self._stopwatch() - started),
                    sleep=self._sleep,
                    retries=self._retries,
                    max_invalid=self._max_invalid,
                    on_state=holder.append,
                    tools=self._tools,
                    steering=self._steering,
                )
            except Exception as exc:  # noqa: BLE001 - ход всегда заканчивается записью и исходом
                journal.append("error", where="agent", type=type(exc).__name__, message=str(exc)[:300])
                reason = f"внутренняя ошибка: {type(exc).__name__}"
                spent = holder[0].usage(self._stopwatch() - started) if holder else Usage()
                journal.append(
                    "turn.end",
                    status=TurnStatus.ERROR.value,
                    reason=reason,
                    usage=usage_to_dict(spent),
                    not_done=[],
                )
                return TurnResult(TurnStatus.ERROR, None, reason, spent, path)
            return TurnResult(outcome.status, outcome.answer, outcome.reason, outcome.usage, path)

    async def replay(self, source: Any) -> ReplayReport:
        return await replay_turn(source, knowledge_for=self._knowledge_for, tools=self._tools)
