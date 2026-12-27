"""Счётчик обращений к источнику для технического журнала: сколько запросов и сколько времени. Ни текстов, ни значений здесь нет."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(slots=True)
class Counter:
    queries: int = 0
    seconds: float = 0.0


_CURRENT: ContextVar[Counter | None] = ContextVar("source_counter", default=None)


def scope() -> Counter:
    """Новый счётчик для текущей команды или задания (контекст у каждой команды свой)."""
    c = Counter()
    _CURRENT.set(c)
    return c


def note(seconds: float) -> None:
    c = _CURRENT.get()
    if c is not None:
        c.queries += 1
        c.seconds += max(0.0, seconds)
