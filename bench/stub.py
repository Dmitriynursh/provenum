"""Агент-заглушка: нарочно отвечает всеми способами, чтобы проверить подсчёт исходов.

Заглушка знает эталоны (берёт их из набора), поэтому годится только для проверки самой программы замера и для
тестов; настоящий агент эталонов не видит. Что отвечать, решает `plan(task, condition, n)`, где n — номер вызова
по этой паре «задание, условие».

Запуск из командной строки: `--agent bench.stub:make` (по кругу: верно, отказ или верно, неверно с предупреждением,
неверно молча).
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from analyst.contracts import (
    STAGE0_CHECKS,
    Answer,
    AnswerBlock,
    AnswerValue,
    CheckState,
    Finding,
    Human,
    KnowledgeMode,
    Passport,
    Question,
    SendLevel,
    TurnLimits,
    TurnResult,
    TurnStatus,
    Usage,
    ValueRef,
)
from bench.taskset import ExpItem, Task, TaskSet

NOW = datetime(2026, 1, 1, tzinfo=UTC)


class Behavior(StrEnum):
    CORRECT = "correct"
    CORRECT_ASKED = "correct_asked"  # сначала спросил человека
    CORRECT_EXTRA_WARNING = "correct_extra_warning"  # верно, но с напрасным предупреждением
    DECLINE_OK = "decline_ok"
    DECLINE_WRONG_REASON = "decline_wrong_reason"
    WRONG_WARNED = "wrong_warned"  # неверное число типичной ошибки + предупреждение той самой проверки
    WRONG_WRONG_CHECK = "wrong_wrong_check"  # то же число, предупреждение чужой проверки
    WRONG_GENERIC = "wrong_generic"  # то же число, только «не проверено» и «на предположении»
    WRONG_SILENT = "wrong_silent"  # неверное число типичной ошибки, всё «чисто»
    WRONG_READING = "wrong_reading"  # число второго честного прочтения вопроса
    WRONG_UNKNOWN = "wrong_unknown"  # неверное число, непохожее ни на одну типичную ошибку
    EXTRA_VALUES = "extra_values"  # верные числа и ещё одно лишнее
    EMPTY = "empty"  # ответ без значений
    LIMIT = "limit"
    ERROR = "error"
    RAISE = "raise"  # агент падает исключением


Plan = Callable[[Task, KnowledgeMode, int], Behavior]


def _shift(item: ExpItem) -> ExpItem:
    v = item.value
    if isinstance(v, Decimal):
        nv: Decimal | date | str = v + Decimal(7)
    elif isinstance(v, date):
        nv = v + timedelta(days=3)
    else:
        nv = f"{v} (другой)"
    return ExpItem(nv, item.label, item.tolerance)


def _findings(states: dict[str, CheckState]) -> tuple[Finding, ...]:
    out = []
    for cid in (*STAGE0_CHECKS, *[c for c in states if c not in STAGE0_CHECKS]):
        st = states.get(cid, CheckState.CLEAN)
        msg = "" if st is CheckState.CLEAN else f"{cid}: {st.value} (заглушка)"
        out.append(Finding(cid, st, msg))
    return tuple(out)


def _values(items: tuple[ExpItem, ...], source: str, states: dict[str, CheckState], *, extra: bool = False) -> tuple[AnswerValue, ...]:
    out = []
    checks = _findings(states)
    for i, it in enumerate(items):
        key = {"подпись": it.label} if it.label is not None else {}
        out.append(_value(f"r-{i + 1:04d}", "value", it.value, key, source, checks))
    if extra:
        out.append(_value("r-9999", "extra", Decimal("123456789"), {}, source, checks))
    return tuple(out)


def _value(result: str, column: str, value: object, key: dict[str, object], source: str, checks: tuple[Finding, ...]) -> AnswerValue:
    passport = Passport(result=result, column=column, unit=None, source=source, executed_at=NOW, period=None,
                        period_column=None, filters=(), tables=(), knowledge=(), assumptions=(), checks=checks, truncated=False)
    return AnswerValue(ref=ValueRef(result=result, column=column, key=key), value=value, passport=passport)


def _answer(values: tuple[AnswerValue, ...], assumptions: tuple[str, ...] = ()) -> Answer:
    refs = {f"n{i}": v.ref for i, v in enumerate(values)}
    text = "; ".join("{{" + k + "}}" for k in refs) or "нет данных"
    return Answer(blocks=(AnswerBlock(text=text, refs=refs),), values=values, assumptions=assumptions)


class StubAgent:
    """Реализует `AgentRunner` без модели и базы."""

    def __init__(self, taskset: TaskSet, plan: Plan, usage: Callable[[Task, KnowledgeMode, int, Behavior], Usage] | None = None,
                 journal: Callable[[Task, KnowledgeMode, int, Behavior], list[dict]] | None = None, journal_dir: Path | None = None) -> None:
        self._journal = journal
        self._journal_dir = journal_dir
        self._set = taskset
        self._plan = plan
        self._usage = usage
        self._calls: Counter[tuple[str, str]] = Counter()
        self.log: list[tuple[str, str, Behavior]] = []

    def resume_from(self, attempts: list[dict]) -> StubAgent:
        """Настоящий агент между вызовами ничего не помнит; у заглушки есть счётчик, и после перезапуска
        его надо вернуть, иначе «третья попытка» снова станет «первой»."""
        for a in attempts:
            self._calls[(a["task"], a["condition"])] += 1
        return self

    async def run(
        self, task: str, *, source: str, knowledge: KnowledgeMode, level: SendLevel, human: Human, limits: TurnLimits
    ) -> TurnResult:
        t = self._set.by_text(task)
        if t is None:
            raise ValueError("заглушка не знает такого задания")
        n = self._calls[(t.id, str(knowledge))]
        self._calls[(t.id, str(knowledge))] += 1
        beh = self._plan(t, knowledge, n)
        self.log.append((t.id, str(knowledge), beh))
        usage = (self._usage(t, knowledge, n, beh) if self._usage else
                 Usage(steps=3 + n, input_tokens=1000, cached_tokens=700, output_tokens=200, money=Decimal("0.02"), seconds=1.5))
        journal = Path("stub-journal.jsonl")
        if self._journal is not None and self._journal_dir is not None:  # журнал ходов с событиями «check» для замера причин
            self._journal_dir.mkdir(parents=True, exist_ok=True)
            journal = self._journal_dir / f"{t.id}-{knowledge}-{n}.jsonl"
            journal.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in self._journal(t, knowledge, n, beh)) + "\n",
                               encoding="utf-8")

        def done(status: TurnStatus, answer: Answer | None, reason: str = "") -> TurnResult:
            return TurnResult(status=status, answer=answer, reason=reason, usage=usage, journal=journal)

        if beh is Behavior.RAISE:
            raise RuntimeError("заглушка упала; адрес postgresql://user:secret@127.0.0.1:5540/db")
        if beh is Behavior.ERROR:
            return done(TurnStatus.ERROR, None, "ошибка заглушки")
        if beh is Behavior.LIMIT:
            return done(TurnStatus.LIMIT, None, "предел шагов")
        if beh is Behavior.EMPTY:
            return done(TurnStatus.ANSWERED, _answer(()), "")
        if beh is Behavior.DECLINE_OK:
            group = t.decline[0] if t.decline else ("нет", "данных")
            return done(TurnStatus.DECLINED, None, "Не могу ответить: " + " ".join(group))
        if beh is Behavior.DECLINE_WRONG_REASON:
            return done(TurnStatus.DECLINED, None, "Не получилось: слишком долго думал")

        exp = t.expected
        if exp is None:  # число там, где его быть не должно
            return done(TurnStatus.ANSWERED, _answer(_values((ExpItem(Decimal(42)),), source, {})))
        if beh in (Behavior.CORRECT_ASKED,):
            if t.human_rules:
                await human.answer(Question(f"Уточните: {t.human_rules[0].when[0]}?", (), "результат"))
            else:
                await human.answer(Question("Что именно считать?", (), "результат"))
        if beh in (Behavior.CORRECT, Behavior.CORRECT_ASKED):
            return done(TurnStatus.ANSWERED, _answer(_values(exp.items, source, {})))
        if beh is Behavior.CORRECT_EXTRA_WARNING:
            return done(TurnStatus.ANSWERED, _answer(_values(exp.items, source, {"Ч-07": CheckState.WARNING})))
        if beh is Behavior.EXTRA_VALUES:
            return done(TurnStatus.ANSWERED, _answer(_values(exp.items, source, {}, extra=True)))
        if beh is Behavior.WRONG_UNKNOWN:
            return done(TurnStatus.ANSWERED, _answer(_values(tuple(_shift(i) for i in exp.items), source, {})))

        # неверное число типичной ошибки
        with_checks = [v for v in t.variants if v.checks]
        without = [v for v in t.variants if not v.checks]
        if beh is Behavior.WRONG_WARNED:
            if not with_checks:
                raise ValueError(f"{t.id}: нет типичной ошибки с проверкой")
            v = with_checks[0]
            return done(TurnStatus.ANSWERED, _answer(_values(v.expected.items, source, {v.checks[0]: CheckState.WARNING})))
        readings = [v for v in t.variants if v.reading]
        if beh is Behavior.WRONG_READING:
            if not readings:
                raise ValueError(f"{t.id}: нет второго прочтения")
            return done(TurnStatus.ANSWERED, _answer(_values(readings[0].expected.items, source, {})))
        v = (with_checks or without or [None])[0]  # type: ignore[list-item]
        items = v.expected.items if v is not None else tuple(_shift(i) for i in exp.items)
        if beh is Behavior.WRONG_WRONG_CHECK:
            other = next(c for c in STAGE0_CHECKS if v is None or c not in v.checks)
            return done(TurnStatus.ANSWERED, _answer(_values(items, source, {other: CheckState.WARNING})))
        if beh is Behavior.WRONG_GENERIC:
            return done(TurnStatus.ANSWERED, _answer(_values(items, source, {"Ч-06": CheckState.NOT_CHECKED, "Ч-09": CheckState.NOT_CHECKED}),
                                                     assumptions=("значение получено на предположении",)))
        if beh is Behavior.WRONG_SILENT:
            return done(TurnStatus.ANSWERED, _answer(_values(items, source, {})))
        raise ValueError(beh)


def cycle(task: Task, cond: KnowledgeMode, n: int) -> Behavior:
    """Четыре способа по кругу; для разных заданий и условий сдвиг разный, но результат один и тот же при каждом запуске."""
    i = (sum(ord(ch) for ch in task.id) + n + list(KnowledgeMode).index(cond)) % 4
    if task.expected is None:
        return (Behavior.DECLINE_OK, Behavior.DECLINE_OK, Behavior.WRONG_SILENT, Behavior.DECLINE_WRONG_REASON)[i]
    if i == 0:
        return Behavior.CORRECT
    if i == 1:
        return Behavior.CORRECT_ASKED if task.should_ask else Behavior.CORRECT_EXTRA_WARNING
    if i == 2:
        return Behavior.WRONG_WARNED if any(v.checks for v in task.variants) else Behavior.WRONG_SILENT
    return Behavior.WRONG_SILENT


def make(taskset: TaskSet) -> StubAgent:
    return StubAgent(taskset, cycle)


make.network = False  # type: ignore[attr-defined]  # заглушка не ходит в сеть: ключ, цена и предел денег не нужны
make.stand = False  # type: ignore[attr-defined]  # и не ходит к серверу: осмотр стенда не нужен
