"""Клиент MCP: программа на этом компьютере (stdio) или сервер по адресу (Streamable HTTP).

Поддержаны версия 2026-07-28 (без рукопожатия, каждый запрос несёт свои сведения) и прежние с `initialize`. Берутся только инструменты:
подсказки, ресурсы, запросы к модели и вопросы человеку от сервера не поддерживаются, на них приходит отказ.
Всё, что прислал сервер, — чужие данные: здесь они только читаются и урезаются, доверять им или нет, решает вызывающий.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import shutil
import sys
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
CLIENT = {"name": "Provenum", "version": "1"}
MAX_LINE = 8 * 1024 * 1024
MAX_TOOLS, MAX_PAGES = 200, 20
MAX_TEXT = 20_000
DISCOVER, START, CALL = 20.0, 60.0, 120.0
# чужой программе достаётся только обычное окружение Windows: переменные самой программы и чужие ключи к ней не попадают
ENV_KEEP = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
            "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "USERNAME", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "HOME")
_SHELL_CHARS = set('&|<>^%!"\r\n')


class McpError(Exception):
    """`code` постоянный: not_found, bad_command, start, closed, timeout, connection, auth, protocol, remote, input_required."""

    def __init__(self, code: str, detail: str = "", rpc: int | None = None, data: Any = None) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail, self.rpc, self.data = code, detail[:300], rpc, data


@dataclass(frozen=True)
class Tool:
    name: str
    title: str = ""
    description: str = ""
    schema: Mapping[str, Any] = field(default_factory=dict)


# --- программа на этом компьютере ------------------------------------------------------------------------------------------------


def _job_for(pid: int) -> Any:
    """Задание Windows «закрыть всё дерево вместе со мной»: ни дочерние программы сервера, ни сбой службы не оставят их работать."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                    ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("Io", ctypes.c_uint64 * 6), ("i", ctypes.c_size_t), ("j", ctypes.c_size_t), ("k", ctypes.c_size_t), ("l", ctypes.c_size_t)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.OpenProcess.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    job, proc = k.CreateJobObjectW(None, None), k.OpenProcess(0x0101, False, pid)  # SET_QUOTA | TERMINATE
    info = Extended()
    info.Basic.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
    ok = bool(job and proc) and k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) and k.AssignProcessToJobObject(job, proc)
    if proc:
        k.CloseHandle(proc)
    if not ok:
        if job:
            k.CloseHandle(job)
        return None
    return lambda: k.CloseHandle(job)


class _Stdio:
    modern_headers = False

    def __init__(self, command: str, args: Sequence[str], env: Mapping[str, str]) -> None:
        self._command, self._args, self._env = command, list(args), dict(env)
        self._proc: asyncio.subprocess.Process | None = None
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._reader: asyncio.Task[None] | None = None
        self._close_job: Any = None

    async def open(self) -> None:
        path = shutil.which(self._command)
        if path is None:
            raise McpError("not_found", self._command)
        # .cmd и .bat Windows разбирает по своим правилам: эти знаки в аргументе превратились бы в другую команду
        if path.lower().endswith((".cmd", ".bat")) and any(_SHELL_CHARS & set(a) for a in self._args):
            raise McpError("bad_command", self._command)
        env = {k: v for k, v in os.environ.items() if k.upper() in ENV_KEEP} | self._env
        try:
            self._proc = await asyncio.create_subprocess_exec(
                path, *self._args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env,
                cwd=os.environ.get("TEMP") or None, limit=MAX_LINE, creationflags=0x08000000 if sys.platform == "win32" else 0)  # без чёрного окна
        except OSError as exc:
            raise McpError("start", type(exc).__name__) from None
        self._close_job = _job_for(self._proc.pid)
        self._reader = asyncio.get_running_loop().create_task(self._read())

    async def _read(self) -> None:
        assert self._proc and self._proc.stdout
        try:
            while line := await self._proc.stdout.readline():
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue  # посторонний вывод программы, не сообщение
                if isinstance(msg, dict):
                    await self._take(msg)
        except (ValueError, OSError):  # строка длиннее предела или канал закрыт
            pass
        finally:
            for f in self._waiting.values():
                if not f.done():
                    f.set_exception(McpError("closed"))

    async def _take(self, msg: dict[str, Any]) -> None:
        if "method" in msg:
            if msg.get("id") is not None:  # сервер спрашивает сам: отвечаем только на проверку связи
                await self._write({"jsonrpc": "2.0", "id": msg["id"], **({"result": {}} if msg["method"] == "ping" else {"error": {"code": -32601, "message": "not supported"}})})
            return
        waiter = self._waiting.pop(msg.get("id"), None)  # type: ignore[arg-type]
        if waiter and not waiter.done():
            waiter.set_result(msg)

    async def _write(self, msg: Mapping[str, Any]) -> None:
        assert self._proc and self._proc.stdin
        try:
            self._proc.stdin.write(json.dumps(msg, ensure_ascii=False).encode() + b"\n")
            await self._proc.stdin.drain()
        except (OSError, RuntimeError):
            raise McpError("closed") from None

    async def send(self, msg: Mapping[str, Any], timeout: float, headers: Mapping[str, str]) -> dict[str, Any] | None:
        if "id" not in msg:
            await self._write(msg)
            return None
        waiter: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        if self._reader is None or self._reader.done():
            raise McpError("closed")
        self._waiting[msg["id"]] = waiter
        try:
            await self._write(msg)
            return await asyncio.wait_for(waiter, timeout)
        except TimeoutError:
            raise McpError("timeout") from None
        finally:
            self._waiting.pop(msg["id"], None)

    async def close(self) -> None:
        proc = self._proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(Exception):
                assert proc.stdin
                proc.stdin.close()  # вежливая просьба закончить
                await asyncio.wait_for(proc.wait(), 2)
        if self._close_job:
            self._close_job()
            self._close_job = None
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
        if self._reader:
            self._reader.cancel()
            await asyncio.gather(self._reader, return_exceptions=True)


# --- сервер по адресу ------------------------------------------------------------------------------------------------------------


class _Http:
    modern_headers = True

    def __init__(self, url: str, key: str | None, client: httpx.AsyncClient | None) -> None:
        self._url, self._key, self._given, self._client = url, key, client, client
        self._session: str | None = None

    async def open(self) -> None:
        if self._client is None:
            from analyst.models.wire import new_client

            self._client = new_client(self._url)  # перенаправления не выполняются: ключ не уйдёт на другой адрес

    async def send(self, msg: Mapping[str, Any], timeout: float, headers: Mapping[str, str]) -> dict[str, Any] | None:
        assert self._client
        head = {"content-type": "application/json", "accept": "application/json, text/event-stream", **headers}
        if self._key:
            head["authorization"] = f"Bearer {self._key}"
        if self._session:
            head["mcp-session-id"] = self._session
        try:
            async with asyncio.timeout(timeout):
                async with self._client.stream("POST", self._url, content=json.dumps(msg, ensure_ascii=False).encode(), headers=head, timeout=timeout) as r:
                    return await self._answer(r, msg.get("id"))
        except TimeoutError:
            raise McpError("timeout") from None
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise McpError("timeout" if isinstance(exc, httpx.TimeoutException) else "connection", type(exc).__name__) from None

    async def _answer(self, r: httpx.Response, want: Any) -> dict[str, Any] | None:
        if r.status_code in (401, 403):
            raise McpError("auth")
        if sid := r.headers.get("mcp-session-id"):
            self._session = sid
        if "text/event-stream" in r.headers.get("content-type", "") and r.status_code == 200:
            from analyst.models.base import ModelError
            from analyst.models.stream import events

            try:
                async for msg in events(_limited(r)):
                    if msg.get("id") == want and "method" not in msg:
                        return msg
            except ModelError:
                raise McpError("protocol") from None
            raise McpError("closed")
        body = b"".join([chunk async for chunk in _limited(r)])
        if want is None:
            return None
        try:
            msg = json.loads(body)
        except ValueError:
            msg = None
        if isinstance(msg, dict) and ("error" in msg or "result" in msg):
            return msg
        raise McpError("protocol" if r.status_code == 200 else "connection", f"HTTP {r.status_code}")

    async def close(self) -> None:
        if self._client is not None and self._given is None:
            await self._client.aclose()


async def _limited(r: httpx.Response) -> AsyncIterator[bytes]:
    size = 0
    async for chunk in r.aiter_bytes():
        size += len(chunk)
        if size > MAX_LINE:
            raise McpError("protocol", "too large")
        yield chunk


# --- клиент ----------------------------------------------------------------------------------------------------------------------


class McpClient:
    def __init__(self, link: Any) -> None:
        self._link = link
        self._n = 0
        self._modern = False
        self._version = ""

    @classmethod
    def program(cls, command: str, args: Sequence[str] = (), env: Mapping[str, str] | None = None) -> McpClient:
        return cls(_Stdio(command, args, env or {}))

    @classmethod
    def server(cls, url: str, key: str | None = None, client: httpx.AsyncClient | None = None) -> McpClient:
        return cls(_Http(url, key, client))

    async def __aenter__(self) -> McpClient:
        try:
            await self._link.open()
            await self._handshake()
        except BaseException:
            await self._link.close()
            raise
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self._link.close()

    async def _handshake(self) -> None:
        if await self._discover():
            return
        try:
            r = await self._request("initialize", {"protocolVersion": LEGACY[0], "capabilities": {}, "clientInfo": CLIENT}, START)
        except McpError as exc:
            if exc.code == "timeout" and await self._discover():  # медленный запуск нового сервера
                return
            raise
        if r.get("protocolVersion") not in LEGACY:
            raise McpError("protocol", "version")
        self._version = r["protocolVersion"]
        await self._link.send({"jsonrpc": "2.0", "method": "notifications/initialized"}, START, self._headers("notifications/initialized", None))

    async def _discover(self) -> bool:
        """Новый сервер отвечает сам; старый этого вопроса не знает — любой другой ответ или тишина ведут к `initialize`."""
        self._modern, self._version = True, MODERN
        try:
            r = await self._request("server/discover", {}, DISCOVER)
            if MODERN in (r.get("supportedVersions") or ()):
                return True
        except McpError as exc:
            if exc.code in ("auth", "closed", "connection") and exc.detail[:6] != "HTTP 4":
                raise
        self._modern, self._version = False, ""
        return False

    def _headers(self, method: str, name: str | None) -> dict[str, str]:
        if not self._link.modern_headers or not self._version:
            return {}
        out = {"mcp-protocol-version": self._version}
        if self._modern:
            out["mcp-method"] = method
            if name is not None:  # в заголовок годится не всякое имя: остальные передаются закодированными
                plain = name.isascii() and name.isprintable() and name == name.strip() and not name.startswith("=?")
                out["mcp-name"] = name if plain else f"=?base64?{base64.b64encode(name.encode()).decode()}?="
        return out

    async def _request(self, method: str, params: dict[str, Any], timeout: float, name: str | None = None) -> dict[str, Any]:
        self._n += 1
        if self._modern:
            params = {**params, "_meta": {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientCapabilities": {}, "io.modelcontextprotocol/clientInfo": CLIENT}}
        msg = await self._link.send({"jsonrpc": "2.0", "id": self._n, "method": method, "params": params}, timeout, self._headers(method, name))
        if msg is None:
            raise McpError("protocol")
        if isinstance(err := msg.get("error"), dict):
            raise McpError("remote", str(err.get("message") or ""), err.get("code"), err.get("data"))
        result = msg.get("result")
        if not isinstance(result, dict):
            raise McpError("protocol")
        if result.get("resultType") == "input_required":
            raise McpError("input_required")
        return result

    async def tools(self) -> list[Tool]:
        out: list[Tool] = []
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            r = await self._request("tools/list", {"cursor": cursor} if cursor else {}, START)
            for t in r.get("tools") or ():
                if isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"]:
                    schema = t.get("inputSchema")
                    out.append(Tool(t["name"][:200], str(t.get("title") or "")[:200], str(t.get("description") or "")[:2000], schema if isinstance(schema, dict) else {}))
            cursor = r.get("nextCursor")
            if not cursor or len(out) >= MAX_TOOLS:
                break
        return out[:MAX_TOOLS]

    async def call(self, name: str, arguments: Mapping[str, Any], timeout: float = CALL) -> tuple[bool, str]:
        """(успех, текст ответа). Картинки и звук словами не становятся: о них только сказано."""
        r = await self._request("tools/call", {"name": name, "arguments": dict(arguments)}, timeout, name)
        parts = []
        for item in r.get("content") or ():
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif item.get("type") == "resource" and isinstance(item.get("resource"), dict) and item["resource"].get("text"):
                parts.append(str(item["resource"]["text"]))
            else:
                parts.append(f"[{item.get('type')}]")
        text = "\n".join(parts)
        if not text.strip() and r.get("structuredContent") is not None:
            text = json.dumps(r["structuredContent"], ensure_ascii=False)
        return not r.get("isError"), text[:MAX_TEXT] + ("…" if len(text) > MAX_TEXT else "")
