"""Проверки внутри собранной папки. Запуск: <папка>\\python\\python.exe smoke.py <проверка> [аргументы]
Проверки: guard, parquet <папка>, keyring, modules, ask <вопрос-источник>, mem. Печатает одну строку JSON."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path


def loaded_dlls() -> list[str]:
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wt.HANDLE
    h = k32.GetCurrentProcess()
    arr = (wt.HMODULE * 2048)()
    need = wt.DWORD()
    psapi.EnumProcessModules.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
    psapi.EnumProcessModules(h, arr, ctypes.sizeof(arr), ctypes.byref(need))
    out = []
    buf = ctypes.create_unicode_buffer(1024)
    psapi.GetModuleFileNameExW.argtypes = [wt.HANDLE, wt.HMODULE, ctypes.c_wchar_p, wt.DWORD]
    for i in range(need.value // ctypes.sizeof(wt.HMODULE)):
        if psapi.GetModuleFileNameExW(h, arr[i], buf, 1024):
            out.append(buf.value)
    return out


def memory() -> dict:
    class PMC(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    psapi = ctypes.WinDLL("psapi")
    k32 = ctypes.WinDLL("kernel32")
    k32.GetCurrentProcess.restype = wt.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(PMC), wt.DWORD]
    m = PMC()
    m.cb = ctypes.sizeof(m)
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(m), m.cb)
    return {"peak_working_set_mb": round(m.PeakWorkingSetSize / 2**20, 1), "peak_commit_mb": round(m.PeakPagefileUsage / 2**20, 1)}


def check_guard() -> dict:
    from analyst.contracts import Author, Query
    from analyst.guard import SqlGuard

    g = SqlGuard()
    qs = [
        "select region, sum(amount) from sales group by region",
        "select * from sales where d >= {{p.start}}",
        "delete from sales",
        "select 1; select 2",
        "with d as (delete from sales returning *) select * from d",
        "select pg_sleep(1)",
        "select * from pg_authid",
        "select * into t from sales",
        "select set_config('a.b','c',false)",
        "copy sales to stdout",
        "select * from sales for update",
        "select count(*) from orders o join customers c on c.id = o.customer_id",
    ]
    out = []
    from datetime import date as d
    from analyst.contracts import DateRange

    for q in qs:
        dec = g.decide(Query(q, "s", Author.AGENT, {"p": DateRange(d(2024, 1, 1), d(2024, 2, 1))}))
        out.append([q[:48], dec.verdict.value, dec.code])
    return {"decisions": out}


def check_parquet(folder: str) -> dict:
    import duckdb
    import pyarrow as pa
    import pyarrow.parquet as pq

    from analyst.sources.parquet_io import ParquetSink, read_rows

    p = Path(folder) / "t.parquet"
    sink = ParquetSink(p, ["id", "amount", "d", "note"], ["int4", "numeric", "date", "text"])
    sink.write([(1, Decimal("100.10"), date(2024, 1, 5), "Алматы"), (2, Decimal("0.5"), date(2024, 2, 1), None)])
    path = sink.close()
    rows = read_rows(path, 0, 10)
    pq_rows = pq.read_table(path).num_rows
    dd = duckdb.connect(":memory:").execute(f"select count(*), sum(amount) from read_parquet('{path.as_posix()}')").fetchone()
    t = pa.table({"x": [1, 2, 3]})
    pq.write_table(t, Path(folder) / "x.parquet")
    back = pq.read_table(Path(folder) / "x.parquet").to_pylist()
    return {"rows": [[str(v) for v in r.values()] for r in rows], "pq_rows": pq_rows, "duckdb": [str(v) for v in dd], "roundtrip": back == [{"x": 1}, {"x": 2}, {"x": 3}]}


def check_keyring() -> dict:
    import keyring
    from keyring.backend import get_all_keyring

    kr = keyring.get_keyring()
    return {"backend": f"{type(kr).__module__}.{type(kr).__name__}", "priority": getattr(kr, "priority", None), "all": [f"{type(k).__name__}" for k in get_all_keyring()]}


def check_ask(verbose: bool = False) -> dict:
    from analyst import cli
    from analyst.contracts import ModelReply, ToolCall, Usage
    from analyst.models import RecordedGateway

    def usage():
        return Usage(input_tokens=100, output_tokens=10, money=Decimal("0.01"))

    sql = "SELECT count(*) AS n FROM public.customers WHERE city = 'Алматы'"
    ans = json.dumps({"blocks": [{"text": "Клиентов из Алматы: {{n1}}.", "refs": {"n1": {"result": "r-0001", "column": "n", "key": {}}}}], "assumptions": [], "not_done": []}, ensure_ascii=False)
    gw = RecordedGateway([ModelReply("", (ToolCall("c1", "query_run", {"sql": sql}),), "tool_use", usage()), ModelReply(ans, (), "end_turn", usage())])
    lines: list[str] = []
    code = cli.main(["ask", "Сколько клиентов из Алматы?", "--source", "bench_clear"], gateway=gw, write=lines.append)
    text = "\n".join(lines)
    return {"exit": code, "lines": len(lines), "has_passport": "ПАСПОРТ ЧИСЕЛ" in text, "answer_line": next((x for x in lines if "Клиентов из Алматы" in x), "")[:120], "tail": text[-300:] if code else ""}


def check_modules() -> dict:
    import asyncpg, duckdb, httpx, keyring, postgast, sqlglot  # noqa: E401,F401
    import pyarrow.parquet  # noqa: F401
    import ssl  # noqa: F401
    import analyst.app, analyst.cli, analyst.knowledge.learn  # noqa: E401,F401

    pack = Path(sys.executable).resolve().parents[1]
    py_files = sorted({str(Path(m.__file__).resolve()) for m in list(sys.modules.values()) if getattr(m, "__file__", None)})
    dlls = loaded_dlls()
    return {"pack": str(pack), "py": py_files, "dlls": dlls, "ssl_openssl": ssl.OPENSSL_VERSION, "sys_path": sys.path, "prefix": sys.prefix, "flags_isolated": sys.flags.isolated}


def main() -> None:
    what = sys.argv[1]
    t0 = time.monotonic()
    if what == "guard":
        r = check_guard()
    elif what == "parquet":
        r = check_parquet(sys.argv[2])
    elif what == "keyring":
        r = check_keyring()
    elif what == "ask":
        r = check_ask()
    elif what == "modules":
        r = check_modules()
    else:
        raise SystemExit("?")
    r["seconds"] = round(time.monotonic() - t0, 2)
    r.update(memory())
    print(json.dumps(r, ensure_ascii=True))


if __name__ == "__main__":
    main()
