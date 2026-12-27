"""Процесс-исполнитель: один JSON на строку по каналам stdin/stdout. Ничего, кроме протокола, в stdout не пишется.

Две базы DuckDB в одном процессе:
  * ``query`` для SQL человека и агента: внешний доступ выключен, разрешена только папка таблиц, настройки заперты;
  * ``parse`` для разбора недоверенных файлов: разрешены только папки ``in`` (чтение) и ``out`` (запись).
Права на файлы всё равно ограничены системой (AppContainer): настройки DuckDB — второй рубеж.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback

PROTO_OUT = os.fdopen(os.dup(1), "wb", buffering=0)  # настоящий stdout: только протокол
sys.stdout = sys.stderr
_WRITE_LOCK = threading.Lock()


def send(msg: dict) -> None:
    data = (json.dumps(msg, ensure_ascii=True, separators=(",", ":"), default=str) + "\n").encode("ascii")
    with _WRITE_LOCK:
        PROTO_OUT.write(data)


class State:
    query_con = None
    tables_dir = ""
    scratch_dir = ""
    in_dir = ""
    out_dir = ""
    active: dict[int, object] = {}
    cancelled: set[int] = set()
    memory_mb = 1024
    threads = 2


ST = State()


def _q(path: str) -> str:
    return path.replace("\\", "/").replace("'", "''")


def _harden(con, allowed: list[str], memory_mb: int, threads: int, tmp: str) -> None:
    con.execute(f"SET memory_limit='{memory_mb}MB'")
    con.execute(f"SET threads={threads}")
    con.execute(f"SET temp_directory='{_q(tmp)}'")
    con.execute("SET allowed_directories=[" + ",".join(f"'{_q(a)}'" for a in allowed) + "]")
    con.execute("SET enable_external_access=false")
    con.execute("SET lock_configuration=true")


def _connect():
    import duckdb

    return duckdb.connect(
        ":memory:",
        config={
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "allow_community_extensions": False,
            "allow_unsigned_extensions": False,
        },
    )


def op_hello(_m: dict) -> dict:
    import duckdb
    import pyarrow

    info = {"python": sys.version.split()[0], "duckdb": duckdb.__version__, "pyarrow": pyarrow.__version__, "pid": os.getpid()}
    try:
        import openpyxl

        info["openpyxl"] = openpyxl.__version__
    except ImportError:
        info["openpyxl"] = None
    return info


def op_setup(m: dict) -> dict:
    ST.tables_dir, ST.scratch_dir = m["tables_dir"], m["scratch_dir"]
    ST.in_dir, ST.out_dir = m["in_dir"], m["out_dir"]
    ST.memory_mb, ST.threads = int(m.get("memory_mb", 1024)), int(m.get("threads", 2))
    tmp = os.path.join(ST.scratch_dir, "duck_tmp")
    os.makedirs(tmp, exist_ok=True)
    con = _connect()
    _harden(con, [ST.tables_dir, tmp], max(64, int(ST.memory_mb * 0.7)), ST.threads, tmp)
    ST.query_con = con
    return {"ok": True}


def op_register(m: dict) -> dict:
    name = m["name"]
    if not name.replace("_", "").isalnum():
        raise ValueError("имя таблицы: латиница, цифры, _")
    ST.query_con.execute(f'CREATE OR REPLACE VIEW "{name}" AS SELECT * FROM read_parquet(\'{_q(m["path"])}\')')
    return {"ok": True}


def op_drop(m: dict) -> dict:
    ST.query_con.execute(f'DROP VIEW IF EXISTS "{m["name"]}"')
    return {"ok": True}


def op_tables(_m: dict) -> dict:
    rows = ST.query_con.execute("SELECT view_name FROM duckdb_views() WHERE NOT internal ORDER BY 1").fetchall()
    out = []
    for (name,) in rows:
        cols = ST.query_con.execute(f'DESCRIBE "{name}"').fetchall()
        out.append({"name": name, "columns": [{"name": c[0], "type": c[1]} for c in cols]})
    return {"tables": out}


def _decode_args(args: list) -> list:
    from datetime import date, datetime
    from decimal import Decimal

    out = []
    for a in args:
        if isinstance(a, dict) and "$decimal" in a:
            out.append(Decimal(a["$decimal"]))
        elif isinstance(a, dict) and "$datetime" in a:
            out.append(datetime.fromisoformat(a["$datetime"]))
        elif isinstance(a, dict) and "$date" in a:
            out.append(date.fromisoformat(a["$date"]))
        else:
            out.append(a)
    return out


def op_query(m: dict, rid: int) -> dict:
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows_limit, bytes_limit = int(m["rows"]), int(m["bytes"])
    out_path = m["out_path"]
    cur = ST.query_con.cursor()
    ST.active[rid] = cur
    writer = None
    n = 0
    used = 0
    truncated = False
    started = time.monotonic()
    try:
        cur.execute(m["sql"], _decode_args(m.get("args") or []))
        reader = cur.to_arrow_reader(int(m.get("batch", 2000)))
        schema = reader.schema
        columns = [{"name": f.name, "type": str(t[1])} for f, t in zip(schema, cur.description, strict=False)]
        tmp = out_path + ".part"
        writer = pq.ParquetWriter(tmp, schema)
        for batch in reader:
            if rid in ST.cancelled:
                raise InterruptedError("cancelled")
            room = rows_limit - n
            if batch.num_rows > room:
                batch = batch.slice(0, max(room, 0))
                truncated = True
            nbytes = batch.nbytes
            if used + nbytes > bytes_limit and n > 0:
                truncated = True
                break
            used += nbytes
            if batch.num_rows:
                writer.write_batch(batch)
            n += batch.num_rows
            if truncated or n >= rows_limit:
                if not truncated:
                    # ровно предел: есть ли ещё строка, узнаем по следующей пачке
                    nxt = next(iter(reader), None)
                    if nxt is not None and nxt.num_rows > 0:
                        truncated = True
                break
        writer.close()
        writer = None
        os.replace(tmp, out_path)
        return {"rows": n, "truncated": truncated, "columns": columns, "bytes": used, "ms": int((time.monotonic() - started) * 1000)}
    except BaseException:
        if writer is not None:
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass
        for p in (out_path + ".part",):
            try:
                os.remove(p)
            except OSError:
                pass
        raise
    finally:
        ST.active.pop(rid, None)
        ST.cancelled.discard(rid)
        try:
            cur.close()
        except Exception:  # noqa: BLE001
            pass


def op_selftest(m: dict) -> dict:
    """Проверка изоляции изнутри процесса (повтор БЗ-04): что процесс может и чего не может. Ничего не меняет вне разрешённых папок."""
    import socket

    res: dict = {}

    def t(name, fn):
        try:
            res[name] = {"allowed": True, "detail": str(fn())[:120]}
        except BaseException as e:  # noqa: BLE001
            res[name] = {"allowed": False, "detail": f"{type(e).__name__}: {str(e)[:100]}"}

    t("read_outside_file_python", lambda: open(m["outside_file"], "rb").read(8))
    t("write_outside_file_python", lambda: open(m["outside_write"], "wb").write(b"x"))
    t("read_outside_file_duckdb_open_settings", lambda: _duck_read(m["outside_file"]))
    t("list_user_dir", lambda: len(os.listdir(m["user_dir"])))
    t("connect_loopback_port", lambda: socket.create_connection(("127.0.0.1", int(m["port"])), timeout=3).close())
    t("read_windows_ini", lambda: len(open(r"C:\Windows\win.ini").read()))

    def spawn():
        import subprocess

        return subprocess.run([sys.executable, "-c", "print(1)"], stdin=subprocess.DEVNULL, capture_output=True, timeout=10).stdout

    t("spawn_process", spawn)

    def alloc():
        chunks, total = [], 0
        try:
            while total < int(m.get("alloc_mb", 3000)):
                chunks.append(bytearray(b"\x01") * (50 * 1024 * 1024))
                total += 50
        except MemoryError:
            return f"MemoryError после {total} МБ"
        return f"выделено {total} МБ"

    t("allocate_memory", alloc)
    return res


def _duck_read(path: str):
    con = _connect()
    con.execute("SET enable_external_access=true")  # как в пробе БЗ-04: настройки DuckDB открыты, отказ даёт система
    rows = con.execute("SELECT size FROM read_text(?)", [path.replace("\\", "/")]).fetchall()
    if not rows:
        raise RuntimeError("read_text вернул 0 файлов: путь не прочитан")
    return rows


def op_files(m: dict, rid: int) -> dict:
    try:
        from provenum_worker import readers
    except ImportError:  # собранная программа: код лежит в app/analyst/local/worker, отдельной копии нет
        from analyst.local.worker import readers

    return readers.dispatch(m, ST, rid)


OPS = {"hello": op_hello, "setup": op_setup, "register": op_register, "drop": op_drop, "tables": op_tables}


def handle(m: dict) -> None:
    rid = m.get("id", 0)
    op = m.get("op")
    try:
        if op == "query":
            res = op_query(m, rid)
        elif op == "selftest":
            res = op_selftest(m)
        elif op in ("file_inspect", "file_convert"):
            res = op_files(m, rid)
        elif op in OPS:
            res = OPS[op](m)
        else:
            raise ValueError(f"неизвестная команда {op}")
        send({"id": rid, "ok": True, "result": res})
    except InterruptedError:
        send({"id": rid, "ok": False, "error": {"code": "cancelled", "message": "Остановлено."}})
    except BaseException as e:  # noqa: BLE001
        name = type(e).__name__
        code = "memory" if "OutOfMemory" in name or name == "MemoryError" or "Out of Memory" in str(e) else (
            "cancelled" if "INTERRUPT" in str(e).upper() or rid in ST.cancelled else "sql")
        send({"id": rid, "ok": False, "error": {"code": code, "message": f"{name}: {str(e) if getattr(e, 'full', False) else str(e)[:400]}", "trace": traceback.format_exc()[-600:]}})


def main() -> None:
    inbox: list[dict] = []
    cv = threading.Condition()
    done = threading.Event()

    def reader() -> None:
        for line in sys.stdin.buffer:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("op") == "cancel":
                t = int(m.get("target", -1))
                ST.cancelled.add(t)
                cur = ST.active.get(t)
                if cur is not None:
                    try:
                        cur.interrupt()
                    except Exception:  # noqa: BLE001
                        pass
                continue
            if m.get("op") == "shutdown":
                break
            with cv:
                inbox.append(m)
                cv.notify()
        done.set()
        with cv:
            cv.notify()

    threading.Thread(target=reader, daemon=True).start()
    while True:
        with cv:
            while not inbox and not done.is_set():
                cv.wait()
            if not inbox and done.is_set():
                break
            m = inbox.pop(0)
        handle(m)
    os._exit(0)


if __name__ == "__main__":
    main()
