"""Ядро службы: сообщения JSON-RPC, проверка по схеме, повтор opId, события, задания с отменой.

Одна строка UTF-8 — одно сообщение. В stdout только сообщения; журнал службы в stderr: имена команд, коды отказов,
длительность. Значения параметров, пароли и тексты из данных туда не попадают никогда.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

from analyst.service import diag
from analyst.service import schema as sc
from analyst.service.dbs import OpStore
from analyst.service.errors import ServiceError, from_exception
from analyst.service.paths import AppPaths, default_paths
from analyst.service.secrets import SecretStore
from analyst.service import i18n
from analyst.service.i18n import T
from analyst.sources import telemetry

MAX_MESSAGE = 8 * 1024 * 1024
MAX_PAGE = 1000

Handler = Callable[["Context", dict[str, Any]], Awaitable[Any]]


@dataclass
class Method:
    name: str
    handler: Handler
    params: Any
    op: bool = False  # требует opId, повтор возвращает прежний ответ
    immediate: bool = False  # не ждёт очереди проекта (job.cancel, agent.stop)


REGISTRY: dict[str, Method] = {}


def rpc(name: str, params: Any, *, op: bool = False, immediate: bool = False) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        spec = params
        if op and isinstance(spec, tuple) and spec[0] == "obj":
            spec = ("obj", {**spec[1], "opId": str}, spec[2])
        REGISTRY[name] = Method(name, fn, spec, op, immediate)
        return fn

    return deco


def where(exc: BaseException) -> str:
    """Где упало: тип и место в коде, без текста ошибки (в нём могут быть значения)."""
    while exc.__context__ is not None:
        exc = exc.__context__
    tb = exc.__traceback__
    last = None
    while tb is not None:
        last = tb
        tb = tb.tb_next
    place = f"{Path(last.tb_frame.f_code.co_filename).name}:{last.tb_lineno}" if last else "?"
    return f"{type(exc).__name__}@{place}"


def log(text: str) -> None:
    """Журнал службы. Только то, что написано кодом: ни параметров, ни текстов из данных."""
    sys.stderr.write(text + "\n")
    sys.stderr.flush()


class Jobs:
    def __init__(self, ctx: Context) -> None:
        self._ctx = ctx
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._known: set[str] = set()

    def start(self, run: Callable[[str, Callable[[int, int | None, str], None]], Awaitable[Any]]) -> str:
        job = f"j-{secrets.token_hex(4)}"
        self._known.add(job)

        def progress(done: int, total: int | None, text: str) -> None:
            self._ctx.emit({"type": "job.progress", "job": job, "done": done, "total": total, "text": text})

        command = diag.COMMAND.get()

        async def body() -> None:
            error: dict[str, Any] | None = None
            self._ctx.progress_sinks.append(progress)
            began = time.monotonic()
            queries = telemetry.scope()  # у задания свой счётчик запросов к источнику
            counts = diag.begin()
            exc_where: str | None = None
            try:
                await run(job, progress)
            except asyncio.CancelledError:
                error = ServiceError("canceled", T("s_rpc_001")).to_rpc()
                exc_where = None
            except BaseException as exc:  # noqa: BLE001
                err = from_exception(exc)
                log(f"job {job} error {err.code}")
                error = err.to_rpc()
                exc_where = where(exc)
            finally:
                cls, at = diag.place_of(exc_where) if exc_where else (None, None)
                diag.record("job", cmd=command, ms=int((time.monotonic() - began) * 1000), code=error["code"] if error else "ok", exc=cls, at=at,
                            q=queries.queries, qms=int(queries.seconds * 1000), n=counts or None)
                self._tasks.pop(job, None)
                if progress in self._ctx.progress_sinks:
                    self._ctx.progress_sinks.remove(progress)
            event: dict[str, Any] = {"type": "job.done", "job": job}
            if error:
                event["error"] = error
            self._ctx.emit(event)

        self._tasks[job] = asyncio.get_running_loop().create_task(body())
        return job

    def cancel(self, job: str) -> None:
        if job not in self._known:
            raise ServiceError("not_found", T("s_rpc_002"))
        task = self._tasks.get(job)
        if task is not None:
            task.cancel()

    def knows(self, job: str) -> bool:
        return job in self._known

    def running(self) -> list[str]:
        return list(self._tasks)

    async def cancel_all(self) -> None:
        tasks = list(self._tasks.values())
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


class Context:
    def __init__(self, paths: AppPaths | None = None, out: BinaryIO | None = None) -> None:
        self.paths = paths or default_paths()
        self.secrets = SecretStore()
        self.paths.appdata.mkdir(parents=True, exist_ok=True)
        diag.configure(self.paths.appdata / "logs")
        self.ops = OpStore(self.paths.appdata / "ops.db")
        self.jobs = Jobs(self)
        self._out = out
        self._write_lock = threading.Lock()
        self._locks: dict[str, asyncio.Lock] = {}
        self.progress_sinks: list[Callable[[int, int | None, str], None]] = []  # идущие задания: сюда уходят этапы подготовки расчётов
        self.services: dict[str, Any] = {}  # общие службы (проекты, источники, агент): создаются по требованию

    async def stop_workers(self, seconds: float = 20.0) -> None:
        """Останавливает процессы расчётов по файлам (после отмены заданий). Время ограничено, чтобы закрытие программы не зависло."""
        execs = list(self.services.get("local_executors", {}).values())
        scratch = self.services.get("file_scratch", {}).get("ex")
        if scratch is not None:
            execs.append(scratch)

        async def stop_all() -> None:
            await asyncio.gather(*(e.stop() for e in execs), return_exceptions=True)

        try:
            await asyncio.wait_for(stop_all(), timeout=seconds)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001 - уборка при следующем запуске остаётся как есть
            log("workers did not stop in time")

    # --- вывод ---------------------------------------------------------------------------------

    def write_message(self, msg: dict[str, Any]) -> None:
        data = json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(data) > MAX_MESSAGE:
            if "id" in msg:
                data = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": _wrap(ServiceError("too_large", T("s_rpc_003")))}).encode()
            else:
                return
        out = self._out or sys.stdout.buffer
        with self._write_lock:
            out.write(data + b"\n")
            out.flush()

    def emit(self, event: dict[str, Any]) -> None:
        self.write_message({"jsonrpc": "2.0", "method": "event", "params": event})

    # --- блокировки проектов -----------------------------------------------------------------------

    def lock_for(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())


def _wrap(err: ServiceError) -> dict[str, Any]:
    return {"code": -32000, "message": err.message, "data": err.to_rpc()}


class Server:
    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self._inflight: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()

    # --- обработка одного сообщения ------------------------------------------------------------------

    async def handle(self, line: bytes) -> None:
        started = time.monotonic()
        msg_id: Any = None
        method_name = "?"
        known_name: str | None = None  # в журнал идёт только имя зарегистрированной команды
        exc_where: str | None = None
        queries = telemetry.scope()
        counts = diag.begin()
        i18n.sync(self.ctx.paths.settings)  # язык программы из настроек: тексты ответа на нём
        try:
            try:
                msg = json.loads(line)
            except ValueError:
                raise ServiceError("bad_request", T("s_rpc_004")) from None
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
                raise ServiceError("bad_request", T("s_rpc_005"))
            msg_id = msg.get("id")
            method_name = str(msg["method"])
            params = msg.get("params", {})
            if not isinstance(params, dict):
                raise ServiceError("bad_request", T("s_rpc_006"))
            method = REGISTRY.get(method_name)
            if method is None and not LOADED.is_set():
                await asyncio.get_running_loop().run_in_executor(None, LOADED.wait)  # остальные команды ещё подключаются
                method = REGISTRY.get(method_name)
            if method is None:
                raise ServiceError("unknown_method", T("s_rpc_007", method_name=method_name))
            known_name = method.name
            diag.COMMAND.set(known_name)
            sc.validate(params, method.params if method.params is not None else sc.obj())
            result = await self._execute(method, params)
            response: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id, "result": result}
            code = "ok"
        except BaseException as exc:  # noqa: BLE001
            if isinstance(exc, KeyboardInterrupt | SystemExit):
                raise
            err = from_exception(exc)
            response = {"jsonrpc": "2.0", "id": msg_id, "error": _wrap(err)}
            code = err.code
            exc_where = where(exc)
            if err.code == "internal":
                code += " " + exc_where
        if msg_id is not None:
            self.ctx.write_message(response)
        ms = int((time.monotonic() - started) * 1000)
        log(f"{method_name} {code} {ms}ms")
        cls, at = diag.place_of(exc_where) if exc_where else (None, None)
        diag.record("call", cmd=known_name, ms=ms, code=code.split(" ")[0], exc=cls, at=at, q=queries.queries, qms=int(queries.seconds * 1000), n=counts or None)

    async def _execute(self, method: Method, params: dict[str, Any]) -> Any:
        ctx = self.ctx
        op_id = params.get("opId") if method.op else None
        if op_id is not None:
            if not isinstance(op_id, str) or not op_id:
                raise ServiceError("bad_request", T("s_rpc_008"))
            known = ctx.ops.get(op_id)
            if known is not None:
                return _replay(known, method.name, ctx)
            fut = self._inflight.get(op_id)
            if fut is not None:  # тот же opId пришёл, пока первый ещё выполняется
                return _replay(await asyncio.shield(fut), method.name, ctx)
            fut = asyncio.get_running_loop().create_future()
            self._inflight[op_id] = fut
        try:
            try:
                result = await self._run(method, params)
                stored: dict[str, Any] = {"method": method.name, "response": {"result": result}}
            except asyncio.CancelledError:
                raise
            except BaseException as exc:  # noqa: BLE001
                err = from_exception(exc)
                stored = {"method": method.name, "response": {"error": err.to_rpc()}}
                if op_id is not None and err.code != "canceled":
                    ctx.ops.put(op_id, method.name, stored["response"])
                    fut_set(fut_of(self._inflight, op_id), stored)
                raise err from None
            if op_id is not None:
                ctx.ops.put(op_id, method.name, stored["response"])
                fut_set(fut_of(self._inflight, op_id), stored)
            return result
        finally:
            if op_id is not None:
                fut = self._inflight.pop(op_id, None)
                if fut is not None and not fut.done():
                    fut.cancel()

    async def _run(self, method: Method, params: dict[str, Any]) -> Any:
        project = params.get("project") or params.get("path")
        if method.op and not method.immediate and isinstance(project, str):
            async with self.ctx.lock_for(os.path.normcase(os.path.abspath(project))):
                return await method.handler(self.ctx, params)
        return await method.handler(self.ctx, params)

    # --- цикл чтения ----------------------------------------------------------------------------------

    async def serve(self, stdin: BinaryIO) -> None:
        loop = asyncio.get_running_loop()
        while True:
            line = await loop.run_in_executor(None, stdin.readline, MAX_MESSAGE + 2)
            if not line:
                break
            if len(line) > MAX_MESSAGE and not line.endswith(b"\n"):
                while True:  # дочитать до конца строки
                    rest = await loop.run_in_executor(None, stdin.readline, MAX_MESSAGE + 2)
                    if not rest or rest.endswith(b"\n"):
                        break
                self.ctx.write_message({"jsonrpc": "2.0", "id": None, "error": _wrap(ServiceError("too_large", T("s_rpc_009")))})
                continue
            line = line.strip()
            if not line:
                continue
            task = asyncio.create_task(self.handle(line))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        try:
            if self._tasks:
                await asyncio.gather(*self._tasks, return_exceptions=True)
            await self.ctx.jobs.cancel_all()
        finally:
            await self.ctx.stop_workers()  # даже если служба завершилась ошибкой: профили и рабочие папки расчётов не остаются


def fut_of(table: dict[str, asyncio.Future[dict[str, Any]]], op_id: str) -> asyncio.Future[dict[str, Any]] | None:
    return table.get(op_id)


def fut_set(fut: asyncio.Future[dict[str, Any]] | None, value: dict[str, Any]) -> None:
    if fut is not None and not fut.done():
        fut.set_result(value)


def _replay(stored: dict[str, Any], method: str, ctx: Context | None = None) -> Any:
    if stored["method"] != method:
        raise ServiceError("conflict", T("s_rpc_010"))
    response = stored["response"]
    result = response.get("result")
    if ctx is not None and isinstance(result, dict) and isinstance(result.get("job"), str) and not ctx.jobs.knows(result["job"]):
        # Задание начато до перезапуска службы: его уже нет, окно не должно ждать его вечно.
        raise ServiceError("interrupted", T("s_rpc_011"), T("s_rpc_012"))
    if "error" in response:
        e = response["error"]
        raise ServiceError(e["code"], e["message"], e.get("hint"), e.get("position"))
    return response["result"]


LOADED = threading.Event()  # все команды зарегистрированы


def _load_methods() -> None:
    try:
        from analyst.service import methods  # noqa: F401 - регистрирует остальные команды (тяжёлые модули: разбор SQL, проверки, агент)
    finally:
        LOADED.set()


def run_stdio() -> None:
    from analyst.service import m_app, m_model  # noqa: F401 - app.info и настройки модели отвечают сразу: первый экран не ждёт остальных модулей

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    ctx = Context()
    server = Server(ctx)
    diag.started()
    threading.Thread(target=_load_methods, daemon=True, name="load-methods").start()
    clean = True
    try:
        asyncio.run(server.serve(sys.stdin.buffer))
    except KeyboardInterrupt:
        pass
    except BaseException as exc:  # noqa: BLE001
        clean = False
        cls, at = diag.place_of(where(exc))
        diag.record("stop", state="error", exc=cls, at=at)
        raise
    finally:
        if clean:
            diag.stopped()
