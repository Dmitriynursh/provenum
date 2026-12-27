"""Клиент для тестов службы: настоящий процесс `python -m analyst.service`, настоящие stdin и stdout."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import uuid
import time
from pathlib import Path
from typing import Any

SRC = str(Path(__file__).resolve().parents[2] / "src")


class RpcFailure(Exception):
    def __init__(self, data: dict[str, Any]) -> None:
        super().__init__(f"{data.get('code')}: {data.get('message')}")
        self.data = data
        self.code = data.get("code")


class Service:
    def __init__(self, root: Path, extra_env: dict[str, str] | None = None) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "PYTHONPATH": SRC + os.pathsep + str(Path(__file__).parent),
            "PYTHONUTF8": "1",
            "PROVENUM_APPDATA": str(root / "appdata"),
            "PROVENUM_DOCUMENTS": str(root / "documents"),
            "PROVENUM_TEST_SECRETS": str(root / "secrets" / "store.json"),
            "PROVENUM_LOCAL_DATA": str(Path(tempfile.gettempdir()) / "provenum_test_data"),  # общий кэш рабочей копии Python
            **(extra_env or {}),
        }
        settings = root / "appdata" / "settings.json"  # язык тестов не зависит от языка системы
        if not settings.exists():
            settings.parent.mkdir(parents=True, exist_ok=True)
            settings.write_text('{"language": "ru", "theme": "system"}', encoding="utf-8")
        self.proc: subprocess.Popen[bytes] | None = None
        self.events: list[dict[str, Any]] = []
        self._responses: dict[int, dict[str, Any]] = {}
        self._cv = threading.Condition()
        self._next = 1
        self.stderr_lines: list[str] = []
        self.start()

    def start(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "analyst.service"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=self.env, cwd=str(self.root),
        )
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self) -> None:
        assert self.proc and self.proc.stdout
        for raw in self.proc.stdout:
            msg = json.loads(raw)
            with self._cv:
                if "id" in msg and msg["id"] is not None:
                    self._responses[msg["id"]] = msg
                elif msg.get("method") == "event":
                    self.events.append(msg["params"])
                else:
                    self._responses[None] = msg  # type: ignore[index]
                self._cv.notify_all()

    def _read_err(self) -> None:
        assert self.proc and self.proc.stderr
        for raw in self.proc.stderr:
            self.stderr_lines.append(raw.decode("utf-8", "replace"))

    def send_raw(self, data: bytes) -> None:
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def send(self, method: str, params: dict[str, Any] | None = None) -> int:
        i = self._next
        self._next += 1
        self.send_raw(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}, ensure_ascii=False).encode("utf-8") + b"\n")
        return i

    def wait(self, i: int | None, timeout: float = 30) -> dict[str, Any]:
        end = time.time() + timeout
        with self._cv:
            while i not in self._responses:
                left = end - time.time()
                if left <= 0:
                    raise TimeoutError(f"нет ответа на {i}")
                if self.proc and self.proc.poll() is not None and i not in self._responses:
                    time.sleep(0.2)
                    if i not in self._responses:
                        raise RuntimeError("служба остановилась: " + "".join(self.stderr_lines)[-600:])
                self._cv.wait(min(left, 0.3))
            return self._responses.pop(i)

    def raw(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> dict[str, Any]:
        return self.wait(self.send(method, params), timeout)

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> Any:
        msg = self.raw(method, params, timeout)
        if "error" in msg:
            raise RpcFailure(msg["error"]["data"])
        return msg["result"]

    def op(self, method: str, params: dict[str, Any] | None = None, op_id: str | None = None, timeout: float = 30) -> Any:
        return self.call(method, {**(params or {}), "opId": op_id or f"op-{uuid.uuid4().hex[:10]}"}, timeout)

    def wait_event(self, pred, timeout: float = 30) -> dict[str, Any]:
        end = time.time() + timeout
        with self._cv:
            while True:
                for e in self.events:
                    if pred(e):
                        return e
                left = end - time.time()
                if left <= 0:
                    raise TimeoutError("нет нужного события")
                self._cv.wait(min(left, 0.2))

    def job(self, job: str, timeout: float = 120) -> dict[str, Any]:
        return self.wait_event(lambda e: e["type"] == "job.done" and e["job"] == job, timeout)

    def kill(self) -> None:
        assert self.proc
        self.proc.kill()
        self.proc.wait()

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                assert self.proc.stdin
                self.proc.stdin.close()
                self.proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                self.proc.kill()

    def restart(self) -> None:
        self.close()
        self.events.clear()
        self.stderr_lines.clear()
        self.start()

    def stderr(self) -> str:
        time.sleep(0.1)
        return "".join(self.stderr_lines)
