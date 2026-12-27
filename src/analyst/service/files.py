"""Файлы проекта: запись всех изменений одной транзакцией, история «было -> стало» для отмены и повтора, восстановление.

Порядок записи изменения: сначала `.local/pending.json` (всё, что будет записано, и новое состояние истории), потом файлы,
потом история, потом pending удаляется. Процесс сняли посреди записи — при следующем открытии проекта pending
дописывается до конца (повторять безопасно: в нём конечные состояния, а не приращения).

Всё, что хранится в проекте, читается и пишется только здесь (кроме папки знаний ядра и результатов в `.local/`).
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

LOCAL = ".local"
HISTORY_KEEP = 200


# Сборка из нескольких изменений в одно (одна отмена убирает всё): внутри `batch` записи копятся в памяти, чтения их видят, на выходе — одна запись.
_BATCH: contextvars.ContextVar[tuple[str, dict[str, str | None]] | None] = contextvars.ContextVar("files_batch", default=None)


@contextlib.contextmanager
def batch(root: Path, label: str, at: str) -> Iterator[None]:
    key = os.path.normcase(os.path.abspath(root))
    outer = _BATCH.get()
    if outer is not None:
        if outer[0] != key:
            raise RuntimeError("batch inside batch of another project")
        yield  # сборка внутри сборки того же проекта — часть внешней: одна запись, одна отмена
        return
    pending: dict[str, str | None] = {}
    token = _BATCH.set((key, pending))
    try:
        yield
    except BaseException:
        _BATCH.reset(token)
        raise
    _BATCH.reset(token)
    ProjectFiles(root).apply(pending, label, at)


@contextlib.contextmanager
def savepoint() -> Iterator[None]:
    """Внутри `batch`: неудачная часть не оставляет следов, остальное накопленное цело."""
    cur = _BATCH.get()
    if cur is None:
        raise RuntimeError("savepoint outside batch")
    keep = dict(cur[1])
    try:
        yield
    except BaseException:
        cur[1].clear()
        cur[1].update(keep)
        raise


def crash(stage: str) -> None:
    """Только для тестов службы: процесс «снимается» на выбранном этапе записи."""
    if os.environ.get("PROVENUM_CRASH") == stage:
        os._exit(137)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_json_atomic(path: Path, data: Any) -> None:
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=1))


CACHE_FROM = 1024 * 1024
_DIGESTS: dict[tuple[str, int, int], bytes] = {}


def _file_digest(p: Path) -> bytes:
    """Хеш содержимого файла (концы строк приведены к одному виду).

    Запросы, знания и указания (всё до CACHE_FROM байт) читаются каждый раз: на отпечатке держится доверие к проекту, а время и размер
    можно сохранить при подмене (архив, синхронизация). Без чтения заново обходятся только большие файлы с данными.
    """
    st = p.stat()
    if st.st_size < CACHE_FROM:
        return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).digest()
    key = (str(p), st.st_mtime_ns, st.st_size)
    got = _DIGESTS.get(key)
    if got is None:
        if len(_DIGESTS) > 20000:
            _DIGESTS.clear()
        got = hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).digest()
        _DIGESTS[key] = got
    return got


class ProjectFiles:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._root_real = Path(os.path.realpath(self.root))
        self.local = self.root / LOCAL
        self._hist = self.local / "history"
        self._pending = self.local / "pending.json"

    # --- чтение ------------------------------------------------------------------------------------

    def path(self, rel: str) -> Path:
        """Путь внутри проекта. Обычный путь проверяется без обращения к диску (realpath на Windows дорог); если по дороге есть ссылка
        или соединение каталогов, путь разрешается полностью и проверяется, что он не вышел из проекта."""
        root = self._root_real
        p = root / rel
        norm = Path(os.path.normpath(p))
        if root not in (norm, *norm.parents):
            raise ValueError("path outside the project")
        cur = root
        for part in norm.relative_to(root).parts:
            cur = cur / part
            if os.path.islink(cur) or os.path.isjunction(cur):
                real = norm.resolve()
                if root not in (real, *real.parents):
                    raise ValueError("path outside the project")
                return real
        return norm

    def _overlay(self) -> dict[str, str | None] | None:
        b = _BATCH.get()
        return b[1] if b is not None and b[0] == os.path.normcase(os.path.abspath(self.root)) else None

    def read(self, rel: str) -> str | None:
        pend = self._overlay()
        if pend is not None and rel in pend:
            return pend[rel]
        p = self.path(rel)
        return p.read_text(encoding="utf-8") if p.is_file() else None

    def exists(self, rel: str) -> bool:
        pend = self._overlay()
        if pend is not None and rel in pend:
            return pend[rel] is not None
        return self.path(rel).exists()

    def listdir(self, rel: str) -> list[str]:
        p = self.path(rel)
        names = {x.name for x in p.iterdir()} if p.is_dir() else set()
        pend = self._overlay()
        if pend:
            head = rel.rstrip("/") + "/"
            for r, text in pend.items():
                if r.startswith(head) and text is not None:
                    names.add(r[len(head):].split("/", 1)[0])
        return sorted(names)

    # --- история -----------------------------------------------------------------------------------

    def _index(self) -> dict[str, int]:
        p = self._hist / "index.json"
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                pass
        return {"pos": 0, "count": 0}

    @property
    def can_undo(self) -> bool:
        return self._index()["pos"] > 0

    @property
    def can_redo(self) -> bool:
        i = self._index()
        return i["pos"] < i["count"]

    def _entry(self, n: int) -> dict[str, Any]:
        return json.loads((self._hist / f"{n:06d}.json").read_text(encoding="utf-8"))

    def history(self) -> list[dict[str, Any]]:
        i = self._index()
        return [{"n": n, "label": self._entry(n)["label"], "at": self._entry(n)["at"], "applied": n <= i["pos"]} for n in range(1, i["count"] + 1)]

    # --- транзакция --------------------------------------------------------------------------------

    def _commit(self, changes: dict[str, str | None], history: dict[str, Any]) -> None:
        """changes: путь -> конечное содержимое (None — удалить). history: что записать в историю."""
        write_json_atomic(self._pending, {"changes": changes, "history": history})
        crash("after_pending")
        self._finish({"changes": changes, "history": history})

    def _finish(self, pending: dict[str, Any]) -> None:
        first = True
        for rel, text in pending["changes"].items():
            p = self.path(rel)
            if text is None:
                if p.exists():
                    p.unlink()
            else:
                write_atomic(p, text)
            if first:
                first = False
                crash("after_first_write")
        crash("before_history")
        h = pending["history"]
        self._hist.mkdir(parents=True, exist_ok=True)
        if h.get("entry") is not None:
            write_json_atomic(self._hist / f"{h['entry']['n']:06d}.json", h["entry"])
        old = self._index()
        for n in range(h["count"] + 1, old["count"] + 1):  # ветка повтора после нового изменения отброшена
            f = self._hist / f"{n:06d}.json"
            if f.exists():
                f.unlink()
        write_json_atomic(self._hist / "index.json", {"pos": h["pos"], "count": h["count"]})
        if self._pending.exists():
            self._pending.unlink()

    def recover(self) -> bool:
        """Дописывает прерванную запись. True, если что-то было."""
        if not self._pending.is_file():
            return False
        try:
            pending = json.loads(self._pending.read_text(encoding="utf-8"))
        except ValueError:
            self._pending.unlink()  # pending сам не дописан: изменения не начались
            return False
        self._finish(pending)
        return True

    def apply(self, changes: dict[str, str | None], label: str, at: str) -> None:
        """Одно изменение документа. Пустое (ничего не поменялось) в историю не пишется. Внутри `batch` изменение копится."""
        pend = self._overlay()
        if pend is not None:
            pend.update(changes)
            return
        real: dict[str, dict[str, str | None]] = {}
        for rel, after in changes.items():
            before = self.read(rel)
            if before != after:
                real[rel] = {"before": before, "after": after}
        if not real:
            return
        idx = self._index()
        n = idx["pos"] + 1
        entry = {"n": n, "label": label, "at": at, "changes": real}
        self._commit({rel: c["after"] for rel, c in real.items()}, {"entry": entry, "pos": n, "count": n})
        self._trim()

    def _trim(self) -> None:
        idx = self._index()
        if idx["count"] > HISTORY_KEEP * 2:
            pass  # длинную историю не режем на этапе первой версии: файлы маленькие

    def undo(self) -> str | None:
        idx = self._index()
        if idx["pos"] == 0:
            return None
        e = self._entry(idx["pos"])
        self._commit({rel: c["before"] for rel, c in e["changes"].items()}, {"entry": None, "pos": idx["pos"] - 1, "count": idx["count"]})
        return e["label"]

    def redo(self) -> str | None:
        idx = self._index()
        if idx["pos"] >= idx["count"]:
            return None
        e = self._entry(idx["pos"] + 1)
        self._commit({rel: c["after"] for rel, c in e["changes"].items()}, {"entry": None, "pos": idx["pos"] + 1, "count": idx["count"]})
        return e["label"]

    # --- отпечаток для доверия -----------------------------------------------------------------------

    def fingerprint(self) -> str:
        """Указания, знания, SQL, список источников: всё, кроме `.local`. Изменилось не через приложение — доверие снято."""
        h = hashlib.sha256()
        for p in sorted(self.root.rglob("*")):
            rel = p.relative_to(self.root)
            if not p.is_file() or rel.parts[0] == LOCAL or p.name.endswith(".tmp"):
                continue
            h.update(str(rel).replace("\\", "/").encode("utf-8") + b"\0")
            h.update(_file_digest(p) + b"\0")
        return "sha256:" + h.hexdigest()
