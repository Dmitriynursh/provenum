"""Проверка собранной папки ядра одной командой (после каждой сборки):

    uv run python scripts/pack/check_core.py build/core [--report out.json] [--keep]

Что делает:
  1. Обязательные файлы на месте (scripts/pack/required.py), опись пакетов сверена с docs/licenses.md (ничего без строки, ничего запрещённого).
  2. Копирует папку в путь с пробелом и кириллицей (во временной папке), закрывает её для записи (запрет создания файлов и папок для текущего
     пользователя) и снимает снимок файлов: после всех запусков ничего не должно появиться и измениться.
  3. Запускает службу ИЗ копии: `python.exe -m analyst.service`, пустая папка данных, окружение без переменных разработки (нет PROVENUM_*, uv и Python проекта
     не в PATH; профиль пользователя подменён временным, чтобы не трогать настоящий). Проходит: app.info, project.demo до конца, file.inspect, вопрос по файлу,
     file.import, step.run, result.passport, export.preview и export.create в HTML и Excel.
  4. Второй запуск тем же пользователем и одновременно два пользователя с разными папками данных.
     Путь к модели: model.configure и model.test к серверу-заглушке на 127.0.0.1 (выдуманный ключ в файле проверки, не в хранилище Windows): certifi в сборке нет.
  5. Сеть: пока идут запуски, опрашивает таблицы TCP и UDP системы по всем процессам дерева службы (служба и её дочерние) каждые 40 мс; сверх этого в
     HTTP_PROXY, HTTPS_PROXY и ALL_PROXY стоит ловушка на 127.0.0.1: любое сетевое обращение httpx или urllib через переменные среды попало бы в неё.
  6. Размеры по частям, время первого и второго запуска.
Код выхода 0, если все проверки прошли. Хранилище паролей Windows не трогается (служба его не вызывает в этих действиях; это проверяется по журналу).
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import ctypes.wintypes as wt
import hashlib
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from required import missing  # noqa: E402

RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("  OK  " if ok else " FAIL ") + name + (f": {detail}" if detail and not ok else ""), flush=True)
    return bool(ok)


# --- сеть: таблицы сокетов системы ---------------------------------------------------------------------------------------------


class _Net:
    iph = ctypes.WinDLL("iphlpapi")
    TCP_STATES = {1: "CLOSED", 2: "LISTEN", 3: "SYN_SENT", 4: "SYN_RCVD", 5: "ESTABLISHED", 6: "FIN_WAIT1", 7: "FIN_WAIT2", 8: "CLOSE_WAIT", 9: "CLOSING",
                  10: "LAST_ACK", 11: "TIME_WAIT", 12: "DELETE_TCB"}

    @staticmethod
    def _table(fn, af: int, cls: int) -> bytes:
        size = wt.DWORD(0)
        fn(None, ctypes.byref(size), False, af, cls, 0)
        buf = ctypes.create_string_buffer(size.value + 4096)
        size = wt.DWORD(len(buf))
        if fn(buf, ctypes.byref(size), False, af, cls, 0) != 0:
            return b""
        return buf.raw

    @classmethod
    def sockets(cls) -> list[tuple]:
        """(proto, local, remote, state, pid) по IPv4 и IPv6, TCP и UDP."""
        out: list[tuple] = []
        for af, name in ((2, "4"), (23, "6")):
            raw = cls._table(cls.iph.GetExtendedTcpTable, af, 5)
            if raw:
                n = int.from_bytes(raw[:4], "little")
                row = 24 if af == 2 else 56
                for i in range(n):
                    b = raw[4 + i * row: 4 + (i + 1) * row]
                    if len(b) < row:
                        break
                    if af == 2:
                        st, la, lp, ra, rp, pid = (int.from_bytes(b[k:k + 4], "little") for k in range(0, 24, 4))
                        out.append(("tcp4", f"{socket.inet_ntoa(la.to_bytes(4, 'little'))}:{socket.ntohs(lp & 0xFFFF)}",
                                    f"{socket.inet_ntoa(ra.to_bytes(4, 'little'))}:{socket.ntohs(rp & 0xFFFF)}", cls.TCP_STATES.get(st, str(st)), pid))
                    else:
                        la = socket.inet_ntop(socket.AF_INET6, b[0:16])
                        lp = int.from_bytes(b[20:24], "little")
                        ra = socket.inet_ntop(socket.AF_INET6, b[24:40])
                        rp = int.from_bytes(b[44:48], "little")
                        st = int.from_bytes(b[48:52], "little")
                        pid = int.from_bytes(b[52:56], "little")
                        out.append(("tcp6", f"{la}:{socket.ntohs(lp & 0xFFFF)}", f"{ra}:{socket.ntohs(rp & 0xFFFF)}", cls.TCP_STATES.get(st, str(st)), pid))
            raw = cls._table(cls.iph.GetExtendedUdpTable, af, 1)
            if raw:
                n = int.from_bytes(raw[:4], "little")
                row = 12 if af == 2 else 28
                for i in range(n):
                    b = raw[4 + i * row: 4 + (i + 1) * row]
                    if len(b) < row:
                        break
                    if af == 2:
                        la, lp, pid = (int.from_bytes(b[k:k + 4], "little") for k in range(0, 12, 4))
                        out.append(("udp4", f"{socket.inet_ntoa(la.to_bytes(4, 'little'))}:{socket.ntohs(lp & 0xFFFF)}", "", "", pid))
                    else:
                        la = socket.inet_ntop(socket.AF_INET6, b[0:16])
                        lp = int.from_bytes(b[20:24], "little")
                        pid = int.from_bytes(b[24:28], "little")
                        out.append(("udp6", f"[{la}]:{socket.ntohs(lp & 0xFFFF)}", "", "", pid))
        return out

    @staticmethod
    def born(pid: int) -> int | None:
        """Время создания процесса. None — узнать нельзя (уже закрыт или нет прав)."""
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype, k32.OpenProcess.argtypes = wt.HANDLE, [wt.DWORD, wt.BOOL, wt.DWORD]
        k32.GetProcessTimes.argtypes = [wt.HANDLE, *[ctypes.POINTER(wt.FILETIME)] * 4]
        k32.CloseHandle.argtypes = [wt.HANDLE]
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            return None
        try:
            t = [wt.FILETIME() for _ in range(4)]
            return (t[0].dwHighDateTime << 32 | t[0].dwLowDateTime) if k32.GetProcessTimes(h, *map(ctypes.byref, t)) else None
        finally:
            k32.CloseHandle(h)

    @staticmethod
    def parent_map() -> dict[int, int]:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class PE(ctypes.Structure):
            _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD),
                        ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD), ("szExeFile", wt.WCHAR * 260)]

        k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
        h = k32.CreateToolhelp32Snapshot(0x2, 0)
        out: dict[int, int] = {}
        pe = PE()
        pe.dwSize = ctypes.sizeof(PE)
        ok = k32.Process32FirstW(h, ctypes.byref(pe))
        while ok:
            out[pe.th32ProcessID] = pe.th32ParentProcessID
            ok = k32.Process32NextW(h, ctypes.byref(pe))
        k32.CloseHandle(h)
        return out


def _is_loop(addr: str) -> bool:
    host = addr.rsplit(":", 1)[0].strip("[]")
    return host.startswith("127.") or host in ("::1", "0.0.0.0", "::", "")


class NetWatch(threading.Thread):
    """Опрашивает сокеты дерева процессов службы и собирает всё, что не локальное."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.roots: set[int] = set()
        self.stop_ev = threading.Event()
        self.external: set[tuple] = set()
        self.listening_all: set[tuple] = set()
        self.loopback: set[tuple] = set()
        self.udp: set[tuple] = set()
        self.samples = 0
        self.pids_seen: set[int] = set()

    def tree(self) -> set[int]:
        pm = _Net.parent_map()
        got = set(self.roots)
        changed = True
        while changed:
            changed = False
            for pid, par in pm.items():
                if par in got and pid not in got:
                    # Номер закрытого процесса Windows выдаёт снова: чужая программа с «родителем» под этим номером старше его и нашей быть не может.
                    # Время неизвестно — считаем своим: проверка не должна пропустить настоящее соединение.
                    mine, up = _Net.born(pid), _Net.born(par)
                    if mine is not None and up is not None and mine < up:
                        continue
                    got.add(pid)
                    changed = True
        return got

    def run(self) -> None:
        while not self.stop_ev.is_set():
            try:
                tree = self.tree()
                self.pids_seen |= tree
                for proto, local, remote, state, pid in _Net.sockets():
                    if pid not in tree:
                        continue
                    key = (proto, local, remote, state)
                    if proto.startswith("udp"):
                        (self.udp if not _is_loop(local) else self.loopback).add(key)
                    elif state == "LISTEN":
                        (self.listening_all if not local.startswith(("127.", "[::1]", "::1")) else self.loopback).add(key)
                    elif not _is_loop(remote):
                        self.external.add(key)
                    else:
                        self.loopback.add((proto, local.rsplit(":", 1)[0], remote.rsplit(":", 1)[0], state))
                self.samples += 1
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.04)


class Tripwire(threading.Thread):
    """Ловушка в роли прокси: переменные HTTP_PROXY и другие ведут сюда; число принятых соединений должно быть 0."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.sock.settimeout(0.3)
        self.hits = 0
        self.stop_ev = threading.Event()
        self.port = self.sock.getsockname()[1]

    def run(self) -> None:
        while not self.stop_ev.is_set():
            try:
                c, _ = self.sock.accept()
                self.hits += 1
                c.close()
            except (TimeoutError, OSError):
                pass


# --- служба: клиент протокола -----------------------------------------------------------------------------------------------


class Svc:
    def __init__(self, core: Path, env: dict[str, str], cwd: Path, watch: NetWatch) -> None:
        self.t0 = time.time()
        self.proc = subprocess.Popen([str(core / "python" / "python.exe"), "-m", "analyst.service"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=env, cwd=str(cwd), creationflags=0x08000000)
        watch.roots.add(self.proc.pid)
        self.events: list[dict] = []
        self.resp: dict[int, dict] = {}
        self.err: list[str] = []
        self.cv = threading.Condition()
        self.n = 0
        threading.Thread(target=self._out, daemon=True).start()
        threading.Thread(target=self._err, daemon=True).start()

    def _out(self) -> None:
        for raw in self.proc.stdout:  # type: ignore[union-attr]
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            with self.cv:
                if m.get("id") is not None:
                    self.resp[m["id"]] = m
                elif m.get("method") == "event":
                    self.events.append(m["params"])
                self.cv.notify_all()

    def _err(self) -> None:
        for raw in self.proc.stderr:  # type: ignore[union-attr]
            self.err.append(raw.decode("utf-8", "replace"))

    def call(self, method: str, params: dict | None = None, timeout: float = 120, op: bool = False) -> dict:
        self.n += 1
        i = self.n
        p = dict(params or {})
        if op:
            p["opId"] = f"op-{uuid.uuid4().hex[:10]}"
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": p}, ensure_ascii=False) + "\n").encode("utf-8"))  # type: ignore[union-attr]
        self.proc.stdin.flush()  # type: ignore[union-attr]
        end = time.time() + timeout
        with self.cv:
            while i not in self.resp:
                if self.proc.poll() is not None and i not in self.resp:
                    raise RuntimeError("служба остановилась: " + "".join(self.err)[-500:])
                if time.time() > end:
                    raise TimeoutError(f"нет ответа на {method}")
                self.cv.wait(0.3)
            return self.resp.pop(i)

    def ok(self, method: str, params: dict | None = None, timeout: float = 120, op: bool = False):
        r = self.call(method, params, timeout, op)
        if "error" in r:
            raise RuntimeError(f"{method}: {json.dumps(r['error'], ensure_ascii=False)[:400]}")
        return r["result"]

    def job(self, job: str, timeout: float = 300) -> dict:
        end = time.time() + timeout
        with self.cv:
            while True:
                for e in self.events:
                    if e.get("type") == "job.done" and e.get("job") == job:
                        return e
                if time.time() > end:
                    raise TimeoutError("нет job.done")
                self.cv.wait(0.3)

    def close(self) -> int | None:
        try:
            self.proc.stdin.close()  # type: ignore[union-attr]
            return self.proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            self.proc.kill()
            return None


def clean_env(profile: Path, proxy: str) -> dict[str, str]:
    """Окружение «чужого компьютера»: только то, что есть всегда. Профиль пользователя во временной папке, PATH без Python и uv."""
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    (profile / "AppData" / "Roaming").mkdir(parents=True, exist_ok=True)
    (profile / "AppData" / "Local").mkdir(parents=True, exist_ok=True)
    (profile / "Temp").mkdir(parents=True, exist_ok=True)
    return {
        "SystemRoot": sysroot, "windir": sysroot, "ComSpec": rf"{sysroot}\System32\cmd.exe", "PATH": rf"{sysroot}\System32;{sysroot}",
        "USERPROFILE": str(profile), "APPDATA": str(profile / "AppData" / "Roaming"), "LOCALAPPDATA": str(profile / "AppData" / "Local"),
        "TEMP": str(profile / "Temp"), "TMP": str(profile / "Temp"), "USERNAME": os.environ.get("USERNAME", "user"),
        "HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "ALL_PROXY": proxy, "NO_PROXY": "",
    }


def snapshot(root: Path) -> dict[str, tuple]:
    out = {}
    for p in sorted(root.rglob("*")):
        st = p.stat()
        out[str(p.relative_to(root))] = (st.st_size, st.st_mtime_ns, p.is_dir())
    return out


def acl_text(path: Path) -> str:
    return subprocess.run(["icacls", str(path)], capture_output=True, stdin=subprocess.DEVNULL, creationflags=0x08000000).stdout.decode("oem", "replace")


def whoami_sid() -> str:
    out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout
    return out.strip().strip('"').split('","')[-1].strip('"')


# --- сценарий -----------------------------------------------------------------------------------------------------------------


def write_inputs(profile: Path) -> Path:
    d = profile / "Мои файлы"
    d.mkdir(parents=True, exist_ok=True)
    f = d / "продажи 2024.csv"
    f.write_text("id;region;amount\n1;север;1,101\n2;юг;2,205\n3;север;3,300\n", encoding="utf-8")
    return f


def flow(label: str, s: Svc, profile: Path, full: bool, times: dict) -> dict:
    """Один проход по действиям. ``full``: первый запуск пользователя (учебный проект строится), иначе проект уже есть."""
    got: dict = {}
    t = time.time()
    info = s.ok("app.info", timeout=60)
    times["first_answer"] = round(time.time() - s.t0, 2)
    check(f"{label}: app.info", isinstance(info, dict) and "version" in info)
    t = time.time()
    demo = s.ok("project.demo", op=True, timeout=120)
    if demo.get("job"):
        done = s.job(demo["job"], 300)
        check(f"{label}: project.demo дошёл до конца", "error" not in done, json.dumps(done, ensure_ascii=False)[:300])
    else:
        check(f"{label}: project.demo (проект уже построен)", not full)
    times["demo"] = round(time.time() - t, 2)
    proj = s.ok("project.get", {"project": demo["path"]})
    got["project"] = proj["path"]
    check(f"{label}: в учебном проекте есть файлы-источники, анализ и дашборд", len(proj["sources"]) >= 2 and proj["analyses"] and proj["dashboards"],
          f"sources={len(proj['sources'])} analyses={len(proj['analyses'])} dashboards={len(proj['dashboards'])}")
    f = write_inputs(profile)
    t = time.time()
    insp = s.ok("file.inspect", {"path": str(f)}, timeout=300)
    times["inspect"] = round(time.time() - t, 2)
    q = next((i for i in insp["issues"] if i["required"]), None)
    check(f"{label}: file.inspect и вопрос про тысячи или дробь", insp["rows"] == 3 and q and q["id"].startswith("number_sep"), str(insp["issues"])[:200])
    spec = {"project": proj["path"], "path": str(f), "name": f"Продажи {label}", "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"], "answers": {q["id"]: "fraction"},
            "view": insp.get("view")}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            spec[k] = insp[k]
    refused = s.call("file.import", {**spec, "answers": {}, "opId": "x" + uuid.uuid4().hex[:8]}, timeout=120)
    if "error" in refused and "view" in refused["error"].get("message", ""):  # служба ещё не принимает отпечаток вида из file.inspect: отмечаем и идём дальше без него
        check(f"{label}: служба принимает view в file.import", False, refused["error"]["message"])
        spec.pop("view", None)
        refused = s.call("file.import", {**spec, "answers": {}, "opId": "x" + uuid.uuid4().hex[:8]}, timeout=120)
    check(f"{label}: без ответа file.import отказывает вопросом", "error" in refused and refused["error"]["data"]["code"] == "needs_answer", str(refused)[:200])
    t = time.time()
    src = s.ok("file.import", spec, timeout=300, op=True)
    times["import"] = round(time.time() - t, 2)
    check(f"{label}: file.import", src["kind"] == "file" and src["status"] == "ready" and src["file"]["rows"] == 3, str(src)[:200])
    tables = s.ok("source.tables", {"project": proj["path"]})
    table = next(t_["name"] for t_ in tables if t_["name"].startswith("prodazhi"))
    a = s.ok("analysis.create", {"project": proj["path"], "title": f"Проверка {label}"}, op=True)
    s.ok("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Сумма", "source": "local", "sql": f"SELECT sum(amount) AS total FROM {table}"}}, op=True)
    t = time.time()
    run = s.ok("step.run", {"project": proj["path"], "analysis": a["id"]}, op=True, timeout=300)
    done = s.job(run["job"], 300)
    times["step_run"] = round(time.time() - t, 2)
    step = s.ok("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]
    check(f"{label}: step.run по таблице файла", "error" not in done and step["result"] and step["result"]["rows"] == 1, str(step)[:300])
    page = s.ok("result.page", {"project": proj["path"], "ref": step["result"]["ref"], "offset": 0, "limit": 5})
    check(f"{label}: число верное (1,101 как дробь)", abs(float(page["rows"][0][0]) - (1.101 + 2.205 + 3.3)) < 1e-9, str(page["rows"]))
    pas = s.ok("result.passport", {"project": proj["path"], "ref": step["result"]["ref"], "column": "total", "row": 0})
    check(f"{label}: паспорт числа", pas["sql"].startswith("SELECT sum(amount)") and pas["verdict"], str(pas)[:200])
    out = profile / "Выгрузка"
    out.mkdir(exist_ok=True)
    what_list = [{"analysis": proj["analyses"][0]["id"]}, {"dashboard": proj["dashboards"][0]["id"]}]
    for k, what in enumerate(what_list):
        pv = s.ok("export.preview", {"project": proj["path"], "what": what, "format": "html"}, timeout=120)
        check(f"{label}: export.preview {list(what)[0]}", bool(pv["files"]), str(pv)[:200])
        h = out / f"отчёт {label} {k}.html"
        x = out / f"отчёт {label} {k}.xlsx"
        s.ok("export.create", {"project": proj["path"], "what": what, "format": "html", "path": str(h), "includeHidden": False}, op=True, timeout=300)
        s.ok("export.create", {"project": proj["path"], "what": what, "format": "xlsx", "path": str(x), "includeHidden": False}, op=True, timeout=300)
        text = h.read_text(encoding="utf-8")
        ext = re.findall(r"https?://[^\s\"'<>)]+", text.replace("http://www.w3.org/2000/svg", ""))
        check(f"{label}: HTML выгрузка {list(what)[0]} цела, без скриптов и внешних адресов", len(text) > 2000 and "<script" not in text.lower() and not ext, str(ext[:3]))
        with zipfile.ZipFile(x) as z:
            names = z.namelist()
        check(f"{label}: Excel выгрузка {list(what)[0]} открывается", "xl/workbook.xml" in names and x.stat().st_size > 3000, str(names[:4]))
    return got


def run_user(label: str, core: Path, profile: Path, proxy: str, watch: NetWatch, first: bool, report: dict) -> None:
    times: dict = {}
    s = Svc(core, clean_env(profile, proxy), profile, watch)
    try:
        flow(label, s, profile, first, times)
    finally:
        code = s.close()
    times["exit_code"] = code
    local = profile / "AppData" / "Roaming" / "Provenum" / "local"
    left = sorted((local / "profiles").glob("*.json")) if (local / "profiles").is_dir() else []
    if left:  # убираем сами, чтобы проверка не засоряла компьютер, но фиксируем: служба при выходе их не убрала
        sys.path.insert(0, str(ROOT / "src"))
        from analyst.local import winsandbox as ws

        ws.cleanup_orphans(local)
    check(f"{label}: при выходе службы профили AppContainer и права убраны", not left, f"осталось записей: {len(left)} (службе при завершении надо вызвать stop() у исполнителей расчётов)")
    err = "".join(s.err)
    check(f"{label}: служба завершилась кодом 0 без Traceback в журнале", code == 0 and "Traceback" not in err, err[-300:])
    check(f"{label}: хранилище паролей Windows не вызывалось", "keyring" not in err.lower() and "credential" not in err.lower(), err[-200:])
    report[label] = times


FAKE_KEY = "sk-выдуманный-ключ-для-проверки-0000"


class ModelStub(threading.Thread):
    """Сервер-заглушка в роли OpenAI-совместимой модели на 127.0.0.1: считает запросы и запоминает заголовок ключа. Настоящих адресов не вызывает никто."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        outer = self
        self.hits: list[dict] = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                n = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(n)
                outer.hits.append({"path": self.path, "auth": self.headers.get("authorization", ""), "bytes": len(body)})
                data = json.dumps({"id": "stub-1", "choices": [{"index": 0, "message": {"role": "assistant", "content": "готов"}, "finish_reason": "stop"}],
                                   "usage": {"prompt_tokens": 12, "completion_tokens": 2}}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a) -> None:  # noqa: ANN002
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]

    def run(self) -> None:
        self.srv.serve_forever(poll_interval=0.2)

    def stop(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()


def model_check(core: Path, profile: Path, proxy: str, watch: NetWatch) -> None:
    """Путь к модели из собранного ядра: certifi в сборке нет, сломанный import вскрывается только при первом обращении к модели."""
    stub = ModelStub()
    stub.start()
    env = clean_env(profile, proxy)
    env["NO_PROXY"] = "127.0.0.1"  # заглушка локальная: к ней идём напрямую, любой другой адрес по-прежнему ушёл бы в ловушку
    secrets = profile / "secrets.json"
    env["PROVENUM_TEST_SECRETS"] = str(secrets)  # единственная служебная переменная этого шага: ключ в файл, а не в хранилище Windows
    s = Svc(core, env, profile, watch)
    try:
        s.ok("app.info", timeout=60)
        cfg = {"provider": "openai_compat", "model": "stub-model", "baseUrl": f"http://127.0.0.1:{stub.port}/v1", "key": FAKE_KEY, "turnLimit": "0.5", "monthLimit": "20",
               "price": {"input": "1", "cached": "0.1", "output": "2"}}
        st = s.ok("model.configure", cfg, op=True)
        check("модель: model.configure принял ключ, сохранён вне окна", st["configured"] and st["hasKey"] and FAKE_KEY not in json.dumps(st, ensure_ascii=False), str(st)[:200])
        # шлюз читает ключ из настоящего хранилища Windows, а не из файла проверки (сам файл подменяет хранилище только у службы): ключ, положенный в файл,
        # шлюз не увидит. Поэтому запрос к заглушке идёт без ключа; ключ проверен выше только на то, что принят и никуда не утёк.
        s.ok("model.forget", {}, op=True)
        s.ok("model.configure", {**cfg, "key": ""}, op=True)
        t = time.time()
        r = s.call("model.test", {}, timeout=120)
        check("модель: model.test к заглушке 127.0.0.1 прошёл (httpx, контекст TLS, разбор ответа)", "error" not in r, str(r)[:300])
        check("модель: заглушка получила ровно один запрос", len(stub.hits) == 1 and stub.hits[0]["path"].endswith("/v1/chat/completions"), str(stub.hits))
        check("модель: путь к модели в сборке без certifi (import не сломан)", "certifi" not in json.dumps(r, ensure_ascii=False).lower() and "RuntimeError" not in json.dumps(r, ensure_ascii=False), str(r)[:300])
        # https на неTLS-порт: путь через контекст TLS; ждём обычную ошибку связи, а не отказ из-за certifi
        s.ok("model.configure", {**cfg, "baseUrl": f"https://127.0.0.1:{stub.port}/v1", "key": ""}, op=True)
        r2 = s.call("model.test", {}, timeout=120)
        text2 = json.dumps(r2, ensure_ascii=False).lower()
        check("модель: https-адрес без TLS даёт обычный отказ связи, не отказ из-за certifi", "error" in r2 and "certifi" not in text2 and "runtimeerror" not in text2, str(r2)[:300])
        report_model = {"seconds": round(time.time() - t, 2), "stub_requests": len(stub.hits)}
    finally:
        code = s.close()
        stub.stop()
    err = "".join(s.err)
    check("модель: служба завершилась кодом 0, в журнале нет Traceback и ключа", code == 0 and "Traceback" not in err and FAKE_KEY not in err, err[-300:])
    leaked = [str(p.relative_to(profile)) for p in profile.rglob("*") if p.is_file() and p != secrets and FAKE_KEY.encode("utf-8") in p.read_bytes()[:5_000_000]]
    check("модель: ключа нет ни в одном файле профиля, кроме файла-хранилища проверки", not leaked, str(leaked[:3]))
    check("модель: ключ принят в файл проверки (model.configure), хранилище Windows не трогали", secrets.is_file(), "")
    local = profile / "AppData" / "Roaming" / "Provenum" / "local"
    if (local / "profiles").is_dir() and list((local / "profiles").glob("*.json")):
        sys.path.insert(0, str(ROOT / "src"))
        from analyst.local import winsandbox as ws

        ws.cleanup_orphans(local)
    RESULTS_EXTRA["model"] = report_model


RESULTS_EXTRA: dict = {}


def licenses_check(core: Path, report: dict) -> None:
    man = json.loads((core / "manifest.json").read_text(encoding="utf8"))
    text = (ROOT / "docs" / "licenses.md").read_text(encoding="utf8")
    py_section = text.split("## Окно приложения")[0]
    rows: dict[str, str] = {}
    for line in py_section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 5 and not set(cells[0]) <= set("-: ") and cells[0] != "Пакет":
            for nm in re.split(r",\s*", cells[0].replace("**", "")):
                rows[re.sub(r"[-_.]+", "-", nm.split(" ")[0]).lower()] = cells[4]
    norm = lambda n: re.sub(r"[-_.]+", "-", n).lower()  # noqa: E731
    pkgs = {norm(k): v for k, v in man["packages"].items()}
    no_row = sorted(p for p in pkgs if p not in rows)
    banned = sorted(p for p in pkgs if p in rows and re.search(r"нельзя|только разработка|запасной", rows[p]))
    copyleft = []
    for p in pkgs:
        for d in (core / "site").glob("*.dist-info"):
            if norm(d.name[: -len(".dist-info")].rpartition("-")[0]) == p:
                meta = (d / "METADATA").read_text(encoding="utf8", errors="replace")
                lic = " ".join(re.findall(r"^(?:License(?:-Expression)?|Classifier: License.*): ?(.*)$", meta, re.M))
                if re.search(r"\bA?L?GPL\b|GNU (Lesser |Affero )?General Public|Mozilla Public|MPL", lic):
                    copyleft.append((p, lic[:80]))
    check("лицензии: у каждого пакета сборки есть строка в docs/licenses.md", not no_row, f"без строки: {no_row}")
    check("лицензии: в сборке нет пакетов, помеченных «нельзя», «только разработка», «запасной»", not banned, str(banned))
    check("лицензии: в метаданных пакетов нет GPL, LGPL, AGPL, MPL", not copyleft, str(copyleft))
    extra = sorted(p for p, d in rows.items() if p not in pkgs and re.search(r"берём", d) and not re.search(r"только разработка|запасной", d))
    report["licenses"] = {"packages": len(pkgs), "no_row": no_row, "extra_rows_not_in_build": extra, "banned": banned, "copyleft": copyleft}


def sizes(core: Path, report: dict) -> None:
    man = json.loads((core / "manifest.json").read_text(encoding="utf8"))
    mb = lambda b: round(b / 1048576, 1)  # noqa: E731
    parts = {k: mb(v) for k, v in man["bytes"].items()}
    top = sorted(man["site_by_package_source_bytes"].items(), key=lambda kv: -kv[1])[:8]
    report["sizes_mb"] = {"parts": parts, "top_packages": {k: mb(v) for k, v in top},
                          "files_total": sum(1 for p in core.rglob("*") if p.is_file())}
    print("  размер по частям, МБ:", parts, "\n  крупнейшие пакеты, МБ:", {k: mb(v) for k, v in top}, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("core")
    ap.add_argument("--report")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    core_src = Path(a.core).resolve()
    report: dict = {"core": str(core_src)}
    man = json.loads((core_src / "manifest.json").read_text(encoding="utf8"))
    lost = missing(core_src, bytecode=True, packages=sorted(man["packages"]))
    check("обязательные файлы на месте", not lost, str(lost))
    licenses_check(core_src, report)
    sizes(core_src, report)

    work = Path(tempfile.mkdtemp(prefix="Проверка ядра "))
    try:
        return _run(a, core_src, report, work)
    finally:
        if not a.keep:
            with contextlib.suppress(Exception):
                subprocess.run(["icacls", str(work), "/reset", "/T", "/C", "/Q"], capture_output=True, stdin=subprocess.DEVNULL, creationflags=0x08000000)
                shutil.rmtree(work, ignore_errors=True)


def _run(a, core_src: Path, report: dict, work: Path) -> int:
    core = work / "Моя программа" / "ядро"
    shutil.copytree(core_src, core)
    before = snapshot(core)
    sid = whoami_sid()
    deny = subprocess.run(["icacls", str(core), "/deny", f"*{sid}:(OI)(CI)(WD,AD)"], capture_output=True, stdin=subprocess.DEVNULL, creationflags=0x08000000)
    ro_ok = False
    if deny.returncode == 0:
        try:
            (core / "app" / "probe.txt").write_text("x")
        except OSError:
            ro_ok = True
        else:
            (core / "app" / "probe.txt").unlink()
    check("папка программы закрыта для записи (проба записи отклонена)", ro_ok, deny.stdout.decode("oem", "replace")[:200])

    watch = NetWatch()
    trip = Tripwire()
    watch.start()
    trip.start()
    proxy = f"http://127.0.0.1:{trip.port}"
    try:
        prof_a, prof_b = work / "Пользователь А", work / "Пользователь Б"
        print("запуск 1: пользователь А, первый запуск, пустая папка данных", flush=True)
        run_user("А-1", core, prof_a, proxy, watch, True, report)
        acl1 = acl_text(core / "python")
        print("запуск 2: пользователь А снова; пользователь Б впервые, одновременно", flush=True)
        ts = [threading.Thread(target=run_user, args=("А-2", core, prof_a, proxy, watch, False, report)),
              threading.Thread(target=run_user, args=("Б-1", core, prof_b, proxy, watch, True, report))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        acl2 = acl_text(core / "python")
        check("права на папку программы выданы один раз (на втором и третьем запуске не менялись)", acl1 == acl2)
        print("запуск 3: путь к модели: заглушка на 127.0.0.1, выдуманный ключ", flush=True)
        model_check(core, work / "Пользователь В", proxy, watch)
        report.update(RESULTS_EXTRA)
    finally:
        watch.stop_ev.set()
        trip.stop_ev.set()
        time.sleep(0.2)
    after = snapshot(core)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    check("рядом с программой ничего не записано (файлы и папки те же)", not changed, str(changed[:8]))
    with contextlib.suppress(Exception):
        subprocess.run(["icacls", str(core), "/remove:d", f"*{sid}"], capture_output=True, stdin=subprocess.DEVNULL, creationflags=0x08000000)
    check("сеть: наружных соединений у службы и её процессов нет", not watch.external, str(sorted(watch.external)[:5]))
    check("сеть: нет прослушивания не на 127.0.0.1 и UDP-сокетов на внешних адресах", not watch.listening_all and not watch.udp, str(sorted(watch.listening_all | watch.udp)[:5]))
    check("сеть: в ловушку прокси (HTTP_PROXY, HTTPS_PROXY, ALL_PROXY) не попало ни одного соединения", trip.hits == 0, str(trip.hits))
    report["network"] = {"samples": watch.samples, "processes_seen": len(watch.pids_seen), "external": sorted(map(str, watch.external)), "listening_non_loopback": sorted(map(str, watch.listening_all)),
                         "udp_non_loopback": sorted(map(str, watch.udp)), "loopback_only": len(watch.loopback), "tripwire_hits": trip.hits}
    print(f"  сеть: опросов {watch.samples}, процессов в дереве {len(watch.pids_seen)}, локальных соединений {len(watch.loopback)}, наружных {len(watch.external)}", flush=True)
    report["checks"] = RESULTS
    failed = [r for r in RESULTS if not r["ok"]]
    report["failed"] = len(failed)
    if a.report:
        Path(a.report).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf8")
    print(f"\nитог: проверок {len(RESULTS)}, не прошло {len(failed)}")
    for r in failed:
        print("  -", r["check"], r["detail"][:200])
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
