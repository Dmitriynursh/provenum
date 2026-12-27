"""Источники PostgreSQL проекта: проверка подключения, предупреждения, пароли в хранилище Windows, выбор таблиц, скрытые колонки.

Пароль приходит один раз и сразу уходит в хранилище (ключ `pg:<id проекта>:<id источника>`). В project.yaml его нет.
Всё, что идёт в базу, идёт через `PostgresExecutor`, то есть через защиту.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from analyst.contracts import AnalystError, Author, Limits, Query
from analyst.guard import SqlGuard
from analyst.service import projects as pj
from analyst.service.errors import ServiceError, from_exception
from analyst.service.rpc import Context
from analyst.service.util import slug, unique
from analyst.sources import PostgresConfig, PostgresExecutor
from analyst.service import i18n
from analyst.service.i18n import T
from analyst.text.templates import SAFE_ROLE_SQL

DEFAULT_LIMITS = {"seconds": 60, "rows": 1_000_000}
COLUMN_PATH = re.compile(r"^[^.]+\.[^.]+\.[^.]+$")



def entries(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return doc["sources"]


def find(doc: dict[str, Any], source_id: str) -> dict[str, Any]:
    for e in entries(doc):
        if e.get("id") == source_id:
            return e
    raise ServiceError("not_found", T("s_sources_001"))


def secret_name(doc: dict[str, Any], source_id: str) -> str:
    return f"pg:{doc['id']}:{source_id}"


def pg_config(ctx: Context, doc: dict[str, Any], entry: dict[str, Any]) -> PostgresConfig:
    require_postgres(entry)
    password = ctx.secrets.get(secret_name(doc, entry["id"]))
    if not password:
        raise ServiceError("needs_password", T("s_sources_002"), T("s_sources_003"))
    pg = entry["pg"]
    return PostgresConfig(
        host=pg["host"], port=int(pg["port"]), database=pg["database"], user=pg["user"], password=password,
        ssl=pg.get("ssl", "prefer"), timezone=doc.get("timezone") or "UTC", connect_timeout=10.0,
    )


def names_text(names: Any, limit: int = 5) -> str:
    items = sorted(names)
    return ", ".join(items[:limit]) + (" …" if len(items) > limit else "")


def no_access_error(names: Any) -> ServiceError:
    """Нет права читать: ошибка без обращения к базе, с названием таблицы и готовым действием."""
    return ServiceError("no_access", T("s_nr_msg", tables=names_text(names)), T("s_nr_fix"))


def file_entry(doc: dict[str, Any], source: str, table: str | None = None) -> dict[str, Any]:
    """Запись файлового источника. Файлы проекта — один источник «local»: нужная запись находится по имени таблицы; id файла тоже годится."""
    if source != "local":
        return find(doc, source)
    files = [e for e in entries(doc) if e.get("type") == "file"]
    low = (table or "").lower()
    for e in files:
        if low in (str(e.get("table", "")).lower(), f"main.{e.get('table', '')}".lower()):
            return e
    if table is None and files:
        return files[0]
    raise ServiceError("not_found", T("s_rows_no_table"))


def require_postgres(entry: dict[str, Any]) -> None:
    if entry.get("type") != "postgres":
        raise ServiceError("bad_request", T("s_sources_004"),
                           T("s_sources_005"))


def _runtime(ctx: Context) -> dict[Any, Any]:
    return ctx.services.setdefault("executors", {})


def drop_executor(ctx: Context, root: Path, source_id: str) -> None:
    _runtime(ctx).pop((str(root), source_id), None)


def results_dir(root: Path, source_id: str) -> Path:
    return root / ".local" / "results" / source_id


async def get_executor(ctx: Context, root: Path, doc: dict[str, Any], entry: dict[str, Any]) -> PostgresExecutor:
    key = (str(root), entry["id"])
    cached = _runtime(ctx).get(key)
    if cached is not None:
        return cached
    cfg = pg_config(ctx, doc, entry)
    guard = SqlGuard()
    ex = PostgresExecutor(cfg, entry["id"], results_dir(root, entry["id"]), guard)
    trusted = list(entry.get("trust_extensions") or [])
    if trusted:
        for fn in await _extension_functions(ex, entry["id"], trusted):
            ex._guard = ex._guard.allow_function(fn)  # noqa: SLF001 - расширения, которым человек доверил функции
    _runtime(ctx)[key] = ex
    return ex


async def _extension_functions(ex: PostgresExecutor, source: str, names: list[str]) -> list[str]:
    q = Query(
        "select distinct lower(p.proname) as n from pg_proc p join pg_depend d on d.objid = p.oid and d.deptype = 'e' "
        "join pg_extension e on e.oid = d.refobjid where e.extname = any({{names}})",
        source, Author.CHECK, {"names": tuple(names)},
    )
    res = await ex.run(q, Limits(seconds=20))
    rows = await ex.read(res.ref, 0, max(res.rows, 1))
    ex.release(res.ref)
    return [r["n"] for r in rows]


# --- проверка подключения --------------------------------------------------------------------------------------


def _pg_cfg(pg: dict[str, Any], password: str, timezone: str = "UTC") -> PostgresConfig:
    return PostgresConfig(
        host=pg["host"], port=int(pg["port"]), database=pg["database"], user=pg["user"], password=password,
        ssl=pg["ssl"], timezone=timezone, connect_timeout=10.0,
    )


async def test_connection(ctx: Context, pg: dict[str, Any], password: str, trusted: list[str] | None = None) -> dict[str, Any]:
    """TestReport. Отказ подключения — не исключение: окно показывает причину и что делать."""
    tmp = Path(tempfile.mkdtemp(prefix="pg-test-", dir=ctx.paths.appdata))
    report: dict[str, Any] = {"ok": False, "readOnly": "unknown", "warnings": [], "extensions": [], "tables": []}
    try:
        ex = PostgresExecutor(_pg_cfg(pg, password), "test", tmp)
        try:
            access = await ex.check_connection()
        except AnalystError as exc:
            report["error"] = from_exception(exc).to_rpc()
            return report
        report["ok"] = True
        report["server"] = await _server_version(ex)
        report["readOnly"] = "no" if access.can_write else "yes"
        warnings = list(access.warnings)
        if access.can_write:
            warnings = [T("s_sources_006", r=r) for r in access.reasons[:5]] + warnings
            report["safeRoleSql"] = SAFE_ROLE_SQL.get(i18n.lang(), SAFE_ROLE_SQL["ru"]).format(database=pg["database"])
        report["warnings"] = warnings
        trusted = trusted or []
        try:
            res = await ex.run(Query("select extname from pg_extension order by extname", "test", Author.CHECK), Limits(seconds=20))
            rows = await ex.read(res.ref, 0, max(res.rows, 1))
            ex.release(res.ref)
            report["extensions"] = [{"name": r["extname"], "trusted": r["extname"] in trusted} for r in rows if r["extname"] != "plpgsql"]
        except AnalystError:
            report["warnings"].append(T("s_sources_007"))
        try:
            report["tables"] = await _tables(ex)
        except AnalystError as exc:
            report["warnings"].append(T("s_sources_tables_failed") + " " + exc.message)
        return report
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


async def _server_version(ex: PostgresExecutor) -> str:
    """«PostgreSQL 16.16»: из рукопожатия соединения, без адреса и имени базы."""
    try:
        conn = await ex._connect()  # noqa: SLF001 - версия приходит от сервера при подключении, это не запрос
        try:
            v = conn.get_server_version()
        finally:
            await conn.close()
        return f"PostgreSQL {v.major}.{v.micro if v.major >= 10 else v.minor}"
    except Exception:  # noqa: BLE001
        return "PostgreSQL"


async def catalog_columns(ex: PostgresExecutor) -> list[dict[str, Any]]:
    res = await ex.run_catalog("columns", Limits(seconds=30))
    rows = await ex.read(res.ref, 0, max(res.rows, 1))
    ex.release(res.ref)
    return rows


async def _tables(ex: PostgresExecutor) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for r in await catalog_columns(ex):
        name = f"{r['schema_name']}.{r['table_name']}"
        seen.setdefault(name, {"name": name, "rows": r["rows_estimate"] if (r["rows_estimate"] or -1) >= 0 else None, "comment": r["table_comment"] or "",
                               "access": bool(r.get("can_read", True))})
    return list(seen.values())


# --- образ источника для окна ----------------------------------------------------------------------------------


def status_of(ctx: Context, doc: dict[str, Any], entry: dict[str, Any]) -> tuple[str, str]:
    if not ctx.secrets.has(secret_name(doc, entry["id"])):
        return "needs_password", T("s_sources_008")
    if entry["id"] in ctx.services.get("scanning", set()):
        return "learning", T("s_sources_009")
    down = ctx.services.get("down", {}).get((doc["id"], entry["id"]))
    if down:
        return "unreachable", down.rstrip(". ")
    return "ready", T("s_sources_010")


def view(ctx: Context, doc: dict[str, Any], entry: dict[str, Any], data_until: str | None = None, root: Path | None = None) -> dict[str, Any]:
    from analyst.service import table_svc

    status, text = status_of(ctx, doc, entry)
    lim = entry.get("limits") or DEFAULT_LIMITS
    pg = entry["pg"]
    return {
        "id": entry["id"], "name": entry["name"], "kind": "postgres", "status": status, "statusText": text,
        "level": int(entry.get("send_level", 2)), "tables": len(entry.get("tables") or []), "hidden": list(entry.get("hidden") or []),
        "dataUntil": data_until, "limits": {"seconds": int(lim.get("seconds", 60)), "rows": int(lim.get("rows", 1_000_000))},
        "readOnly": entry.get("read_only", "unknown"), "warnings": list(entry.get("warnings") or []),
        "favorites": list(entry.get("favorites") or []), "access": table_svc.access_of(ctx, root, entry) if root is not None else None,
        "pg": {"host": pg["host"], "port": int(pg["port"]), "database": pg["database"], "user": pg["user"], "ssl": pg.get("ssl", "prefer")},
    }


def views(ctx: Context, root: Path, doc: dict[str, Any]) -> list[dict[str, Any]]:
    from analyst.service import knowledge_svc

    out = []
    from analyst.service import file_svc

    for e in entries(doc):
        if e.get("type") == "postgres":
            out.append(view(ctx, doc, e, knowledge_svc.data_until(root, e['id']), root))
        elif e.get("type") == "file":
            out.append(file_svc.view(ctx, root, e))
    return out


def mark_down(ctx: Context, doc: dict[str, Any], source_id: str, text: str | None) -> None:
    down = ctx.services.setdefault("down", {})
    if text:
        down[(doc["id"], source_id)] = text
    else:
        down.pop((doc["id"], source_id), None)
