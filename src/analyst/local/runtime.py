"""Рабочая копия Python для процесса-исполнителя и клиент канала связи с ним.

В установленной программе рядом с ней лежит готовая копия (``python/``, ``site/``, ``app/``; собирает ``scripts/pack/pack.py``).
При запуске из ``.venv`` разработчика копии нет: ``ensure_runtime`` один раз собирает её в папку данных (из установленного
Python и пакетов окружения) и выдаёт папке право чтения группе «ALL APPLICATION PACKAGES». Если собрать нельзя, процесс
запускается под одним Job Object, а ``Worker.isolation`` честно говорит «неполная»; в установленной программе (``require_full``)
это отказ.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import importlib.metadata as md
import itertools
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from analyst.local import winsandbox as ws

log = logging.getLogger("analyst.local.runtime")
PREPARE_SECONDS = float(os.environ.get("PROVENUM_LOCAL_PREPARE_SECONDS", "100"))  # весь запуск процесса расчётов, включая сборку копии и повторы
_PKGS = ("duckdb", "pyarrow", "openpyxl", "et_xmlfile")
_LIB_IGNORE = shutil.ignore_patterns("site-packages", "test", "tests", "idlelib", "turtledemo", "__pycache__", "ensurepip", "tkinter", "pydoc_data", "lib2to3", "*.pyc")
_SLIM = [r"(^|/)tests?/", r"\.pyi$", r"\.pxd$", r"\.pyx$", r"\.lib$", r"\.h$", r"\.hpp$", r"^pyarrow/include/", r"^pyarrow/src/", r"-stubs/", r"^adbc_driver_duckdb/",
         r"^pyarrow/arrow_flight", r"^pyarrow/_flight", r"^pyarrow/arrow_python_flight", r"^pyarrow/arrow_substrait", r"^pyarrow/_substrait"]
_WORKER_SRC = Path(__file__).parent / "worker"


class WorkerError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class IsolationRefused(WorkerError):
    """Полной изоляции нет, а программа установленная: считать файлы нельзя."""


@dataclass(frozen=True)
class Runtime:
    root: Path  # папка с python/, site/, app/
    python_exe: Path
    built_here: bool = False
    module: str = "provenum_worker.main"  # в собранной программе код процесса лежит в самом пакете analyst
    lease: Any = field(default=None, compare=False, repr=False)  # открытый файл в копии: пока он открыт, копию нельзя ни переименовать, ни удалить

    def release(self) -> None:
        if self.lease is not None:
            with contextlib.suppress(Exception):
                self.lease.close()


def _app_copy(dest: Path) -> None:
    """Копия кода процесса-исполнителя под именем provenum_worker (без пакета analyst)."""
    target = dest / "provenum_worker"
    target.mkdir(parents=True, exist_ok=True)
    for f in _WORKER_SRC.glob("*.py"):
        data = f.read_bytes()
        t = target / f.name
        if not t.exists() or t.read_bytes() != data:
            t.write_bytes(data)


def _key() -> str:
    h = hashlib.sha1()
    h.update(sys.version.encode())
    for f in sorted(_WORKER_SRC.glob("*.py")):
        h.update(f.name.encode() + f.read_bytes())
    for p in _PKGS:
        with contextlib.suppress(md.PackageNotFoundError):
            h.update(f"{p}={md.version(p)}".encode())
    return h.hexdigest()[:12]


def _norm(n: str) -> str:
    return re.sub(r"[-_.]+", "-", n).lower()


def installed_runtime() -> Runtime | None:
    """Копия рядом с установленной программой: <программа>/python/python.exe (+ site, app)."""
    env = os.environ.get("PROVENUM_RUNTIME")
    candidates = [Path(env)] if env else []
    candidates.append(Path(__file__).resolve().parents[3])  # <программа>/app/analyst/local/runtime.py -> <программа>
    for root in candidates:
        exe = root / "python" / "python.exe"
        if exe.is_file() and (root / "site").is_dir():
            return Runtime(root, exe, module="analyst.local.worker.main")
    return None


def _all_packages_can_read(path: Path) -> bool:
    rc, out = ws._icacls([str(path)])  # noqa: SLF001
    return rc == 0 and ("S-1-15-2-1" in out or "ALL APPLICATION PACKAGES" in out.upper() or "ВСЕ ПАКЕТЫ ПРИЛОЖЕНИЙ" in out.upper())


def check_installed(r: Runtime) -> None:
    """Установленная копия не меняется (ничего не дописываем). Проверяем, что всё на месте, и один раз выдаём AppContainer право на чтение."""
    need = [r.root / "app" / "analyst" / "local" / "worker" / "main.py", r.root / "app" / "analyst" / "local" / "worker" / "readers.py",
            r.root / "python" / "python._pth"]
    need += [r.root / "site" / d for d in ("duckdb", "pyarrow", "openpyxl")]
    missing = [str(p.relative_to(r.root)) for p in need if not p.exists()]
    if missing:
        raise WorkerError("runtime_incomplete", "В папке программы нет нужных файлов для расчётов по файлам: " + ", ".join(missing[:4]) + ". Переустановите программу.")
    if not ws.IS_WINDOWS:
        return
    for sub in ("python", "site", "app"):
        folder = r.root / sub
        if _all_packages_can_read(folder):
            continue
        try:
            ws.grant_all_app_packages(folder)  # чтение и исполнение, только эти папки; папка пользователя, администратор не нужен
        except ws.SandboxError as e:
            raise WorkerError("runtime_no_access", f"Папка программы {folder} закрыта для чтения процессом расчётов, и выдать право не вышло ({str(e)[:100]}). "
                              "Установите программу в свою папку (например, в профиль пользователя) или выдайте группе «Все пакеты приложений» право чтения.") from None


class RuntimeBroken(WorkerError):
    """Копия Python собрана, но не запускается, и пересборка не помогла."""


@contextlib.contextmanager
def _build_lock(path: Path, timeout: float = 600):
    """Блокировка между процессами (две программы, тесты службы): ждём, пока другой закончит сборку."""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")  # noqa: SIM115
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise WorkerError("runtime_timeout", "Копия Python занята другой сборкой слишком долго.") from None
                time.sleep(0.3)
        yield
    finally:
        with contextlib.suppress(OSError):
            if sys.platform == "win32":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        f.close()


def _fingerprint(root: Path) -> dict:
    n = size = 0
    for dp, dn, fn in os.walk(root):
        if ".lease" in dn:
            dn.remove(".lease")  # служебное: кто сейчас пользуется копией
        for x in fn:
            if x in (".ready", ".used"):
                continue
            n += 1
            with contextlib.suppress(OSError):
                size += os.path.getsize(os.path.join(dp, x))
    return {"files": n, "bytes": size}


def _is_ready(dest: Path) -> bool:
    try:
        want = json.loads((dest / ".ready").read_text(encoding="utf8"))
    except (OSError, ValueError):
        return False
    return (dest / "python" / "python.exe").is_file() and _fingerprint(dest) == want


def _retire(old: Path) -> bool:
    """Убирает копию. Занятую (в ней работает процесс) не трогает: переименование папки с открытыми файлами в Windows не выходит."""
    gone = old.with_name(f"{old.name}.old{uuid.uuid4().hex[:6]}")
    try:
        os.rename(old, gone)
    except OSError:
        return False
    shutil.rmtree(gone, ignore_errors=True)
    return True


VERIFY_SECONDS = float(os.environ.get("PROVENUM_LOCAL_VERIFY_SECONDS", "150"))  # первая проверка запуска свежей копии: антивирус может сканировать каждую DLL


def _noop(stage: str, text: str) -> None:
    return None


def _run_quiet(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    """Дочерний процесс сборки без наследования ввода-вывода службы (её каналы заняты протоколом) и без окна."""
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, creationflags=0x08000000)


def _build(dest: Path, progress=_noop, timings: dict | None = None) -> None:
    """Сборка копии в ``<ключ>.building`` под блокировкой. Этапы отмечаются файлами ``.copied`` и ``.compiled``: если проверка запуска не уложилась
    во время (медленное первое сканирование DLL антивирусом), собранное сохраняется, и следующая попытка продолжает с проверки, а не копирует заново."""
    timings = timings if timings is not None else {}
    tmp = dest.with_name(dest.name + ".building")
    py, site = tmp / "python", tmp / "site"

    def stage(name: str, text: str):
        progress(name, text)
        return time.monotonic()

    def done(name: str, t: float) -> None:
        timings[name] = time.monotonic() - t
        (log.warning if timings[name] > 5 else log.info)("runtime build stage %s: %.1f s", name, timings[name])

    if not (tmp / ".copied").exists():
        shutil.rmtree(tmp, ignore_errors=True)
        t = stage("runtime_copy", "Копирование движка расчётов по файлам (один раз для этой версии)")
        base = Path(sys.base_prefix)
        (py / "DLLs").mkdir(parents=True)
        for f in base.iterdir():
            if f.is_file() and f.suffix.lower() in (".exe", ".dll") and f.name.lower() not in ("pythonw.exe",):
                shutil.copy2(f, py / f.name)
        for f in (base / "DLLs").iterdir():
            if f.is_file() and not f.name.startswith("_test") and f.name not in ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll"):
                shutil.copy2(f, py / "DLLs" / f.name)
        shutil.copytree(base / "Lib", py / "Lib", ignore=_LIB_IGNORE)
        (py / "python._pth").write_text("Lib\nDLLs\n..\\site\n..\\app\n", encoding="utf8")
        site.mkdir()
        for name in _PKGS:
            d = md.distribution(name)
            for f in d.files or []:
                rel = str(f).replace("\\", "/")
                if ".." in rel.split("/") or rel.endswith(".pyc") or "__pycache__" in rel or any(re.search(p, rel) for p in _SLIM):
                    continue
                src = Path(d.locate_file(f))
                if src.is_file():
                    (site / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, site / rel)
        _app_copy(tmp / "app")
        (tmp / ".copied").write_text("ok")
        done("copy", t)
    _app_copy(tmp / "app")
    if not (tmp / ".compiled").exists():
        t = stage("runtime_compile", "Подготовка движка расчётов: компиляция модулей")
        _run_quiet([str(py / "python.exe"), "-m", "compileall", "-q", str(py / "Lib"), str(site), str(tmp / "app")], 600)
        (tmp / ".compiled").write_text("ok")
        done("compile", t)
    t = stage("runtime_check", "Первая проверка движка расчётов: Windows может сканировать новые файлы, это занимает до нескольких минут (один раз)")
    try:
        r = _run_quiet([str(py / "python.exe"), "-c", "import encodings, duckdb, pyarrow, openpyxl"], VERIFY_SECONDS)
    except subprocess.TimeoutExpired:
        done("check", t)
        raise WorkerError("runtime_timeout", "Первая проверка копии Python не уложилась во время (Windows сканирует новые файлы). Собранное сохранено, повторите: проверка продолжится.") from None
    done("check", t)
    if r.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)  # копия действительно не запускается: следующая попытка соберёт заново
        raise WorkerError("runtime_broken", "Собранная копия Python не запускается: " + r.stderr.decode("utf8", "replace")[-200:])
    t = stage("runtime_grant", "Подготовка прав для изолированного процесса")
    if ws.IS_WINDOWS:
        ws.grant_all_app_packages(tmp)  # права выданы ДО того, как копия станет видимой как готовая
    (tmp / ".ready").write_text(json.dumps(_fingerprint(tmp)), encoding="utf8")
    if dest.exists() and not _retire(dest):
        raise WorkerError("runtime_busy", "Старая копия Python занята работающим процессом.")
    os.replace(tmp, dest)
    done("grant", t)


def dev_runtime_root(data_dir: Path) -> Path:
    """Разработка (запуск из .venv): собранная копия Python общая для всех папок данных пользователя (кэш во временной папке; PROVENUM_RUNTIME_CACHE
    меняет место). Иначе каждый тест и каждая новая папка данных собирали бы свою копию (около 20-35 с, под нагрузкой минуты). В установленной программе
    копия лежит рядом с программой, эта функция не используется."""
    env = os.environ.get("PROVENUM_RUNTIME_CACHE")
    return Path(env) if env else Path(tempfile.gettempdir()) / "provenum-runtime-cache"


def ensure_runtime(data_dir: Path, *, rebuild: bool = False, deadline: float | None = None, progress=_noop, timings: dict | None = None) -> Runtime:
    """Готовая копия (установленная или собранная ранее) либо новая сборка в ``data_dir/runtime/<ключ>``.
    Сборка под блокировкой между процессами; ``.ready`` хранит число файлов и размер: не совпало — собираем заново."""
    r = installed_runtime()
    if r is not None:
        check_installed(r)
        return r
    root = dev_runtime_root(data_dir)
    dest = root / _key()  # имя зависит от содержимого (версия Python, код процесса, версии пакетов): ветки с разным кодом не делят одну копию
    exe = dest / "python" / "python.exe"
    if rebuild:
        shutil.rmtree(dest.with_name(dest.name + ".building"), ignore_errors=True)
    # всё под одной блокировкой: проверка готовности, взятие «аренды» и уборка старых копий. Пока копией кто-то пользуется (открыт файл-аренда),
    # её нельзя ни переименовать, ни удалить; новая копия появляется целиком одним переименованием.
    with _build_lock(root / ".build.lock", timeout=600 if deadline is None else max(1.0, deadline - time.monotonic())):
        built = False
        if rebuild or not _is_ready(dest):
            _build(dest, progress, timings)
            built = True
        else:
            _app_copy(dest / "app")
        lease = _take_lease(dest)
        _prune(root, dest)
    return Runtime(dest, exe, built_here=built, lease=lease)


def _take_lease(dest: Path) -> Any:
    """Файл-аренда в копии, открытый без права удаления: пока процесс жив (или копия не освобождена), копию не переименуют и не уберут."""
    d = dest / ".lease"
    d.mkdir(exist_ok=True)
    for old in d.glob("*.lock"):  # следы умерших процессов
        with contextlib.suppress(OSError):
            old.unlink()
    with contextlib.suppress(OSError):
        (dest / ".used").write_text(str(int(time.time())))
    return open(d / f"{os.getpid()}-{uuid.uuid4().hex[:8]}.lock", "wb")  # noqa: SIM115


def _prune(root: Path, keep: Path, days: float = 3.0) -> None:
    """Старые копии (другая версия кода или пакетов) убираем только давно не использованные и не занятые: у занятой переименование не пройдёт."""
    now = time.time()
    for old in root.iterdir():
        if not old.is_dir() or old == keep or old.name.startswith(keep.name):
            continue
        marker = old / ".used"
        try:
            used = float(marker.read_text()) if marker.is_file() else old.stat().st_mtime
        except (OSError, ValueError):
            used = old.stat().st_mtime
        if now - used > days * 86400:
            _retire(old)


def _env(scratch: Path, python_dir: Path) -> dict[str, str]:
    s = str(scratch)
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return {
        "SystemRoot": root, "PATH": f"{python_dir};{root}\\System32",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
        "TEMP": s, "TMP": s, "HOME": s, "USERPROFILE": s, "LOCALAPPDATA": s, "APPDATA": s,
    }


@dataclass
class WorkerDirs:
    tables: Path  # таблицы проекта: процесс читает (права на чтение)
    session: Path  # рабочая папка сеанса: чтение и запись, создаётся и удаляется вместе с сеансом

    @property
    def in_dir(self) -> Path:
        return self.session / "in"

    @property
    def out_dir(self) -> Path:
        return self.session / "out"


class Worker:
    """Процесс-исполнитель и канал к нему. Один запрос за раз; ``cancel`` обгоняет очередь."""

    def __init__(self, data_dir: Path, tables_dir: Path, *, require_full: bool = False, memory_mb: int = 2048, allow_build: bool = True,
                 prepare_seconds: float | None = None, on_progress=None) -> None:
        self.on_progress = on_progress  # (этап, текст для человека); вызывается из любого потока, цель сама переходит в нужный
        self.data_dir = Path(data_dir)
        self.tables_dir = Path(tables_dir)
        self.require_full = require_full
        self.memory_mb = memory_mb
        self.allow_build = allow_build
        self.isolation = ws.Isolation("none")
        self.dirs: WorkerDirs | None = None
        self._sandbox: ws.Sandbox | None = None
        self._leases: list[Runtime] = []
        self._proc: Any = None
        self._popen: subprocess.Popen | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self._lock = asyncio.Lock()
        self._reader: threading.Thread | None = None
        self.info: dict[str, Any] = {}
        self.prepare_seconds = PREPARE_SECONDS if prepare_seconds is None else prepare_seconds
        self.timings: dict[str, float] = {}  # секунды по этапам запуска: runtime, spawn, hello, setup, total

    # --- запуск ---------------------------------------------------------------------------------------------------

    async def start(self) -> None:
        """Запуск процесса расчётов с общим пределом на всё (сборка копии, запуск, hello, setup, повтор после сбоя). По истечении всегда отказ с кодом
        ``runtime_timeout``, процесс и рабочая папка убраны; сборка копии в фоне при этом достраивается и пригодится следующей попытке."""
        self.timings = {}
        t0 = time.monotonic()
        deadline = t0 + self.prepare_seconds
        try:
            await asyncio.wait_for(self._start_inner(deadline), self.prepare_seconds)
        except TimeoutError:
            await self._abort()
            self.timings["total"] = time.monotonic() - t0
            log.warning("local start timed out after %.0f s: %s", self.timings["total"], self._fmt_timings())
            raise WorkerError("runtime_timeout", f"Подготовка расчётов по файлам не уложилась в {self.prepare_seconds:.0f} с (этапы: {self._fmt_timings()}).") from None
        except WorkerError as e:
            await self._abort()
            if e.code == "timeout":  # процесс запущен, но не ответил за отведённое время: тот же отказ, что и при общем пределе
                self.timings["total"] = time.monotonic() - t0
                raise WorkerError("runtime_timeout", f"Процесс расчётов не ответил вовремя (этапы: {self._fmt_timings()}).") from None
            raise
        except BaseException:
            await self._abort()
            raise
        self.timings["total"] = time.monotonic() - t0
        (log.warning if self.timings["total"] > 10 else log.info)("local start ok in %.1f s: %s", self.timings["total"], self._fmt_timings())

    def _emit(self, stage: str, text: str) -> None:
        cb = self.on_progress
        if cb is None:
            return
        try:
            if self._loop is not None and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(cb, stage, text)
            else:
                cb(stage, text)
        except Exception:  # noqa: BLE001 - сбой показа хода не должен ронять запуск
            pass

    def _fmt_timings(self) -> str:
        return ", ".join(f"{k} {v:.1f} с" for k, v in self.timings.items())

    async def _abort(self) -> None:
        with contextlib.suppress(BaseException):
            await asyncio.shield(self.stop())

    @contextlib.contextmanager
    def _stage(self, name: str):
        t = time.monotonic()
        try:
            yield
        finally:
            self.timings[name] = self.timings.get(name, 0.0) + time.monotonic() - t

    async def _start_inner(self, deadline: float) -> None:
        def left(cap: float = 60.0) -> float:
            return max(1.0, min(cap, deadline - time.monotonic()))

        self._loop = asyncio.get_running_loop()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.tables_dir.mkdir(parents=True, exist_ok=True)
        if ws.IS_WINDOWS:
            with self._stage("orphans"):
                await asyncio.to_thread(ws.cleanup_orphans, self.data_dir)
        session = self.data_dir / "sessions" / uuid.uuid4().hex[:12]
        for sub in ("in", "out", "duck_tmp"):
            (session / sub).mkdir(parents=True)
        self.dirs = WorkerDirs(self.tables_dir, session)
        details: list[str] = []
        runtime: Runtime | None = None
        try:
            self._emit("runtime", "Проверка движка расчётов по файлам")
            with self._stage("runtime"):
                runtime = await asyncio.to_thread(ensure_runtime, self.data_dir, deadline=deadline, progress=self._emit, timings=self.timings) if self.allow_build or installed_runtime() else installed_runtime()
            if runtime is not None and runtime.lease is not None:
                self._leases.append(runtime)
        except WorkerError as e:
            if e.code.startswith("runtime_") and (self.require_full or installed_runtime() is not None):
                self.cleanup_session()
                raise  # установленная программа: понятный отказ с постоянным кодом, а не работа без изоляции
            details.append(f"копию Python собрать не удалось: {e.message[:120]}")
        except Exception as e:  # noqa: BLE001
            details.append(f"копию Python собрать не удалось: {type(e).__name__}: {str(e)[:120]}")
        stderr = session / "stderr.txt"
        if runtime is not None and ws.IS_WINDOWS:
            try:
                self._emit("spawn", "Запуск изолированного процесса для расчётов")
                with self._stage("spawn"):
                    await asyncio.to_thread(self._spawn_sandboxed, runtime, stderr)
                self.isolation = ws.Isolation("full", ["AppContainer", "Job Object", "своя копия Python"])
            except ws.SandboxError as e:
                details.append(f"AppContainer не получился: {e}")
                self._kill_sandbox()
        if self._proc is None:
            if self.require_full:
                self.cleanup_session()
                raise IsolationRefused("isolation_incomplete", "Полная изоляция недоступна: файлы читать нельзя. " + "; ".join(details))
            await asyncio.to_thread(self._spawn_fallback, runtime, stderr, details)
        self._start_reader()
        try:
            try:
                self._emit("hello", "Первый ответ процесса расчётов (первый запуск после установки может занять до минуты)")
                with self._stage("hello"):
                    self.info = await self.call("hello", timeout=left())
            except WorkerError as e:
                if e.code != "worker_died" or runtime is None or installed_runtime() is not None:
                    raise
                # копия не запустилась: одна попытка пересобрать, затем понятный отказ
                tail = self.stderr_tail()
                await self._teardown_process()
                for old_rt in self._leases:  # свою аренду отпускаем: пересобрать копию можно, только если ею больше никто не пользуется
                    old_rt.release()
                self._leases.clear()
                with self._stage("rebuild"):
                    runtime = await asyncio.to_thread(ensure_runtime, self.data_dir, rebuild=True, deadline=deadline, progress=self._emit, timings=self.timings)
                if runtime.lease is not None:
                    self._leases.append(runtime)
                await asyncio.to_thread(self._spawn_sandboxed, runtime, stderr) if ws.IS_WINDOWS else await asyncio.to_thread(self._spawn_fallback, runtime, stderr, details)
                self._start_reader()
                try:
                    with self._stage("hello2"):
                        self.info = await self.call("hello", timeout=left())
                except WorkerError:
                    raise RuntimeBroken("runtime_broken", "Копия Python для расчётов не запускается даже после пересборки. " + (self.stderr_tail() or tail)[-200:]) from None
            self._emit("setup", "Настройка защиты процесса расчётов")
            with self._stage("setup"):
                await self.call(
                    "setup", timeout=left(), tables_dir=str(self.tables_dir).replace("\\", "/"), scratch_dir=str(session).replace("\\", "/"),
                    in_dir=str(self.dirs.in_dir).replace("\\", "/"), out_dir=str(self.dirs.out_dir).replace("\\", "/"), memory_mb=self.memory_mb,
                )
        except BaseException:
            await self.stop()
            raise

    async def _teardown_process(self) -> None:
        await asyncio.to_thread(self._stop_proc_only)

    def _stop_proc_only(self) -> None:
        if self._popen is not None:
            with contextlib.suppress(Exception):
                self._popen.kill()
        if self._sandbox is not None:
            self._sandbox.close()
            self._sandbox = None
        self._proc = None
        self._popen = None
        self._pending.clear()

    def _spawn_sandboxed(self, runtime: Runtime, stderr: Path) -> None:
        assert self.dirs is not None
        sb = ws.Sandbox(rw_dirs=[self.dirs.session], ro_dirs=[self.tables_dir], limits=ws.ProcessLimits(memory_bytes=int(self.memory_mb * 1.6) * 1024 * 1024), data_dir=self.data_dir)
        sb.extra_cleanup.append(self.dirs.session)
        try:
            cmd = [str(runtime.python_exe), "-B", "-m", runtime.module]
            self._proc = sb.start(cmd, _env(self.dirs.session, runtime.python_exe.parent), self.dirs.session, stderr)
            self._sandbox = sb
        except BaseException:
            sb.close()
            raise

    def _spawn_fallback(self, runtime: Runtime | None, stderr: Path, details: list[str]) -> None:
        """Разработка: без AppContainer. Job Object на Windows, если получится; признак «неполная» остаётся."""
        assert self.dirs is not None
        app = self.data_dir / "dev_app"
        _app_copy(app)
        # без своей копии: настоящий python.exe (не перенаправитель .venv, он порождал бы второй процесс), пакеты окружения через PYTHONPATH
        exe = runtime.python_exe if runtime is not None else Path(sys.base_prefix) / "python.exe"
        env = _env(self.dirs.session, exe.parent)
        if runtime is None:
            import sysconfig

            env["PYTHONPATH"] = os.pathsep.join([str(app), sysconfig.get_paths()["purelib"]])
        cmd = [str(exe), "-B", "-m", runtime.module if runtime is not None else "provenum_worker.main"]
        if ws.IS_WINDOWS:
            sb = ws.Sandbox(rw_dirs=[], ro_dirs=[], limits=ws.ProcessLimits(memory_bytes=int(self.memory_mb * 1.6) * 1024 * 1024), use_container=False)
            self._proc = sb.start(cmd, env, self.dirs.session, stderr)
            self._sandbox = sb
            self.isolation = ws.Isolation("incomplete", [*details, "только Job Object (память, процессы), без AppContainer"])
        else:
            self._popen = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(stderr, "wb"), env={**os.environ, **env}, cwd=str(self.dirs.session))
            self._proc = self._popen
            self.isolation = ws.Isolation("none", [*details, "изоляции нет (не Windows)"])

    def _start_reader(self) -> None:
        stream = self._proc.stdout

        def run() -> None:
            try:
                for line in stream:
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    fut = self._pending.get(msg.get("id"))
                    if fut is not None and self._loop is not None:
                        self._loop.call_soon_threadsafe(lambda f=fut, m=msg: (not f.done()) and f.set_result(m))
            except (OSError, ValueError):
                pass
            finally:
                if self._loop is not None and not self._loop.is_closed():
                    self._loop.call_soon_threadsafe(self._fail_all)

        self._reader = threading.Thread(target=run, daemon=True)
        self._reader.start()

    def _fail_all(self) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(WorkerError("worker_died", "Процесс-исполнитель завершился. " + self.stderr_tail()))

    def stderr_tail(self) -> str:
        if self.dirs is None:
            return ""
        try:
            return (self.dirs.session / "stderr.txt").read_text(encoding="utf8", errors="replace")[-300:].strip()
        except OSError:
            return ""

    # --- обмен --------------------------------------------------------------------------------------------------------

    def _write(self, msg: dict) -> None:
        data = (json.dumps(msg, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")
        self._proc_stdin().write(data)

    def _proc_stdin(self):
        return self._proc.stdin

    def alive(self) -> bool:
        if self._popen is not None:
            return self._popen.poll() is None
        return bool(self._proc is not None and self._proc.alive())

    async def call(self, op: str, *, timeout: float | None = None, on_id=None, **params: Any) -> dict:
        """Отправляет команду и ждёт ответ. Время вышло: просит остановить, при молчании снимает процесс."""
        if not self.alive():
            raise WorkerError("worker_died", "Процесс-исполнитель не запущен. " + self.stderr_tail())
        t_call = time.monotonic()
        try:
            await asyncio.wait_for(self._lock.acquire(), timeout)  # очередь к одному процессу тоже входит в предел
        except TimeoutError:
            raise WorkerError("timeout", "Не уложились во время: процесс расчётов занят другим запросом.") from None
        try:
            if timeout is not None:
                timeout = max(0.5, timeout - (time.monotonic() - t_call))
            rid = next(self._ids)
            fut: asyncio.Future = self._loop.create_future()  # type: ignore[union-attr]
            self._pending[rid] = fut
            if on_id:
                on_id(rid)
            try:
                await asyncio.to_thread(self._write, {"id": rid, "op": op, **params})
                try:
                    msg = await asyncio.wait_for(asyncio.shield(fut), timeout)
                except TimeoutError:
                    await self._cancel_and_wait(rid, fut)
                    raise WorkerError("timeout", "Не уложились во время.") from None
                except asyncio.CancelledError:
                    await self._cancel_and_wait(rid, fut)
                    raise
            finally:
                self._pending.pop(rid, None)
        finally:
            self._lock.release()
        if not msg.get("ok"):
            e = msg.get("error", {})
            raise WorkerError(e.get("code", "worker"), e.get("message", "ошибка исполнителя"))
        return msg["result"]

    async def _cancel_and_wait(self, rid: int, fut: asyncio.Future) -> None:
        with contextlib.suppress(Exception):
            await asyncio.to_thread(self._write, {"op": "cancel", "target": rid})
        try:
            await asyncio.wait_for(asyncio.shield(fut), 3.0)
        except BaseException:  # noqa: BLE001 - не отвечает: снимаем процесс, следующий вызов поднимет новый
            self.kill()

    def cancel(self, rid: int) -> None:
        with contextlib.suppress(Exception):
            self._write({"op": "cancel", "target": rid})

    # --- снятие ---------------------------------------------------------------------------------------------------------

    def kill(self) -> None:
        if self._popen is not None:
            with contextlib.suppress(Exception):
                self._popen.kill()
        if self._proc is not None and hasattr(self._proc, "kill"):
            with contextlib.suppress(Exception):
                self._proc.kill()

    def _kill_sandbox(self) -> None:
        if self._sandbox is not None:
            self._sandbox.close()
            self._sandbox = None
        self._proc = None

    def cleanup_session(self) -> None:
        if self.dirs is not None:
            shutil.rmtree(self.dirs.session, ignore_errors=True)

    async def stop(self) -> None:
        """Одна операция: процесс, профиль, права, рабочая папка сеанса."""
        if self._proc is not None:
            with contextlib.suppress(Exception):
                self._write({"op": "shutdown"})
        await asyncio.to_thread(self._stop_sync)

    def _stop_sync(self) -> None:
        if self._popen is not None:
            with contextlib.suppress(Exception):
                self._popen.kill()
                self._popen.wait(3)
        if self._sandbox is not None:
            self._sandbox.close()
            self._sandbox = None
        self._proc = None
        self._fail_all() if self._loop is None or self._loop.is_closed() else None
        self.cleanup_session()
        for rt in self._leases:  # процесс остановлен: копию можно отпустить
            rt.release()
        self._leases.clear()
