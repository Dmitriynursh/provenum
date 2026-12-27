"""SQLite: запомненные ответы по opId (`%APPDATA%\\Provenum\\ops.db`) и журнал проекта (`.local/journal.db`, 4.8: только добавление)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

JOURNAL_VERSION = 1
OPS_KEEP = 20_000


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=30)
    con.execute("pragma journal_mode=wal")
    con.execute("pragma synchronous=full")
    return con


class OpStore:
    """Одна строка на команду: запись не переписывается, старые строки отрезаются по числу."""

    def __init__(self, path: Path) -> None:
        self._con = _connect(path)
        self._lock = threading.Lock()
        self._con.execute("create table if not exists ops (op_id text primary key, method text not null, response text not null, at text not null)")
        self._count = self._con.execute("select count(*) from ops").fetchone()[0]

    def get(self, op_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._con.execute("select method, response from ops where op_id = ?", (op_id,)).fetchone()
        return {"method": row[0], "response": json.loads(row[1])} if row else None

    def put(self, op_id: str, method: str, response: dict[str, Any]) -> None:
        with self._lock:
            self._con.execute(
                "insert or ignore into ops (op_id, method, response, at) values (?, ?, ?, ?)",
                (op_id, method, json.dumps(response, ensure_ascii=False), datetime.now(timezone.utc).isoformat()),
            )
            self._count += 1
            if self._count > OPS_KEEP + 500:
                self._con.execute("delete from ops where rowid in (select rowid from ops order by rowid limit ?)", (self._count - OPS_KEEP,))
                self._count = OPS_KEEP

    def close(self) -> None:
        self._con.close()


class JournalDb:
    """Журнал проекта. Записи не меняются (триггеры), удаляются только ходы целиком."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._con = _connect(path)
        self._lock = threading.Lock()
        c = self._con
        c.execute(
            "create table if not exists records (n integer primary key autoincrement, turn text not null, at text not null, "
            "kind text not null, v integer not null, data text not null)"
        )
        c.execute("create index if not exists records_turn on records (turn, n)")
        c.execute("create table if not exists control (k text primary key, v text)")
        c.execute("create trigger if not exists records_no_update before update on records begin select raise(abort, 'the journal is append-only'); end")
        c.execute(
            "create trigger if not exists records_no_delete before delete on records "
            "when not exists (select 1 from control where k = 'delete_turn' and v = old.turn) "
            "begin select raise(abort, 'a turn is deleted whole, by command'); end"
        )

    def append(self, turn: str, kind: str, data: dict[str, Any], at: str) -> int:
        with self._lock:
            cur = self._con.execute(
                "insert into records (turn, at, kind, v, data) values (?, ?, ?, ?, ?)",
                (turn, at, kind, JOURNAL_VERSION, json.dumps(data, ensure_ascii=False, default=str)),
            )
            return int(cur.lastrowid or 0)

    def records(self, turn: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._con.execute("select n, at, kind, v, data from records where turn = ? order by n", (turn,)).fetchall()
        out = []
        for i, (n, at, kind, v, data) in enumerate(rows, 1):
            out.append({"n": i, "t": at, "turn": turn, "kind": kind, "v": v, **json.loads(data)})
        return out

    def turns(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._con.execute("select turn from records group by turn order by min(n)").fetchall()]

    def unfinished(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._con.execute(
                "select turn from records group by turn having sum(kind in ('turn.start', 'service.turn')) > 0 and sum(kind = 'turn.end') = 0 order by min(n)"
            ).fetchall()]

    def delete_turn(self, turn: str) -> int:
        """Единственный способ удалить: ход целиком (по сроку или по команде человека)."""
        with self._lock:
            self._con.execute("insert or replace into control (k, v) values ('delete_turn', ?)", (turn,))
            try:
                cur = self._con.execute("delete from records where turn = ?", (turn,))
                return cur.rowcount
            finally:
                self._con.execute("delete from control where k = 'delete_turn'")

    def close(self) -> None:
        self._con.close()


class TurnJournal:
    """Журнал одного хода для агента (тот же `append`, что у JSONL-журнала этапа 0)."""

    def __init__(self, db: JournalDb, turn_id: str, clock: Callable[[], datetime], observer: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._db = db
        self.turn_id = turn_id
        self.path = db.path
        self._clock = clock
        self._observer = observer

    def append(self, kind: str, **data: Any) -> int:
        reserved = {"n", "t", "turn", "kind", "v"} & data.keys()
        if reserved:
            raise ValueError(f"journal fields are reserved: {sorted(reserved)}")
        at = self._clock().astimezone(timezone.utc).isoformat()
        n = self._db.append(self.turn_id, kind, data, at)
        if self._observer is not None:
            try:
                self._observer({"n": n, "t": at, "turn": self.turn_id, "kind": kind, "v": JOURNAL_VERSION, **json.loads(json.dumps(data, default=str))})
            except Exception:  # noqa: BLE001 - вывод не должен ломать ход
                pass
        return n
