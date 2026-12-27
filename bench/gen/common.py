from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

CENT = Decimal("0.01")
# «Сегодня» для замера: данных позже этой даты в базах нет (последний день данных — накануне).
TODAY = date(2026, 1, 1)
LAST_DATA_DAY = date(2025, 12, 31)


def money(x: Decimal | float | int) -> Decimal:
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


def month_start(year: int, month: int) -> date:
    return date(year, month, 1)


def days_in_month(year: int, month: int) -> int:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return (nxt - date(year, month, 1)).days


def add_days(d: date, n: int) -> date:
    return d + timedelta(days=n)


@dataclass
class TableData:
    name: str
    columns: tuple[str, ...]
    rows: list[tuple[Any, ...]]


@dataclass
class Dataset:
    """Всё, что нужно, чтобы создать базу: DDL, строки, довески (комментарии, индексы)."""

    database: str
    seed: int
    ddl: str
    tables: list[TableData] = field(default_factory=list)
    post_sql: list[str] = field(default_factory=list)

    def digest(self) -> str:
        """Отпечаток данных. Совпадает у двух запусков с одним зерном — это и проверяют тесты."""
        h = hashlib.sha256()
        h.update(self.database.encode())
        h.update(str(self.seed).encode())
        h.update(self.ddl.encode())
        for t in self.tables:
            h.update(t.name.encode())
            h.update(",".join(t.columns).encode())
            for row in t.rows:
                h.update(repr(row).encode())
        for s in self.post_sql:
            h.update(s.encode())
        return h.hexdigest()[:32]

    def table(self, name: str) -> TableData:
        for t in self.tables:
            if t.name == name:
                return t
        raise KeyError(name)


def weighted_cum(weights: Sequence[float]) -> list[float]:
    total = 0.0
    out = []
    for w in weights:
        total += w
        out.append(total)
    return out
