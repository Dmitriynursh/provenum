"""Технический журнал: JSON-строки в `%APPDATA%\\Provenum\\logs`, до 3 файлов по 1 МБ.

В запись попадают только поля из закрытого списка `FIELDS`, и каждое проверяется по своему виду (число, слово из набора, имя класса, место в коде).
Ни значений, ни текстов запросов и вопросов, ни сообщений исключений, ни названий таблиц, колонок, файлов, проектов, серверов, пользователей,
ни путей здесь нет и быть не может: чужой текст не проходит проверку вида. Сбой записи работе не мешает.
"""

from __future__ import annotations

import contextvars
import faulthandler
import json
import math
import os
import re
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_BYTES = 1024 * 1024
FILES = 3
LOG = "service.log"
FAULT = "fault.log"
RUNNING = "running.flag"
REPORT_RECORDS = 120
MAX_CLIENT_CALLS = 300

EVENTS = frozenset({"start", "stop", "call", "job", "client"})
STATES = frozenset({"ok", "clean", "error", "prev_unclean"})
KINDS = frozenset({"screen", "promise", "core"})
COUNTERS = ("tables", "rows")
FIELDS = ("t", "v", "ev", "cmd", "ms", "code", "exc", "at", "q", "qms", "n", "state", "kind")  # закрытый список полей записи

_CMD = re.compile(r"^[a-z][a-z_]{0,30}(\.[a-z][a-z_]{0,30})?$")
_CLASS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_PLACE = re.compile(r"^[A-Za-z0-9_\-]{1,64}\.(py|js|mjs|cjs|jsx|ts|tsx|rs)(:\d{1,6}){1,2}$")
_VERSION = re.compile(r"^\d{1,3}(\.\d{1,3}){1,3}$")

_lock = threading.Lock()
_dir: Path | None = None
_fault_file: Any = None
_client_calls = 0

COMMAND: contextvars.ContextVar[str | None] = contextvars.ContextVar("diag_command", default=None)
_COUNTS: contextvars.ContextVar[dict[str, int] | None] = contextvars.ContextVar("diag_counts", default=None)


# --- проверка полей -------------------------------------------------------------------------------------------------


def order(n: int) -> int:
    """Порядок величины: 0, 1, 10, 100, 1000 …; точное число в журнал не идёт."""
    if n <= 0:
        return 0
    return 10 ** int(math.floor(math.log10(n)))


def _int(v: Any, top: int) -> int | None:
    return min(max(int(v), 0), top) if isinstance(v, int) and not isinstance(v, bool) else None


def _clean(key: str, v: Any) -> Any:
    from analyst.service.errors import CODES

    if key == "ev":
        return v if v in EVENTS else None
    if key == "cmd":
        return v if isinstance(v, str) and _CMD.match(v) else None
    if key in ("ms", "qms"):
        return _int(v, 86_400_000)
    if key == "q":
        return _int(v, 1_000_000)
    if key == "code":
        if not isinstance(v, str):
            return None
        return v if v == "ok" or v in CODES else "other"
    if key == "exc":
        return v if isinstance(v, str) and _CLASS.match(v) else None
    if key == "at":
        return v if isinstance(v, str) and _PLACE.match(v) else None
    if key == "n":
        if not isinstance(v, dict):
            return None
        got = {k: order(x) for k, x in v.items() if k in COUNTERS and isinstance(x, int) and not isinstance(x, bool)}
        return got or None
    if key == "state":
        return v if v in STATES else None
    if key == "kind":
        return v if v in KINDS else None
    return None


def place_of(where_text: str) -> tuple[str | None, str | None]:
    """«Класс@файл.py:12» (результат `rpc.where`) → (класс, место); что не прошло проверку, отбрасывается."""
    name, _, at = where_text.partition("@")
    return (name if _CLASS.match(name) else None), (at if _PLACE.match(at) else None)


# --- файлы ----------------------------------------------------------------------------------------------------------


def configure(folder: Path) -> None:
    """Папка журнала; включает запись мест падения процесса и метку «служба запущена»."""
    global _dir, _fault_file
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _dir = folder
        fault = folder / FAULT
        if fault.is_file() and fault.stat().st_size > 200_000:
            fault.unlink()
        if _fault_file is None:
            _fault_file = open(fault, "a", encoding="utf-8")  # noqa: SIM115 - держится открытым, пока жива служба
            faulthandler.enable(file=_fault_file, all_threads=True)
    except Exception:  # noqa: BLE001 - журнал не должен мешать работе
        _dir = None


def _version() -> str:
    try:
        from analyst.service import projects as pj

        return pj.VERSION if _VERSION.match(pj.VERSION) else "?"
    except Exception:  # noqa: BLE001
        return "?"


def _rotate(base: Path) -> None:
    for i in range(FILES - 1, 0, -1):
        src = base if i == 1 else base.with_name(f"{base.stem}.{i - 1}{base.suffix}")
        dst = base.with_name(f"{base.stem}.{i}{base.suffix}")
        if src.exists():
            os.replace(src, dst)


def record(ev: str, **fields: Any) -> None:
    """Дописывает запись. Лишние поля и значения не того вида отбрасываются; ошибка записи молча пропускается."""
    try:
        if _dir is None or ev not in EVENTS:
            return
        rec: dict[str, Any] = {"t": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", "v": _version(), "ev": ev}
        for k, v in fields.items():
            if k in FIELDS and k not in ("t", "v", "ev") and v is not None:
                cleaned = _clean(k, v)
                if cleaned is not None:
                    rec[k] = cleaned
        line = json.dumps(rec, ensure_ascii=True, separators=(",", ":")) + "\n"
        base = _dir / LOG
        with _lock:
            if base.is_file() and base.stat().st_size + len(line) > MAX_BYTES:
                _rotate(base)
            with open(base, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:  # noqa: BLE001
        return


# --- что считается по ходу команды ----------------------------------------------------------------------------------


def begin() -> dict[str, int]:
    """Счётчики текущей команды или задания (таблиц, строк): у каждой свои."""
    counts: dict[str, int] = {}
    _COUNTS.set(counts)
    return counts


def count(**values: int) -> None:
    c = _COUNTS.get()
    if c is not None:
        for k, v in values.items():
            if k in COUNTERS and isinstance(v, int):
                c[k] = c.get(k, 0) + v


def started() -> None:
    """Служба запущена. Метка «работает» осталась с прошлого раза — тот запуск закончился не по-хорошему (убит процесс, падение)."""
    if _dir is None:
        return
    flag = _dir / RUNNING
    try:
        was = flag.exists()
        flag.write_text("", encoding="utf-8")
    except OSError:
        was = False
    record("start", state="prev_unclean" if was else "ok")


def stopped(clean: bool = True) -> None:
    record("stop", state="clean" if clean else "error")
    if _dir is not None and clean:
        try:
            (_dir / RUNNING).unlink(missing_ok=True)
        except OSError:
            pass


def client(kind: str, name: str, where_text: str) -> bool:
    """Падение окна: класс ошибки и место в коде. Всё остальное отбрасывается, текст ошибки не принимается."""
    global _client_calls
    _client_calls += 1
    if _client_calls > MAX_CLIENT_CALLS or kind not in KINDS:
        return False
    cls = name[:80] if _CLASS.match(name[:80]) else None
    last = re.split(r"[\\/]", where_text.strip()[:240])[-1]
    at = last if _PLACE.match(last) else None
    record("client", kind=kind, exc=cls, at=at)
    return True


# --- отчёт ----------------------------------------------------------------------------------------------------------


def _read_records() -> list[dict[str, Any]]:
    if _dir is None:
        return []
    out: list[dict[str, Any]] = []
    base = _dir / LOG
    for i in range(FILES - 1, -1, -1):
        p = base if i == 0 else base.with_name(f"{base.stem}.{i}{base.suffix}")
        try:
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    out.append({k: rec[k] for k in FIELDS if k in rec})  # даже подложенная в файл строка выдаст только поля из списка
        except OSError:
            continue
    return out


_FRAME = re.compile(r'File "[^"]*?([A-Za-z0-9_\-]+\.py)", line (\d+) in ([A-Za-z_][A-Za-z0-9_<>]*)')


def fault_places() -> list[str]:
    """Места кода из записи падения процесса: файл, строка, функция. Пути и всё прочее не берутся."""
    if _dir is None:
        return []
    try:
        text = (_dir / FAULT).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    found = [f"{m.group(1)}:{m.group(2)} {m.group(3)}" for m in _FRAME.finditer(text)]
    return list(dict.fromkeys(found))[-30:]


def report(say: Any) -> dict[str, str]:
    """Текст отчёта и имя файла. `say(ключ, **параметры)` — слова на языке программы."""
    recs = _read_records()
    calls = [r for r in recs if r.get("ev") in ("call", "job")]
    bad = Counter(r.get("code") for r in calls if r.get("code") not in (None, "ok"))
    where = Counter(f"{r['exc']}@{r['at']}" for r in recs if r.get("exc") and r.get("at") and r.get("ev") != "client")
    per: dict[str, list[int]] = {}
    for r in calls:
        if r.get("cmd"):
            per.setdefault(r["cmd"], []).append(int(r.get("ms") or 0))
    lines = [str(say("s_diag_title")), str(say("s_diag_version", v=_version())), str(say("s_diag_range", a=recs[0]["t"], b=recs[-1]["t"], n=len(recs))) if recs else str(say("s_diag_empty")), ""]
    if per:
        lines.append(str(say("s_diag_cmds")))
        for cmd, ms in sorted(per.items(), key=lambda x: -len(x[1]))[:40]:
            errs = sum(1 for r in calls if r.get("cmd") == cmd and r.get("code") not in (None, "ok"))
            lines.append(f"  {cmd}: {len(ms)}, {say('s_diag_errors')} {errs}, max {max(ms)} ms")
        lines.append("")
    if bad:
        lines.append(str(say("s_diag_codes")))
        lines += [f"  {c}: {n}" for c, n in bad.most_common(20)]
        lines.append("")
    if where:
        lines.append(str(say("s_diag_places")))
        lines += [f"  {w}: {n}" for w, n in where.most_common(20)]
        lines.append("")
    starts = [r for r in recs if r.get("ev") in ("start", "stop")]
    if starts:
        lines.append(str(say("s_diag_runs")))
        lines += [f"  {r['t']} {r['ev']} {r.get('state', '')}".rstrip() for r in starts[-20:]]
        lines.append("")
    fault = fault_places()
    if fault:
        lines.append(str(say("s_diag_fault")))
        lines += [f"  {x}" for x in fault]
        lines.append("")
    lines.append(str(say("s_diag_last", n=min(len(recs), REPORT_RECORDS))))
    lines += [json.dumps(r, ensure_ascii=True, separators=(",", ":")) for r in recs[-REPORT_RECORDS:]]
    lines += ["", str(say("s_diag_note"))]
    name = "provenum-diag-" + datetime.now().strftime("%Y%m%d-%H%M") + ".txt"
    return {"text": "\n".join(lines) + "\n", "suggestedName": name}


def now_ms() -> float:
    return time.monotonic() * 1000
