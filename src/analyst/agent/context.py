"""Сборка контекста одной функцией (ТЗ 3.4, Х-2, Х-3).

Порядок постоянный:
  system = указания агента + указания проекта + источник + карта таблиц + правила знаний (слои 1-4), не меняется за ход;
  messages = разговор (слой 5): только дописывается. Дата и пределы названы в первом сообщении; дальше добавляются
  только замечания проверки и сообщение об остатке пределов у границы. Ничего в прошлом не меняется:
  от этого зависят и кеш, и размышления модели (их подпись привязана к началу запроса).
"""

from __future__ import annotations

from analyst.agent.words import W

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from analyst.agent.tools import frame_text
from analyst.contracts import (
    Fact,
    FactKind,
    FactStatus,
    KnowledgeMode,
    SendLevel,
    Table,
    TurnLimits,
    Usage,
)

PROMPT_PATH = Path(__file__).parent / "prompts" / "system.md"
SCHEMA_CHAR_BUDGET = 60_000  # схема целиком, пока помещается; иначе карта (ТЗ: четверть окна)
LOW_REMAINING = Decimal("0.2")

def _level_name(level: SendLevel) -> str:
    return {SendLevel.SCHEMA: W("con_0"), SendLevel.AGGREGATES: W("con_1"), SendLevel.ROWS: W("con_2")}[level]


def load_instructions(lang: str = "ru") -> str:
    """Указания агента на языке хода: русский файл прежний, английский рядом с ним (system.en.md)."""
    path = PROMPT_PATH.with_name("system.en.md") if lang == "en" else PROMPT_PATH
    return path.read_text(encoding="utf-8")


def instructions_version() -> str:
    first = load_instructions().splitlines()[0]
    digest = hashlib.sha256(load_instructions().encode("utf-8")).hexdigest()[:12]
    return f"{first.strip('# ').strip()} / {digest}"


@dataclass(frozen=True)
class ContextInputs:
    """Всё, что меняется редко: на весь ход одно и то же."""

    instructions: str
    project_notes: str
    source: str
    mode: KnowledgeMode
    level: SendLevel
    tables: tuple[Table, ...]
    facts: tuple[Fact, ...]
    task: str
    questions: tuple[str, ...] = ()  # вопросы человеку без ответа: для модели это «неизвестно»
    dialect: str = "PostgreSQL"  # язык запросов источника: у файлов проекта DuckDB
    lang: str = "ru"  # язык всего, что программа пишет модели


@dataclass(frozen=True)
class BuiltContext:
    system: str
    messages: tuple[Mapping[str, Any], ...]
    fingerprint: str  # отпечаток системы и разговора


def _is_described(table: Table, facts: Sequence[Fact]) -> bool:
    """Описана ли таблица по смыслу: комментарий базы или описание с назначением. «Строк: N» от программы описанием не считается."""
    return bool(table.comment) or any(
        f.table == table.name and f.kind is FactKind.TABLE and f.data.get("purpose") for f in facts
    )


FACT_TEXT_LIMIT = 240
_KIND_ORDER = {k: i for i, k in enumerate(
    (FactKind.TABLE, FactKind.GRAIN, FactKind.KEY, FactKind.DATE, FactKind.RELATION, FactKind.CODE,
     FactKind.UNIT, FactKind.MEASURE, FactKind.RULE)
)}


def _is_rowcount(f: Fact) -> bool:
    """Знание «Строк: N» программы: его число стоит в заголовке таблицы, отдельной строкой оно не нужно."""
    return f.kind is FactKind.TABLE and not f.data.get("purpose") and f.text.startswith(("Строк", "Rows"))


def _rowcount_fact(table: str, facts: Sequence[Fact]) -> Fact | None:
    return next((f for f in facts if f.table == table and _is_rowcount(f) and f.status is not FactStatus.REJECTED), None)


def _fact_lines(table: str, facts: Sequence[Fact]) -> list[str]:
    own = [f for f in facts if f.table == table and f.status is not FactStatus.REJECTED and not _is_rowcount(f)]
    own.sort(key=lambda f: (_KIND_ORDER.get(f.kind, 99), f.id))
    return [f"  - {f.id} [{f.status.value}] {f.text[:FACT_TEXT_LIMIT]}" for f in own]


def _rows(t: Table, show: bool, facts: Sequence[Fact] = ()) -> str:
    if not show or t.rows_estimate is None:
        return ""
    fact = _rowcount_fact(t.name, facts)
    return W("con_15", e0=t.rows_estimate) + (f", {fact.id}" if fact else "") + ")"


def _render_map(inputs: ContextInputs) -> str:
    """Схема и знания в начале хода (ТЗ 3.4): схема целиком, если помещается; иначе карта.

    Условие none: имена таблиц и колонок и типы. Auto и confirmed: ещё число строк, комментарии, знания о таблице
    с номером и статусом и вопросы человеку без ответа. Уровень 1: только имена и типы.
    """
    tables = sorted(inputs.tables, key=lambda t: t.name)
    knowing = inputs.mode is not KnowledgeMode.NONE and inputs.level is not SendLevel.SCHEMA
    comments = inputs.level is not SendLevel.SCHEMA
    undescribed = sum(1 for t in tables if not _is_described(t, inputs.facts if knowing else ()))
    lines = [W("con_5", e0=len(tables), e1=undescribed)]
    full: list[str] = []
    for t in tables:
        head = f"{t.name}{_rows(t, knowing, inputs.facts)}: " + ", ".join(f"{c.name} {c.type}" for c in t.columns)
        if comments and t.comment:
            head += f" — {t.comment}"
        full.append(head)
        if knowing:
            full.extend(_fact_lines(t.name, inputs.facts))
    questions = []
    if knowing and inputs.questions:
        questions = [W("con_16"), *[f"  ? {q}" for q in inputs.questions]]
    if sum(len(x) + 1 for x in full) <= SCHEMA_CHAR_BUDGET:
        lines.append(W("con_21") + (W("con_25") if knowing else ":"))
        lines.extend(full)
    else:
        lines.append(
            W("con_17")
        )
        # Карта едет в каждый ход и у большого хранилища дороже всего остального: пустые пометки не пишутся, а таблицы, которые всё равно
        # нельзя прочитать, названы одними именами. Описание и поиск находят и их.
        closed = [t for t in tables if not t.readable]
        for t in tables:
            if not t.readable:
                continue
            n_facts = sum(1 for f in inputs.facts if f.table == t.name and not _is_rowcount(f)) if knowing else 0
            extra = W("con_22", e0=n_facts) if n_facts else ""
            note = f" — {t.comment[:80]}" if comments and t.comment else ""
            lines.append(W("con_23", e0=t.name, e1=_rows(t, knowing, inputs.facts), e2=len(t.columns), e3=extra, e4=note))
        if closed:
            lines.append(W("con_26", e0=len(closed)))
            by_schema: dict[str, list[str]] = {}
            for t in closed:
                schema, _, name = t.name.rpartition(".")
                by_schema.setdefault(schema, []).append(name)
            lines.extend(f"{schema or '—'}: {', '.join(names)}" for schema, names in sorted(by_schema.items()))
    lines.extend(questions)
    return "\n".join(lines)


def _render_rules(inputs: ContextInputs) -> str:
    rules = sorted(
        (f for f in inputs.facts if f.status is FactStatus.CONFIRMED and f.kind is FactKind.RULE),
        key=lambda f: f.id,
    )
    if not rules:
        return W("con_6")
    return W("con_7") + "\n".join(f"{f.id} [{f.table}]: {f.text}" for f in rules)


def schema_text(inputs: ContextInputs) -> str:
    """Всё, что запрос к модели говорит об источнике, кроме указаний программы: источник, указания проекта, карта таблиц и правила."""
    parts = [
        W("con_8"),
        W("con_9", e0=inputs.source, e1=inputs.dialect, e2=_level_name(inputs.level), e3=inputs.mode.value),
    ]
    if inputs.level is SendLevel.SCHEMA:
        parts.append(
            W("con_18")
        )
    if inputs.project_notes.strip() and inputs.level is not SendLevel.SCHEMA:
        parts += ["", W("con_19"), frame_text(inputs.project_notes.strip())]
    rules = "" if inputs.level is SendLevel.SCHEMA else "\n\n" + _render_rules(inputs)  # правила содержат значения: на уровне 1 их нет
    parts += [
        "",
        W("con_20") + ("" if inputs.level is SendLevel.SCHEMA else W("con_24")),
        frame_text(_render_map(inputs) + rules),
    ]
    return "\n".join(parts)


def build_system(inputs: ContextInputs) -> str:
    return inputs.instructions.rstrip() + "\n\n" + schema_text(inputs)


NOTICE_LEVELS = (Decimal("0.2"), Decimal("0.1"))


def opening_message(task: str, today: date, limits: TurnLimits) -> dict[str, Any]:
    """Первое сообщение хода. Дата и пределы названы здесь один раз; дальше история только дописывается."""
    text = (
        W("con_3", e0=task, e1=today.isoformat(), e2=limits.steps, e3=limits.tokens, e4=limits.money, e5=limits.seconds)
    )
    return {"role": "user", "content": text}


def limit_notice(limits: TurnLimits, used: Usage, issued: int, rules: int = 2) -> tuple[str, int]:
    """Сообщение об остатке пределов у границы (20 % и 10 %). Каждое выдаётся один раз и остаётся в истории.

    Возвращает (текст или пустая строка, сколько уровней уже выдано).
    """
    # Правила 2: токены хода — только новые (вход без кэша плюс выход); старые записи считали весь вход.
    tokens_used = used.input_tokens + used.output_tokens if rules < 2 else max(used.input_tokens - used.cached_tokens, 0) + used.output_tokens
    left = {
        W("con_10"): (limits.steps - used.steps, limits.steps),
        W("con_11"): (limits.tokens - tokens_used, limits.tokens),
        W("con_12"): (limits.money - used.money, limits.money),
        W("con_13"): (round(limits.seconds - used.seconds), limits.seconds),
    }
    worst = min(
        (Decimal(str(max(rest, 0))) / Decimal(str(total)) for rest, total in left.values() if Decimal(str(total)) > 0),
        default=Decimal(1),
    )
    level = sum(1 for threshold in NOTICE_LEVELS if worst <= threshold)
    if level <= issued:
        return "", issued
    remaining = "; ".join(f"{name} {max(rest, 0)}" for name, (rest, _) in left.items())
    text = (
        W("con_4", e0=remaining)
    )
    return text, level


def fingerprint(system: str, history: Sequence[Mapping[str, Any]]) -> str:
    blob = json.dumps([system, list(history)], ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def initial_history(task: str, today: date, limits: TurnLimits) -> list[dict[str, Any]]:
    return [opening_message(task, today, limits)]


def build_context(inputs: ContextInputs, history: Sequence[Mapping[str, Any]]) -> BuiltContext:
    """Единственное место, где собирается контекст для модели. История только дописывается."""
    system = build_system(inputs)
    return BuiltContext(system, tuple(history), fingerprint(system, history))
