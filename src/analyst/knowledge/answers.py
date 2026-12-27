"""Ответы человека на вопросы программы: варианты, их действие на знания, постоянные номера.

Вариант ответа — ``Opt``: постоянный ``id`` (не текст и не номер по порядку), подпись из каталога текстов и список действий
над знаниями (``effects``). Действия записываются вместе с вопросом (``questions.json``); когда человек отвечает,
``KnowledgeStore.answer`` копирует действия выбранного варианта в ``answers.json`` и применяет их поверх найденного
с статусом «подтвердил человек» и отпечатком таблицы. После повторного изучения ответ остаётся (номера знаний постоянные);
если таблица изменилась, действия получают статус «устарело», а вопрос задаётся снова с пояснением.

Вариант без действий не предлагается. Исключение — «другое»: принимает текст, хранится заметкой для агента и на проверки не влияет.

Виды действий (``op``):
``confirm``  — знание подтверждено человеком;
``edit``     — поправить поля ``data`` (слиянием), текст и признак ``affects_numbers``, статус «подтверждено»;
``reject``   — знание отклонено;
``add``      — новое знание (``table``, ``kind``, ``data``, ``text``, ``status`` confirmed/rejected), номер задан явно.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from analyst.contracts import FactKind
from analyst.knowledge.model import fact_id
from analyst.text import M

OTHER = "other"


@dataclass(frozen=True, slots=True)
class Opt:
    id: str
    label: str  # M из каталога (или готовая строка: имя колонки, таблицы)
    effects: tuple[dict[str, Any], ...] = ()
    free_text: bool = False
    decision: str | None = None  # одно предложение о решении («amount складывается по всем валютам без пересчёта, так решили вы»)


def other() -> Opt:
    """«Другое»: человек пишет текст, он уходит агенту заметкой; на проверки не влияет (так и подписано)."""
    return Opt(OTHER, M("opt_other_note"), (), True)


def question_id(kind: str, subject: str) -> str:
    """Номер вопроса — из вида и объекта (таблица, колонка), а не из текста: смена формулировки или языка ответов не теряет."""
    return "q-" + hashlib.sha1(f"{kind}|{subject.lower()}".encode()).hexdigest()[:8]  # noqa: S324 - не для защиты


def _msg(v: Any) -> Any:
    return v.to_json() if isinstance(v, M) else v


def confirm(fid: str, text: str | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {"op": "confirm", "fact": fid}
    if text is not None:
        d["text"] = _msg(text)
    return d


def reject(fid: str, text: str | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {"op": "reject", "fact": fid}
    if text is not None:
        d["text"] = _msg(text)
    return d


def edit(fid: str, data: dict[str, Any] | None = None, text: str | None = None, affects: bool | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {"op": "edit", "fact": fid, "data": data or {}}
    if text is not None:
        d["text"] = _msg(text)
    if affects is not None:
        d["affects_numbers"] = affects
    return d


def add(
    table: str, kind: FactKind, key: list[str], data: dict[str, Any], text: str, *, affects: bool = False, rejected: bool = False
) -> dict[str, Any]:
    return {
        "op": "add",
        "fact": fact_id(table, kind, key),
        "table": table,
        "kind": kind.value,
        "data": data,
        "text": _msg(text),
        "affects_numbers": affects,
        "status": "rejected" if rejected else "confirmed",
    }
