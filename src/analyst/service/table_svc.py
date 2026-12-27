"""Выбор данных: список таблиц источников (`table.list`), первые строки таблицы (`table.rows`), текст для администратора (`source.grant`), избранное.

Список берётся из каталога, который уже лежит в памяти (у базы он читается один раз на десять минут), без запроса на каждую таблицу.
`table.rows` ничего не изучает и никуда не пишет, кроме временного результата запроса: он удаляется сразу после чтения.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from sqlglot import exp

from analyst.contracts import AnalystError, Author, Limits, Query
from analyst.knowledge.model import quote_ident
from analyst.knowledge.schema import TableSchema
from analyst.service import analyses as an
from analyst.service import columns as colsvc
from analyst.service import diag
from analyst.service import file_svc
from analyst.service import learn_svc
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service.errors import ServiceError, from_exception
from analyst.service.i18n import T
from analyst.service.rpc import Context
from analyst.service.util import cell

MAX_ROWS = 200
FAVORITE = re.compile(r"^[^.\s][^.]*\.(?:[^.]+|\*)$")  # «схема.таблица» или «схема.*»
BARE_FAVORITE = re.compile(r"^[^.\s][^.]*$")  # у файла — имя его таблицы


# --- избранное ----------------------------------------------------------------------------------------------------


def check_favorites(entry: dict[str, Any], favorites: list[str]) -> list[str]:
    """Проверенный список без повторов. У базы — «схема.таблица» или «схема.*», у файла — только имя таблицы (любой из файлов проекта)."""
    out = list(dict.fromkeys(favorites))
    for f in out:
        if entry.get("type") == "file":
            ok = bool(BARE_FAVORITE.match(f)) and len(f) <= 120  # избранное файлов окно хранит у первого файлового источника: любая таблица файла
        else:
            ok = bool(FAVORITE.match(f)) and f.strip() == f and not f.endswith((" ", "\t"))
        if not ok:
            raise ServiceError("bad_request", T("s_fav_bad", name=f[:60]), T("s_fav_bad_fix_file" if entry.get("type") == "file" else "s_fav_bad_fix"))
    return out


def _is_favorite(favorites: set[str], name: str) -> bool:
    return name in favorites or (name.split(".", 1)[0] + ".*") in favorites


# --- список ------------------------------------------------------------------------------------------------------


def _words(search: str | None) -> list[str]:
    return [w for w in (search or "").lower().split() if w]


def cards_of(cat: dict[str, TableSchema], entry: dict[str, Any], state_tables: dict[str, Any], root: Path, words: list[str]) -> list[dict[str, Any]]:
    """Строки списка из готового каталога. Ни одного обращения к источнику."""
    selected = set(entry.get("tables") or ())
    favorites = set(entry.get("favorites") or ())
    sid = entry["id"]
    local = {learn_svc.LOCAL}
    out: list[dict[str, Any]] = []
    for name, t in cat.items():
        match: list[str] | None = None
        if words:
            head = (name + " " + (t.comment or "")).lower()
            cols = [c.name for c in t.columns]
            low = [f"{c.name} {c.comment or ''}".lower() for c in t.columns]
            if not all(w in head or any(w in c for c in low) for w in words):
                continue
            match = [c for c, lc in zip(cols, low, strict=True) if any(w in lc for w in words)][:8]
        card = {
            "name": name, "source": sid, "rows": t.rows_estimate, "comment": t.comment or "",
            "selected": (not selected) or name in selected, "access": bool(t.readable),
            **learn_svc.learned_view(root, name, sid, local, state_tables), "columns": len(t.columns),
        }
        if match is not None:
            card["match"] = match
        out.append(card)
    out.sort(key=lambda c: (not _is_favorite(favorites, c["name"]), c["name"].lower()))
    return out


def _file_card(root: Path, entry: dict[str, Any], words: list[str]) -> list[dict[str, Any]]:
    rec = file_svc.import_record(root, entry)
    cols = [c["name"] for c in (rec or {}).get("columns", [])]
    comment = entry["name"]
    if words:
        head = (entry["table"] + " " + comment).lower()
        low = [c.lower() for c in cols]
        if not all(w in head or any(w in c for c in low) for w in words):
            return []
    learned = learn_svc.learned_view(root, f"main.{entry['table']}", learn_svc.LOCAL, {learn_svc.LOCAL, entry["id"]})
    card = {"name": entry["table"], "source": learn_svc.LOCAL, "rows": int(entry["file"].get("rows", 0)), "comment": comment, "selected": True,
            "access": True, **learned, "columns": len(cols)}
    if words:
        card["match"] = [c for c in cols if any(w in c.lower() for w in words)][:8]
    return [card]


async def list_tables(ctx: Context, root: Path, doc: dict[str, Any], source: str | None, search: str | None, refresh: bool) -> dict[str, Any]:
    if source == learn_svc.LOCAL:
        chosen = [e for e in sv.entries(doc) if e.get("type") == "file"]
    else:
        chosen = [sv.find(doc, source)] if source else list(sv.entries(doc))
    words = _words(search)
    tables: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []
    st = learn_svc.state(root)["tables"]
    file_cards: list[dict[str, Any]] = []
    file_favs: set[str] = set()
    for entry in chosen:
        try:
            if entry.get("type") == "file":
                file_cards.extend(_file_card(root, entry, words))
                file_favs.update(entry.get("favorites") or ())  # избранное файлов окно хранит у первого файлового источника, а оно про все файлы
                continue
            if refresh:
                ctx.services.setdefault("rights_checked", {}).pop((str(root), entry["id"]), None)
            cat = await learn_svc.catalog(ctx, root, doc, entry["id"], fresh=refresh, whole=True)
            sv.mark_down(ctx, doc, entry["id"], None)
            tables.extend(cards_of(cat, entry, st, root, words))
        except (ServiceError, AnalystError) as exc:
            err = from_exception(exc)
            if err.code.startswith("pg_"):
                sv.mark_down(ctx, doc, entry["id"], err.message)
            problems.append({"source": entry["id"], "error": err.to_rpc()})
    tables.extend(sorted(file_cards, key=lambda c: (c["name"] not in file_favs, c["name"].lower())))
    diag.count(tables=len(tables))
    return {"tables": tables, "problems": problems}


# --- сколько таблиц можно читать -----------------------------------------------------------------------------------


def access_of(ctx: Context, root: Path, entry: dict[str, Any]) -> dict[str, int] | None:
    """Из каталога в памяти: None, пока его не читали. Считаются таблицы, выбранные для проекта."""
    hit = ctx.services.get("catalogs", {}).get((str(root), entry["id"]))
    if hit is None:
        return None
    chosen = set(entry.get("tables") or ())
    items = [t for n, t in hit[1].items() if not chosen or n in chosen]
    return {"readable": sum(1 for t in items if t.readable), "total": len(items)}


# --- первые строки -------------------------------------------------------------------------------------------------


def select_sql(schema: str | None, table: str, columns: list[str], limit: int, dialect: str) -> str:
    """Запрос выражениями sqlglot: имена таблицы и колонок в кавычках, ничего не склеивается строкой."""
    tbl = exp.Table(this=exp.to_identifier(table, quoted=True), db=exp.to_identifier(schema, quoted=True) if schema else None)
    q = exp.select(*[exp.column(exp.to_identifier(c, quoted=True)) for c in columns]).from_(tbl).limit(limit)
    return q.sql(dialect=dialect)


def _hidden_set(entry: dict[str, Any]) -> set[str]:
    return {h.lower() for h in entry.get("hidden") or ()}


async def rows(ctx: Context, root: Path, doc: dict[str, Any], source: str, table: str, limit: int) -> dict[str, Any]:
    if isinstance(limit, bool) or not 1 <= limit <= MAX_ROWS:
        raise ServiceError("bad_request", T("s_rows_limit", n=MAX_ROWS))
    entry = sv.file_entry(doc, source, table) if source == learn_svc.LOCAL else sv.find(doc, source)
    hidden = _hidden_set(entry)
    if entry.get("type") == "file":
        if table.lower() not in (entry["table"].lower(), f"main.{entry['table']}".lower()):
            raise ServiceError("not_found", T("s_rows_no_table"))
        ex = await an.local_executor(ctx, root)
        schema, name, full = "main", entry["table"], f"main.{entry['table']}"
        names = [c["name"] for c in ((file_svc.import_record(root, entry) or {}).get("columns", []))]
        sql_source, dialect = "local", "duckdb"
    else:
        key = entry["id"]
        cat = await learn_svc.catalog(ctx, root, doc, key, whole=True)
        found = learn_svc.resolve([table], cat)
        if len(found) != 1:
            raise ServiceError("not_found", T("s_rows_no_table"))
        full = next(iter(found))
        cat, _ = await learn_svc._without_blocked(ctx, root, doc, key, cat, {full}, True, None)  # noqa: SLF001 - без права: ошибка сразу, без обращения к данным
        t = cat[full]
        names = [c.name for c in t.columns if c.readable]
        if not names:
            raise sv.no_access_error([full])
        schema, _, name = full.partition(".")
        ex = await sv.get_executor(ctx, root, doc, entry)
        sql_source, dialect = key, "postgres"
    if not names:
        raise ServiceError("not_found", T("s_rows_no_table"))
    lim = entry.get("limits") or sv.DEFAULT_LIMITS
    query = Query(select_sql(schema, name, names, limit + 1, dialect), sql_source, Author.USER)
    try:
        res = await ex.run(query, Limits(seconds=float(lim["seconds"]), rows=limit + 1))
    except AnalystError as exc:
        err = from_exception(exc)
        if err.code == "pg_privilege" and entry.get("type") != "file":
            raise sv.no_access_error([full]) from None
        raise
    try:
        data = pq.read_table(res.path)
    finally:
        ex.release(res.ref)
    more = data.num_rows > limit
    diag.count(rows=min(data.num_rows, limit))
    data = data.slice(0, limit)
    tz = str(doc.get("timezone") or "UTC")
    kinds = {c.name: str(c.type).lower() for c in res.columns}
    cols = colsvc.read(data, data.column_names, tz, "window", kinds)
    return {
        "columns": [{"name": c.name, "type": an.column_type(c.type), "unit": None, "hidden": f"{full}.{c.name}".lower() in hidden} for c in res.columns],
        "rows": [[cell(c[i]) for c in cols] for i in range(data.num_rows)],
        "more": more,
    }


# --- текст для администратора ---------------------------------------------------------------------------------------


def grant_text(role: str, schemas: list[str]) -> str:
    """Только USAGE на схему и SELECT на таблицы схемы; имена роли и схем — правильно закавыченные идентификаторы."""
    names = ", ".join(quote_ident(s) for s in schemas)
    return "\n".join([
        "-- " + str(T("s_grant_comment")),
        f"GRANT USAGE ON SCHEMA {names} TO {quote_ident(role)};",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA {names} TO {quote_ident(role)};",
    ])


async def grant(ctx: Context, root: Path, doc: dict[str, Any], source: str, schemas: list[str] | None) -> dict[str, Any]:
    entry = sv.find(doc, source)
    sv.require_postgres(entry)
    cat = await learn_svc.catalog(ctx, root, doc, entry["id"])
    known = {n.split(".", 1)[0] for n in cat}
    if schemas is None:
        schemas = sorted({n.split(".", 1)[0] for n, t in cat.items() if not t.readable})
    else:
        bad = [s for s in schemas if s not in known]
        if bad:
            raise ServiceError("not_found", T("s_grant_no_schema", name=bad[0][:60]))
        schemas = list(dict.fromkeys(schemas))
    if not schemas:
        return {"sql": "", "schemas": []}
    return {"sql": grant_text(entry["pg"]["user"], schemas), "schemas": schemas}

