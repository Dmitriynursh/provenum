"""Граница выбранных таблиц (0.3.0, раздел 2): держит её код, а не просьба в тексте задания.

Человек выбрал для вопроса таблицы. Любое обращение к другой таблице (описание, профиль, запрос — через псевдоним, CTE,
подзапрос, кавычки, регистр) сначала спрашивает человека. Ответ помнится до конца хода: о той же таблице второй раз не спрашиваем.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from analyst.contracts import Question

ALLOW = "allow"  # «Разрешить»: эта таблица
ALL = "all"  # «Разрешить любые до конца вопроса»
ONLY = "only"  # «Только выбранные»

# (выбор, вопрос, ответ человека): вопрос и ответ попадают в журнал хода
Reply = tuple[str, Question | None, str]
Ask = Callable[[str], Awaitable[Reply]]


class TableScope:
    def __init__(self, selected: Iterable[str], ask: Ask) -> None:
        self.names = tuple(dict.fromkeys(selected))
        self.selected = frozenset(n.lower() for n in self.names)
        self._ask = ask
        self._approved: set[str] = set()
        self._denied: set[str] = set()
        self._all = False
        self._only = False
        self._events: list[tuple[str, dict[str, Any]]] = []

    def is_selected(self, name: str) -> bool:
        return name.lower() in self.selected

    def allows(self, name: str) -> bool:
        return self._all or name.lower() in self.selected or name.lower() in self._approved

    def drain_events(self) -> tuple[tuple[str, dict[str, Any]], ...]:
        out, self._events = tuple(self._events), []
        return out

    async def gate(self, names: Iterable[str]) -> list[str]:
        """Таблицы, к которым обращаться нельзя (человек отказал или уже отказывал). Пусто — можно."""
        denied: list[str] = []
        for name in sorted({n for n in names if not self.allows(n)}):
            low = name.lower()
            if self._all:
                break
            if self._only or low in self._denied:
                denied.append(name)
                continue
            try:
                choice, question, reply = await self._ask(name)
            except Exception:  # noqa: BLE001 - ответа нет по любой причине: без разрешения нельзя
                choice, question, reply = ONLY, None, ""
            if question is not None:
                self._events.append(("question", {"text": question.text, "options": list(question.options), "affects": question.affects}))
                self._events.append(("answer", {"text": reply}))
            if choice == ALL:
                self._all = True
            elif choice == ALLOW:
                self._approved.add(low)
            else:
                self._denied.add(low)
                self._only = self._only or choice == ONLY
                denied.append(name)
        return [] if self._all else denied
