"""Изоляция процесса на Windows: AppContainer и Job Object через ctypes.

Одна операция «запуск»: создаётся профиль AppContainer, выдаются права на папки, процесс стартует приостановленным, попадает
в Job Object и только потом получает ход. Одна операция «снятие»: процесс завершается, профиль удаляется, права снимаются.
Профиль живёт ровно столько, сколько ``Sandbox``; если программу убили, ``cleanup_orphans`` убирает оставшееся при следующем запуске.

Связь с родителем только через два анонимных канала (stdin и stdout процесса); stderr пишется в файл в рабочей папке сеанса.
Без прав администратора. Права выдаёт ``icacls`` только на папки, которые назвал вызывающий.
"""

from __future__ import annotations

import contextlib
import shutil
import ctypes
import ctypes.wintypes as wt
import json
import os
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

# Группа «ALL APPLICATION PACKAGES»: в токене любого AppContainer. Нужна для папки программы (читать и исполнять).
ALL_APP_PACKAGES = "S-1-15-2-1"

_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_SUSPENDED = 0x00000004
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_CREATE_NO_WINDOW = 0x08000000
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
_STARTF_USESTDHANDLES = 0x100
_JOB_EXTENDED_LIMIT = 9
_JOB_UI_RESTRICTIONS = 4
_LIMIT_ACTIVE_PROCESS = 0x8
_LIMIT_PROCESS_MEMORY = 0x100
_LIMIT_KILL_ON_CLOSE = 0x2000
_UILIMIT_ALL = 0x1FF
_HANDLE_FLAG_INHERIT = 1
_CREATE_ALWAYS = 2
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_RW = 3
_STILL_ACTIVE = 259


class SandboxError(RuntimeError):
    """Изоляцию создать не удалось (причина в тексте)."""


if IS_WINDOWS:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    uenv = ctypes.WinDLL("userenv", use_last_error=True)
    LPVOID = ctypes.c_void_p
    PSID = ctypes.c_void_p

    class _SA(ctypes.Structure):
        _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", LPVOID), ("bInheritHandle", wt.BOOL)]

    class _SIDATTR(ctypes.Structure):
        _fields_ = [("Sid", PSID), ("Attributes", wt.DWORD)]

    class _SECCAP(ctypes.Structure):
        _fields_ = [("AppContainerSid", PSID), ("Capabilities", ctypes.POINTER(_SIDATTR)), ("CapabilityCount", wt.DWORD), ("Reserved", wt.DWORD)]

    class _SI(ctypes.Structure):
        _fields_ = [
            ("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
            ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
            ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
            ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD), ("lpReserved2", LPVOID),
            ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE), ("hStdError", wt.HANDLE),
        ]

    class _SIEX(ctypes.Structure):
        _fields_ = [("StartupInfo", _SI), ("lpAttributeList", LPVOID)]

    class _PI(ctypes.Structure):
        _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]

    class _IOC(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("a", "b", "c", "d", "e", "f")]

    class _BASIC(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wt.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD),
        ]

    class _EXT(ctypes.Structure):
        _fields_ = [("Basic", _BASIC), ("Io", _IOC), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class _UI(ctypes.Structure):
        _fields_ = [("UIRestrictionsClass", wt.DWORD)]

    def _sig(fn, restype, *argtypes):
        fn.restype, fn.argtypes = restype, list(argtypes)

    _sig(k32.CreateJobObjectW, wt.HANDLE, ctypes.POINTER(_SA), wt.LPCWSTR)
    _sig(k32.SetInformationJobObject, wt.BOOL, wt.HANDLE, ctypes.c_int, LPVOID, wt.DWORD)
    _sig(k32.AssignProcessToJobObject, wt.BOOL, wt.HANDLE, wt.HANDLE)
    _sig(k32.ResumeThread, wt.DWORD, wt.HANDLE)
    _sig(k32.TerminateProcess, wt.BOOL, wt.HANDLE, wt.UINT)
    _sig(k32.WaitForSingleObject, wt.DWORD, wt.HANDLE, wt.DWORD)
    _sig(k32.GetExitCodeProcess, wt.BOOL, wt.HANDLE, ctypes.POINTER(wt.DWORD))
    _sig(k32.CloseHandle, wt.BOOL, wt.HANDLE)
    _sig(k32.CreatePipe, wt.BOOL, ctypes.POINTER(wt.HANDLE), ctypes.POINTER(wt.HANDLE), ctypes.POINTER(_SA), wt.DWORD)
    _sig(k32.SetHandleInformation, wt.BOOL, wt.HANDLE, wt.DWORD, wt.DWORD)
    _sig(k32.CreateFileW, wt.HANDLE, wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(_SA), wt.DWORD, wt.DWORD, wt.HANDLE)
    _sig(k32.InitializeProcThreadAttributeList, wt.BOOL, LPVOID, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_size_t))
    _sig(k32.UpdateProcThreadAttribute, wt.BOOL, LPVOID, wt.DWORD, ctypes.c_size_t, LPVOID, ctypes.c_size_t, LPVOID, LPVOID)
    _sig(k32.DeleteProcThreadAttributeList, None, LPVOID)
    _sig(k32.CreateProcessW, wt.BOOL, wt.LPCWSTR, wt.LPWSTR, LPVOID, LPVOID, wt.BOOL, wt.DWORD, LPVOID, wt.LPCWSTR, LPVOID, ctypes.POINTER(_PI))
    _sig(k32.LocalFree, LPVOID, LPVOID)
    _sig(uenv.CreateAppContainerProfile, ctypes.c_long, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, LPVOID, wt.DWORD, ctypes.POINTER(PSID))
    _sig(uenv.DeriveAppContainerSidFromAppContainerName, ctypes.c_long, wt.LPCWSTR, ctypes.POINTER(PSID))
    _sig(uenv.DeleteAppContainerProfile, ctypes.c_long, wt.LPCWSTR)
    _sig(adv.ConvertSidToStringSidW, wt.BOOL, PSID, ctypes.POINTER(wt.LPWSTR))
    _sig(adv.FreeSid, LPVOID, PSID)


def _sid_str(sid) -> str:
    s = wt.LPWSTR()
    if not adv.ConvertSidToStringSidW(sid, ctypes.byref(s)):
        raise ctypes.WinError(ctypes.get_last_error())
    v = s.value
    k32.LocalFree(ctypes.cast(s, LPVOID))
    return v


def _icacls(args: list[str]) -> tuple[int, str]:
    r = subprocess.run(["icacls", *args], capture_output=True, stdin=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)  # ввод службы дочернему не отдаём
    return r.returncode, (r.stdout + r.stderr).decode("oem", errors="replace").strip()


def grant_all_app_packages(path: Path) -> None:
    """Один раз на папку программы: читать и исполнять может любой AppContainer (так устроен Program Files)."""
    rc, out = _icacls([str(path), "/grant", f"*{ALL_APP_PACKAGES}:(OI)(CI)RX", "/Q"])
    if rc != 0:
        raise SandboxError(f"не удалось выдать чтение папке программы: {out[:200]}")


@dataclass
class ProcessLimits:
    memory_bytes: int = 2 * 1024**3  # предел выделения памяти процессом (Job Object)
    active_processes: int = 1  # чужие процессы порождать нельзя


@dataclass
class Spawned:
    """Запущенный процесс: каналы, идентификатор и ручки."""

    pid: int
    stdin: object  # файловый объект для записи (родитель -> процесс)
    stdout: object  # файловый объект для чтения (процесс -> родитель)
    stderr_path: Path
    _hproc: int = 0
    _job: int = 0
    closed: bool = False

    def alive(self) -> bool:
        if not self._hproc:
            return False
        code = wt.DWORD()
        k32.GetExitCodeProcess(self._hproc, ctypes.byref(code))
        return code.value == _STILL_ACTIVE

    def exit_code(self) -> int | None:
        code = wt.DWORD()
        k32.GetExitCodeProcess(self._hproc, ctypes.byref(code))
        return None if code.value == _STILL_ACTIVE else int(code.value)

    def kill(self) -> None:
        if self._hproc and self.alive():
            k32.TerminateProcess(self._hproc, 9)
        if self._job:  # закрытие Job Object завершает и всё, что процесс мог породить
            k32.CloseHandle(self._job)
            self._job = 0

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.kill()
        for f in (self.stdin, self.stdout):
            with contextlib.suppress(Exception):
                f.close()
        if self._hproc:
            k32.WaitForSingleObject(self._hproc, 3000)
            k32.CloseHandle(self._hproc)
            self._hproc = 0


class Sandbox:
    """Профиль AppContainer + права + Job Object. Использовать как ``with``: на выходе всё снимается."""

    def __init__(self, *, rw_dirs: list[Path], ro_dirs: list[Path], limits: ProcessLimits | None = None, data_dir: Path | None = None, use_container: bool = True) -> None:
        if not IS_WINDOWS:
            raise SandboxError("AppContainer есть только в Windows")
        self.rw_dirs, self.ro_dirs = [Path(p) for p in rw_dirs], [Path(p) for p in ro_dirs]
        self.limits = limits or ProcessLimits()
        self.data_dir = Path(data_dir) if data_dir else None
        self.use_container = use_container
        self.name = f"Provenum.{secrets.token_hex(6)}"
        self.sid = None
        self.sid_str = ""
        self.granted: list[Path] = []
        self.process: Spawned | None = None
        self._registered = False
        self.extra_cleanup: list[Path] = []  # папки сеанса, которые убрать, если программу убили

    # --- права -------------------------------------------------------------------------------------------------------

    def grant(self, path: Path, mode: str) -> None:
        """mode: ``RX`` чтение, ``M`` чтение и запись. Только на папку, названную вызывающим."""
        if not self.use_container:
            return
        for attempt in range(4):  # icacls под нагрузкой иногда отказывает на ходу (занят файл, антивирус): повторяем, пока папка на месте
            rc, out = _icacls([str(path), "/grant", f"*{self.sid_str}:(OI)(CI){mode}", "/Q"])
            if rc == 0:
                break
            if not Path(path).exists() or attempt == 3:
                raise SandboxError(f"не удалось выдать права на {path} (код {rc}, папка {'есть' if Path(path).exists() else 'не найдена'}): {out[:200]}")
            time.sleep(0.4 * (attempt + 1))
        self.granted.append(Path(path))
        self._register()  # запись обновляется после каждой выдачи: убитая посреди выдачи программа оставит полный след

    def _revoke_all(self) -> None:
        for p in self.granted:
            if p.exists():
                _icacls([str(p), "/remove", f"*{self.sid_str}", "/Q"])
        self.granted.clear()

    # --- профиль -----------------------------------------------------------------------------------------------------

    def _create_profile(self) -> None:
        sid = PSID()
        hr = uenv.CreateAppContainerProfile(self.name, self.name, "Provenum local worker", None, 0, ctypes.byref(sid))
        if hr & 0xFFFFFFFF == 0x800700B7:
            hr = uenv.DeriveAppContainerSidFromAppContainerName(self.name, ctypes.byref(sid))
        if hr != 0:
            raise SandboxError(f"профиль AppContainer не создан: HRESULT 0x{hr & 0xFFFFFFFF:08X}")
        self.sid = sid
        self.sid_str = _sid_str(sid)
        self._register()

    def _reg_file(self) -> Path | None:
        return None if self.data_dir is None else self.data_dir / "profiles" / f"{self.name}.json"

    def _register(self) -> None:
        """Запись о профиле: отдельный файл на профиль (два запущенных экземпляра программы не портят записи друг друга)."""
        f = self._reg_file()
        if f is None:
            return
        _write_json(f, {"name": self.name, "pid": os.getpid(), "started": _proc_start(os.getpid()), "dirs": [str(p) for p in self.granted],
                        "sid": self.sid_str, "extra": [str(p) for p in self.extra_cleanup]})
        self._registered = True

    def _unregister(self) -> None:
        f = self._reg_file()
        if f is not None and self._registered:
            with contextlib.suppress(OSError):
                f.unlink()
            self._registered = False

    # --- запуск ----------------------------------------------------------------------------------------------------

    def start(self, cmd: list[str], env: dict[str, str], cwd: Path, stderr_path: Path) -> Spawned:
        if self.use_container:
            self._create_profile()
            for p in self.rw_dirs:
                self.grant(p, "M")
            for p in self.ro_dirs:
                self.grant(p, "RX")
            self._register()
        # каналы: у процесса stdin читает, stdout пишет; родительские концы не наследуются
        sa = _SA(ctypes.sizeof(_SA), None, True)
        in_r, in_w, out_r, out_w = wt.HANDLE(), wt.HANDLE(), wt.HANDLE(), wt.HANDLE()
        if not k32.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), ctypes.byref(sa), 0) or not k32.CreatePipe(
            ctypes.byref(out_r), ctypes.byref(out_w), ctypes.byref(sa), 0
        ):
            raise SandboxError("каналы не созданы")
        k32.SetHandleInformation(in_w, _HANDLE_FLAG_INHERIT, 0)
        k32.SetHandleInformation(out_r, _HANDLE_FLAG_INHERIT, 0)
        err = k32.CreateFileW(str(stderr_path), _GENERIC_WRITE, _FILE_SHARE_RW, ctypes.byref(sa), _CREATE_ALWAYS, 0, None)
        job = self._make_job()
        si = _SIEX()
        si.StartupInfo.cb = ctypes.sizeof(_SIEX)
        si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
        si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = in_r, out_w, err
        flags = _CREATE_SUSPENDED | _CREATE_UNICODE_ENVIRONMENT | _CREATE_NO_WINDOW
        attr = sc = None
        if self.use_container:
            sc = _SECCAP(self.sid, None, 0, 0)
            size = ctypes.c_size_t()
            k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            attr = ctypes.create_string_buffer(size.value)
            if not k32.InitializeProcThreadAttributeList(attr, 1, 0, ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not k32.UpdateProcThreadAttribute(attr, 0, _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, ctypes.byref(sc), ctypes.sizeof(sc), None, None):
                raise ctypes.WinError(ctypes.get_last_error())
            si.lpAttributeList = ctypes.cast(attr, LPVOID)
            flags |= _EXTENDED_STARTUPINFO_PRESENT
        envblock = "".join(f"{k}={v}\0" for k, v in env.items()) + "\0"
        envbuf = ctypes.create_unicode_buffer(envblock, len(envblock))
        pi = _PI()
        ok = k32.CreateProcessW(None, ctypes.create_unicode_buffer(subprocess.list2cmdline(cmd)), None, None, True, flags,
                                ctypes.cast(envbuf, LPVOID), str(cwd), ctypes.byref(si), ctypes.byref(pi))
        e = ctypes.get_last_error()
        if attr is not None:
            k32.DeleteProcThreadAttributeList(attr)
        for h in (in_r, out_w, err):  # концы, отданные процессу, у родителя закрываем
            k32.CloseHandle(h)
        if not ok:
            for h in (in_w, out_r):
                k32.CloseHandle(h)
            k32.CloseHandle(job)
            raise SandboxError(f"процесс не запущен: {ctypes.FormatError(e).strip()} ({e})")
        try:
            if not k32.AssignProcessToJobObject(job, pi.hProcess):
                e2 = ctypes.get_last_error()
                k32.TerminateProcess(pi.hProcess, 1)
                raise SandboxError(f"процесс не помещён в Job Object: {ctypes.FormatError(e2).strip()}")
            k32.ResumeThread(pi.hThread)
        finally:
            k32.CloseHandle(pi.hThread)
        import msvcrt

        fin = os.fdopen(msvcrt.open_osfhandle(int(in_w.value), os.O_WRONLY), "wb", buffering=0)
        fout = os.fdopen(msvcrt.open_osfhandle(int(out_r.value), os.O_RDONLY), "rb")
        self.process = Spawned(pi.dwProcessId, fin, fout, stderr_path, pi.hProcess, job)
        return self.process

    def _make_job(self) -> int:
        job = k32.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _EXT()
        info.Basic.LimitFlags = _LIMIT_KILL_ON_CLOSE | _LIMIT_PROCESS_MEMORY | _LIMIT_ACTIVE_PROCESS
        info.Basic.ActiveProcessLimit = self.limits.active_processes
        info.ProcessMemoryLimit = self.limits.memory_bytes
        if not k32.SetInformationJobObject(job, _JOB_EXTENDED_LIMIT, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        ui = _UI(_UILIMIT_ALL)
        k32.SetInformationJobObject(job, _JOB_UI_RESTRICTIONS, ctypes.byref(ui), ctypes.sizeof(ui))
        return job

    # --- снятие --------------------------------------------------------------------------------------------------------

    def close(self) -> None:
        if self.process is not None:
            self.process.close()
        if self.use_container and self.sid is not None:
            self._revoke_all()
            uenv.DeleteAppContainerProfile(self.name)
            self.sid = None
        self._unregister()

    def __enter__(self) -> Sandbox:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def cleanup_orphans(data_dir: Path) -> list[str]:
    """Убирает профили, права и папки сеансов программ, которых уже нет (убили посреди работы). Живые процессы, в том числе
    другой запущенный экземпляр программы, не трогаются: запись жива, пока жив процесс с тем же номером И тем же временем запуска."""
    if not IS_WINDOWS:
        return []
    removed: list[str] = []
    for f in sorted((Path(data_dir) / "profiles").glob("Provenum.*.json")):
        rec = _read_json(f)
        pid = int(rec.get("pid", 0))
        if pid and _pid_alive(pid) and (not rec.get("started") or _proc_start(pid) == rec.get("started")):
            continue
        for d in rec.get("dirs", []):
            if Path(d).exists() and rec.get("sid"):
                _icacls([d, "/remove", f"*{rec['sid']}", "/Q"])
        name = rec.get("name") or f.stem
        uenv.DeleteAppContainerProfile(name)
        for d in rec.get("extra", []):
            shutil.rmtree(d, ignore_errors=True)
        with contextlib.suppress(OSError):
            f.unlink()
        removed.append(name)
    legacy = Path(data_dir) / "sandbox-profiles.json"  # прежний общий файл записей (первая версия): дочищаем и убираем
    old = _read_json(legacy)
    if old:
        keep = {}
        for name, rec in old.items():
            if _pid_alive(int(rec.get("pid", 0))):
                keep[name] = rec
                continue
            for d in rec.get("dirs", []):
                if Path(d).exists() and rec.get("sid"):
                    _icacls([d, "/remove", f"*{rec['sid']}", "/Q"])
            uenv.DeleteAppContainerProfile(name)
            removed.append(name)
        if keep:
            _write_json(legacy, keep)
        else:
            with contextlib.suppress(OSError):
                legacy.unlink()
    return removed


def _proc_start(pid: int) -> int:
    """Время запуска процесса (отличает живой процесс от нового с тем же номером)."""
    if not IS_WINDOWS:
        return 0
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return 0
    try:
        c, e, k, u = (wt.FILETIME() for _ in range(4))
        if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return 0
        return (c.dwHighDateTime << 32) | c.dwLowDateTime
    finally:
        k32.CloseHandle(h)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    h = k32.OpenProcess(0x1000, False, pid) if hasattr(k32, "OpenProcess") else None
    if not h:
        return False
    try:
        code = wt.DWORD()
        k32.GetExitCodeProcess(h, ctypes.byref(code))
        return code.value == _STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {}


def _write_json(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf8")
    for attempt in range(40):  # другой экземпляр программы может в этот миг читать запись (уборка осиротевших): ждём и повторяем
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(0.05)


if IS_WINDOWS:
    k32.OpenProcess.restype = wt.HANDLE
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]


class JobOnly:
    """Запасной вариант без AppContainer (разработка из .venv): только Job Object, об этом честно сообщает ``Isolation``."""


@dataclass
class Isolation:
    level: str  # "full" | "incomplete" | "none"
    details: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return self.level == "full"
