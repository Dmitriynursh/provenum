"""Описания таблиц с помощью модели: `python -m analyst describe --source имя`.

Модель получает схему, знания программы и то, что разрешено уровнем отправки (на уровне 2 — те же знания, что и агент в ходе,
без строк базы). Всё, что она предлагает, записывается только через `KnowledgeStore.add_assumed`, статус всегда «предположение»
и обязательно с основанием. Нет основания (`basis` и ссылки `refs`, которые существуют) — не записывается.

Большая база идёт частями; число вызовов и деньги ограничены, цена видна после каждого вызова.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from analyst.agent.journal import Journal
from analyst.agent.policy import ensure_describe_level
from analyst.agent.tools import frame_text
from analyst.contracts import (
    Fact,
    FactKind,
    FactStatus,
    KnowledgeMode,
    ModelGateway,
    SendLevel,
    Table,
    Usage,
)
from analyst.knowledge import KnowledgeStore

PROMPT = Path(__file__).parent / "agent" / "prompts" / "describe.md"
_FENCE = re.compile(r"^```[A-Za-z]*\s*\n(.*?)\n?```\s*$", re.DOTALL)


@dataclass(frozen=True)
class DescribeLimits:
    max_calls: int = 20
    money: Decimal = Decimal("0.5")
    batch_chars: int = 24_000


@dataclass
class DescribeReport:
    calls: int = 0
    usage: Usage = field(default_factory=Usage)
    added: list[str] = field(default_factory=list)  # номера записанных знаний
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (что, почему)
    left: list[str] = field(default_factory=list)  # таблицы, до которых не дошли
    stopped: str = ""


def _facts_for(table: str, facts: Sequence[Fact]) -> list[dict[str, Any]]:
    return [
        {"id": f.id, "kind": f.kind.value, "status": f.status.value, "text": f.text, "data": dict(f.data)}
        for f in sorted(facts, key=lambda f: (f.kind.value, f.id))
        if f.table == table and f.status is not FactStatus.REJECTED
    ]


def _table_json(t: Table, facts: Sequence[Fact], with_facts: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"table": t.name, "columns": [{"name": c.name, "type": c.type} for c in t.columns]}
    if t.comment:
        out["comment"] = t.comment
    if with_facts:
        out["facts"] = _facts_for(t.name, facts)
    return out


def batches(tables: Sequence[dict[str, Any]], limit: int) -> list[list[dict[str, Any]]]:
    """Таблицы частями: одна часть не длиннее limit знаков (одна большая таблица идёт одна)."""
    out: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    size = 0
    for t in tables:
        n = len(json.dumps(t, ensure_ascii=False))
        if cur and size + n > limit:
            out.append(cur)
            cur, size = [], 0
        cur.append(t)
        size += n
    if cur:
        out.append(cur)
    return out


def _parse(text: str) -> list[dict[str, Any]]:
    body = text.strip()
    m = _FENCE.match(body)
    if m:
        body = m.group(1).strip()
    raw = json.loads(body)
    items = raw.get("proposals") if isinstance(raw, dict) else None
    if not isinstance(items, list):
        raise ValueError("нужен объект с полем proposals")
    return [i for i in items if isinstance(i, dict)]


def _refs_ok(refs: Any, known_facts: set[str], known_columns: set[str]) -> str:
    if not isinstance(refs, list) or not refs or not all(isinstance(r, str) and r.strip() for r in refs):
        return "нет ссылок на основание (refs)"
    bad = [r for r in refs if r not in known_facts and r.lower() not in known_columns]
    return f"ссылки не найдены в присланном: {', '.join(bad)}" if bad else ""


async def describe_project(
    store: KnowledgeStore,
    gateway: ModelGateway,
    *,
    level: SendLevel,
    journal: Journal,
    limits: DescribeLimits = DescribeLimits(),
    progress: Callable[[str], None] = print,
    model_name: str = "",
) -> DescribeReport:
    """Описывает все таблицы проекта частями. Записывает только через `store.add_assumed`."""
    ensure_describe_level(level)
    show_facts = level is not SendLevel.SCHEMA
    view = store if show_facts else KnowledgeStore(store.root, KnowledgeMode.NONE)
    facts = view.facts()
    tables = sorted(view.tables(), key=lambda t: t.name)
    system = PROMPT.read_text(encoding="utf-8")
    report = DescribeReport()
    columns = {f"{t.name}.{c.name}".lower() for t in tables for c in t.columns}
    known_facts = {f.id for f in facts}
    parts = batches([_table_json(t, facts, show_facts) for t in tables], limits.batch_chars)
    journal.append("describe.start", tables=len(tables), parts=len(parts), level=int(level), limits={"calls": limits.max_calls, "money": str(limits.money)})
    for i, part in enumerate(parts):
        names = [t["table"] for t in part]
        if report.calls >= limits.max_calls:
            report.stopped = f"предел числа вызовов ({limits.max_calls})"
        elif report.usage.money >= limits.money:
            report.stopped = f"предел денег (${limits.money})"
        if report.stopped:
            report.left += names
            continue
        content = (
            f"Часть {i + 1} из {len(parts)}. Таблицы:\n" + frame_text(json.dumps(part, ensure_ascii=False, indent=1))
        )
        reply = await gateway.complete(system, [{"role": "user", "content": content}], [])
        report.calls += 1
        u = report.usage
        report.usage = Usage(
            steps=report.calls,
            input_tokens=u.input_tokens + reply.usage.input_tokens,
            cached_tokens=u.cached_tokens + reply.usage.cached_tokens,
            output_tokens=u.output_tokens + reply.usage.output_tokens,
            money=u.money + reply.usage.money,
        )
        journal.append("describe.response", part=i + 1, tables=names, text=reply.text, usage={"money": str(reply.usage.money)})
        progress(
            f"Часть {i + 1}/{len(parts)}: {len(names)} таблиц, токенов {reply.usage.input_tokens}+{reply.usage.output_tokens}, "
            f"всего вызовов {report.calls}, ${report.usage.money:.4f}"
        )
        try:
            proposals = _parse(reply.text)
        except (ValueError, json.JSONDecodeError) as exc:
            report.skipped.append((f"часть {i + 1}", f"ответ не разобран ({exc})"))
            continue
        for p in proposals:
            _apply(store, p, set(names), known_facts, columns, report, journal, model_name)
    return report


def _apply(
    store: KnowledgeStore,
    p: dict[str, Any],
    allowed_tables: set[str],
    known_facts: set[str],
    columns: set[str],
    report: DescribeReport,
    journal: Journal,
    model_name: str,
) -> None:
    label = f"{p.get('table', '?')}:{p.get('kind', '?')}"
    table = p.get("table")
    if table not in allowed_tables:
        report.skipped.append((label, "таблицы нет в этой части"))
        return
    try:
        kind = FactKind(str(p.get("kind")))
    except ValueError:
        report.skipped.append((label, "неизвестный вид знания"))
        return
    text, data, basis = p.get("text"), p.get("data"), p.get("basis")
    if not isinstance(text, str) or not text.strip() or not isinstance(data, dict):
        report.skipped.append((label, "нет текста или data"))
        return
    if not isinstance(basis, str) or not basis.strip():
        report.skipped.append((label, "нет основания (basis)"))
        return
    why = _refs_ok(p.get("refs"), known_facts, columns)
    if why:
        report.skipped.append((label, why))
        return
    evidence = ({"by": "ai", "basis": basis.strip(), "refs": list(p["refs"]), "model": model_name, "at": datetime.now(timezone.utc).isoformat()},)
    before = {f.id for f in store.facts()}
    try:
        fact = store.add_assumed(
            table, kind, text.strip(), data, affects_numbers=bool(p.get("affects_numbers", False)), evidence=evidence
        )
    except ValueError as exc:
        report.skipped.append((label, f"хранилище не приняло: {exc}"))
        return
    if fact.id in before:
        # тот же номер уже занят (найденным программой или прошлым описанием): новое описание не записано
        report.skipped.append((label, f"уже есть знание {fact.id} ({fact.status.value}); описание не записано"))
        return
    report.added.append(fact.id)
    journal.append("describe.added", fact=fact.id, table=table, fact_kind=kind.value)
