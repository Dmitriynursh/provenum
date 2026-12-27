"""Журнал хода (ТЗ 4.8): только дозапись, одна запись на строку JSON."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

JOURNAL_VERSION = 1
_RESERVED = frozenset({"n", "t", "turn", "kind", "v"})


def _default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, set | frozenset):
        return sorted(value, key=str)
    if isinstance(value, tuple):
        return list(value)
    raise TypeError(f"не записывается в журнал: {type(value).__name__}")


def dumps(record: Any) -> str:
    return json.dumps(record, ensure_ascii=False, default=_default, separators=(",", ":"))


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Journal:
    """Журнал в файле. Записи не меняются и не удаляются; есть только `append`."""

    def __init__(
        self,
        path: Path,
        turn_id: str,
        clock: Callable[[], datetime] = utc_now,
        observer: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.path = path
        self.turn_id = turn_id
        self._clock = clock
        self._observer = observer  # смотрит записи по мере появления (терминал); изменить журнал не может
        path.parent.mkdir(parents=True, exist_ok=True)
        # Продолжение после сбоя: нумерация идёт с последней целой записи.
        self._seq = len(read_journal(path)) if path.exists() else 0

    def append(self, kind: str, **data: Any) -> int:
        clash = _RESERVED & data.keys()
        if clash:
            raise ValueError(f"поля журнала заняты: {sorted(clash)}")
        self._seq += 1
        record = {
            "n": self._seq,
            "t": self._clock().isoformat(),
            "turn": self.turn_id,
            "kind": kind,
            "v": JOURNAL_VERSION,
            **data,
        }
        line = dumps(record) + "\n"
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)
            handle.flush()
        if self._observer is not None:
            try:
                self._observer(json.loads(line))
            except Exception:  # noqa: BLE001 - вывод на экран не должен ломать ход
                pass
        return self._seq


class MemoryJournal:
    """Тот же вид записей в памяти: для воспроизведения, файл не трогается."""

    def __init__(self, turn_id: str = "replay") -> None:
        self.turn_id = turn_id
        self.records: list[dict[str, Any]] = []

    def append(self, kind: str, **data: Any) -> int:
        clash = _RESERVED & data.keys()
        if clash:
            raise ValueError(f"поля журнала заняты: {sorted(clash)}")
        record = {"n": len(self.records) + 1, "kind": kind, **data}
        self.records.append(json.loads(dumps(record)))
        return len(self.records)


def read_journal(path: Path) -> list[dict[str, Any]]:
    """Читает журнал. Оборванная последняя строка (сбой при записи) отбрасывается."""
    text = path.read_text(encoding="utf-8")
    lines = text.split("\n")
    records: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            if index >= len(lines) - 2:  # последняя строка, возможно без перевода строки
                break
            raise ValueError(f"журнал повреждён: строка {index + 1}") from None
        if record.get("n") != len(records) + 1:
            raise ValueError(f"журнал нарушен: ожидалась запись {len(records) + 1}, а {record.get('n')}")
        records.append(record)
    return records
