"""LocalExecutor: расчёты по файлам, результатам шагов и снимкам результатов базы (протокол Executor из contracts.py).

Путь запроса (ТЗ 3.6): параметры привязкой → защита диалекта DuckDB (``DuckGuard``) → процесс-исполнитель под AppContainer и
Job Object → пределы времени, строк и памяти, отмена → результат потоком в Parquet с признаком «обрезан» и отпечатком.
Мимо ``DuckGuard`` в процесс-исполнитель не уходит ни один запрос человека или агента.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import shutil
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from analyst.contracts import AnalystError, Column, ErrorCode, Limits, Query, Result, Verdict
from analyst.guard.params import bind
from analyst.local.duckguard import DuckGuard
from analyst.local.runtime import IsolationRefused, RuntimeBroken, Worker, WorkerError
from analyst.local.winsandbox import Isolation
from analyst.sources.errors import _strip_values
from analyst.sources.parquet_io import read_rows

_REF = re.compile(r"r-\d{4,}")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")


@dataclass
class TableEntry:
    name: str
    path: Path
    kind: str  # file | step | snapshot
    fingerprint: str
    rows: int
    columns: list[dict]


class LocalExecutor:
    """Один исполнитель на проект. ``data_dir`` — папка данных программы (копия Python, сеансы), ``project_dir`` — папка проекта."""

    def __init__(self, project_dir: Path, data_dir: Path, source: str = "local", *, require_full: bool = False, memory_mb: int = 2048, prepare_seconds: float | None = None, on_progress=None,
                 max_result_bytes: int = 200 * 1024 * 1024, allow_build: bool = True) -> None:
        self._project = Path(project_dir)
        self._source = source
        self._tables_dir = self._project / ".local" / "tables"
        self._results_dir = self._project / ".local" / "results" / source
        self._prepare = prepare_seconds
        self._on_progress = on_progress
        self._worker = Worker(Path(data_dir), self._tables_dir, require_full=require_full, memory_mb=memory_mb, allow_build=allow_build, prepare_seconds=prepare_seconds, on_progress=on_progress)
        self._max_bytes = max_result_bytes
        self._tables: dict[str, TableEntry] = {}
        self._guard = DuckGuard()
        self._results: dict[str, Result] = {}
        self._ref_lock = asyncio.Lock()
        self._start_lock = asyncio.Lock()
        self._current: int | None = None
        self._results_dir.mkdir(parents=True, exist_ok=True)

    # --- жизнь процесса -------------------------------------------------------------------------------------------

    @property
    def isolation(self) -> Isolation:
        """Полная ли изоляция: ``level == "full"``. Окно показывает признак, если он не «full»."""
        return self._worker.isolation

    @property
    def timings(self) -> dict[str, float]:
        """Секунды по этапам последнего запуска процесса: orphans, runtime, spawn, hello, setup, total."""
        return dict(self._worker.timings)

    @property
    def worker(self) -> Worker:
        return self._worker

    async def start(self) -> None:
        async with self._start_lock:
            if self._worker.alive():
                return
            try:
                await self._worker.stop()  # прежний мёртвый сеанс: снять папку и профиль
            except Exception:  # noqa: BLE001
                pass
            self._worker = Worker(self._worker.data_dir, self._tables_dir, require_full=self._worker.require_full,
                                  memory_mb=self._worker.memory_mb, allow_build=self._worker.allow_build, prepare_seconds=self._prepare, on_progress=self._on_progress)
            try:
                await self._worker.start()
            except IsolationRefused as e:
                err = AnalystError(ErrorCode.PERMISSION, e.message, "Установите программу заново: нужна своя копия Python и права AppContainer.")
                err.detail = e.code  # type: ignore[attr-defined]
                raise err from None
            except WorkerError as e:
                if e.code == "runtime_timeout":
                    err = AnalystError(ErrorCode.TIMEOUT, e.message, "Повторите: сборка копии Python для расчётов продолжается в фоне и при следующей попытке будет готова. "
                                       "Если повторяется, переустановите программу.", retryable=True)
                    err.detail = "local_prepare_timeout"  # type: ignore[attr-defined]
                    raise err from None
                if not e.code.startswith("runtime_"):
                    raise AnalystError(ErrorCode.INTERNAL, f"Процесс расчётов не запустился: {e.message[:200]}", "Сообщите разработчику.") from None
                err = AnalystError(ErrorCode.PERMISSION if e.code == "runtime_no_access" else ErrorCode.CONNECTION, e.message[:300],
                                   "Установите программу в свою папку." if e.code == "runtime_no_access" else
                                   "Переустановите программу (или удалите папку runtime в папке данных: при запуске из разработки она соберётся заново).")
                err.detail = e.code  # type: ignore[attr-defined]
                raise err from None
            except WorkerError as e:
                raise AnalystError(ErrorCode.INTERNAL, f"Процесс расчётов не запустился: {e.message[:200]}", "Сообщите разработчику.") from None
            for t in self._tables.values():
                await self._worker.call("register", timeout=60, name=t.name, path=str(t.path).replace("\\", "/"))

    async def stop(self) -> None:
        await self._worker.stop()

    async def cancel(self) -> None:
        """Остановить выполняемый сейчас запрос (результат не сохраняется)."""
        if self._current is not None:
            self._worker.cancel(self._current)

    # --- таблицы ---------------------------------------------------------------------------------------------------

    def tables(self) -> list[TableEntry]:
        return sorted(self._tables.values(), key=lambda t: t.name)

    async def add_table(self, name: str, parquet: Path, *, kind: str = "file", move: bool = False) -> TableEntry:
        """Кладёт Parquet в папку таблиц проекта и показывает его процессу под именем ``name`` (замена прежней версии)."""
        if not _NAME.fullmatch(name):
            raise AnalystError(ErrorCode.DENIED, f"Имя таблицы «{name}» не подходит.", "Латиница, цифры и _, не с цифры.")
        await self.start()
        self._tables_dir.mkdir(parents=True, exist_ok=True)
        fp = await asyncio.to_thread(_sha256_file, Path(parquet))
        dest = self._tables_dir / f"{name.lower()}.{fp[:10]}.parquet"
        if not dest.exists():
            await asyncio.to_thread(shutil.copyfile, parquet, dest)  # новый файл наследует права папки (чтение для процесса)
        if move:
            with contextlib.suppress(OSError):
                Path(parquet).unlink()
        try:
            await self._worker.call("register", timeout=60, name=name, path=str(dest).replace("\\", "/"))
            meta = pq.ParquetFile(dest).metadata
            info = await self._worker.call("tables", timeout=30)
        except WorkerError as e:
            dest.unlink(missing_ok=True)
            raise AnalystError(ErrorCode.SQL, f"Таблица не подключена: {_strip_values(e.message)}", "Проверьте файл.") from None
        cols = next((t["columns"] for t in info["tables"] if t["name"].lower() == name.lower()), [])
        old = self._tables.get(name.lower())
        entry = TableEntry(name, dest, kind, fp, meta.num_rows, cols)
        self._tables[name.lower()] = entry
        self._guard = self._guard.with_tables(self._tables)
        if old is not None and old.path != dest:
            old.path.unlink(missing_ok=True)
        return entry

    async def drop_table(self, name: str) -> None:
        t = self._tables.pop(name.lower(), None)
        if t is None:
            return
        self._guard = self._guard.with_tables(self._tables)
        with contextlib.suppress(WorkerError):
            await self._worker.call("drop", timeout=30, name=name)
        t.path.unlink(missing_ok=True)

    async def save_result_as_table(self, ref: str, name: str, *, kind: str = "step") -> TableEntry:
        """Результат шага становится местной таблицей (для следующего шага)."""
        r = self._results.get(ref)
        if r is None:
            raise AnalystError(ErrorCode.SQL, f"Результата {ref} нет.", "Выполните запрос заново.")
        return await self.add_table(name, r.path, kind=kind)

    # --- Executor --------------------------------------------------------------------------------------------------

    @property
    def guard(self) -> DuckGuard:
        return self._guard

    def _raise_if_not_allowed(self, decision) -> None:
        if decision.verdict is Verdict.DENY:
            raise AnalystError(ErrorCode.DENIED, decision.message, decision.fix)
        if decision.verdict is Verdict.ASK:
            raise AnalystError(ErrorCode.NEEDS_HUMAN, decision.message, decision.fix)

    async def run(self, query: Query, limits: Limits) -> Result:
        if query.source != self._source:
            raise AnalystError(ErrorCode.DENIED, "Запрос адресован другому источнику.", "Укажите источник этого проекта.")
        decision = self._guard.decide(query)
        self._raise_if_not_allowed(decision)
        bound = bind(query.sql, query.params)
        await self.start()
        out = self._worker.dirs.out_dir / f"q{time.monotonic_ns():x}.parquet"  # type: ignore[union-attr]
        started = time.monotonic()
        executed_at = datetime.now(UTC)
        mine: list[int] = []

        def remember(i: int) -> None:
            mine.append(i)
            self._current = i

        try:
            res = await self._worker.call(
                "query", timeout=limits.seconds, on_id=remember, sql=bound.text, args=_args(bound.args),
                rows=limits.rows, bytes=self._max_bytes, out_path=str(out).replace("\\", "/"),
            )
        except WorkerError as e:
            raise self._map_error(e, limits) from None
        finally:
            if mine and self._current == mine[0]:  # чужой запрос в очереди не должен сбросить «текущий» у того, что выполняется
                self._current = None
        ref, final = await self._claim_ref(out)
        fp = await asyncio.to_thread(self._fingerprint, query, tuple(decision.tables), final)
        columns = tuple(Column(name=c["name"], type=c["type"].lower()) for c in res["columns"])
        result = Result(ref=ref, query=query, columns=columns, rows=res["rows"], truncated=bool(res["truncated"]), executed_at=executed_at,
                        duration_ms=int((time.monotonic() - started) * 1000), fingerprint=fp, path=final)
        self._results[ref] = result
        return result

    def _map_error(self, e: WorkerError, limits: Limits) -> AnalystError:
        if e.code == "timeout":
            return AnalystError(ErrorCode.TIMEOUT, f"Расчёт не уложился в {limits.seconds:g} с и остановлен.", "Сузьте период или условие.", retryable=True)
        if e.code == "cancelled":
            return AnalystError(ErrorCode.CANCELLED, "Расчёт остановлен.", "")
        if e.code == "memory":
            return AnalystError(ErrorCode.SQL, "Расчёту не хватило памяти и он остановлен.", "Сузьте выборку, уберите лишние соединения и сортировки.")
        if e.code == "worker_died":
            return AnalystError(ErrorCode.INTERNAL, "Процесс расчётов завершился. Он будет запущен заново.", "Повторите запрос.", retryable=True)
        if re.match(r"\s*(ModuleNotFoundError|ImportError|SystemError|OSError|PermissionError|FileNotFoundError)\b", e.message):
            # не ошибка запроса: процесс не смог загрузить свои части (копия Python обновлялась или повреждена); внутренних имён человеку не показываем
            return AnalystError(ErrorCode.INTERNAL, "Процесс расчётов не смог загрузить свои части: вероятно, его копия обновлялась или повреждена.",
                                "Повторите действие. Если повторяется, перезапустите программу или переустановите её.", retryable=True)
        return AnalystError(ErrorCode.SQL, f"Ошибка SQL: {_strip_values(e.message)}", "Исправьте запрос по тексту ошибки.")

    async def read(self, ref: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        if not _REF.fullmatch(ref):
            raise AnalystError(ErrorCode.DENIED, "Неверная ссылка на результат.", "Ссылка выглядит как r-0001.")
        path = self._results_dir / f"{ref}.parquet"
        if not path.is_file():
            raise AnalystError(ErrorCode.SQL, f"Результата {ref} нет.", "Выполните запрос заново.")
        if offset < 0 or limit < 0:
            raise AnalystError(ErrorCode.DENIED, "Смещение и число строк не могут быть отрицательными.")
        return await asyncio.to_thread(read_rows, path, offset, limit)

    def release(self, ref: str) -> None:
        """Убирает результат из памяти и с диска (служебные результаты изучения не должны оставлять значения из чужих файлов). Неизвестная ссылка не ошибка."""
        if not _REF.fullmatch(ref):
            return
        res = self._results.pop(ref, None)
        paths = {self._results_dir / f"{ref}.parquet"}
        if res is not None and res.path is not None:
            paths.add(Path(res.path))
        for p in paths:
            with contextlib.suppress(OSError):
                p.unlink()

    def result(self, ref: str) -> Result | None:
        return self._results.get(ref)

    async def _claim_ref(self, tmp: Path) -> tuple[str, Path]:
        async with self._ref_lock:
            taken = [int(m.group(1)) for p in self._results_dir.glob("r-*.parquet") if (m := re.fullmatch(r"r-(\d+)\.parquet", p.name))]
            ref = f"r-{max(taken, default=0) + 1:04d}"
            final = self._results_dir / f"{ref}.parquet"
            shutil.move(str(tmp), final)
            return ref, final

    def _fingerprint(self, query: Query, tables: tuple[str, ...], path: Path) -> str:
        h = hashlib.sha256()
        h.update(re.sub(r"\s+", " ", query.sql).strip().encode())
        h.update(repr(sorted((k, repr(v)) for k, v in query.params.items())).encode())
        for t in tables:  # отпечатки файлов таблиц: изменился файл — изменился отпечаток результата
            e = self._tables.get(t)
            h.update(f"{t}:{e.fingerprint if e else '-'}".encode())
        with path.open("rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        return h.hexdigest()


def _args(args: tuple) -> list:
    """Параметры для канала: числа и даты в виде, который разберёт процесс (Decimal, date, datetime приходят строками с типом)."""
    from datetime import date, datetime
    from decimal import Decimal

    out = []
    for a in args:
        if isinstance(a, Decimal):
            out.append({"$decimal": str(a)})
        elif isinstance(a, datetime):
            out.append({"$datetime": a.isoformat()})
        elif isinstance(a, date):
            out.append({"$date": a.isoformat()})
        elif isinstance(a, (list, tuple)):
            out.append(list(a))
        else:
            out.append(a)
    return out


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()
