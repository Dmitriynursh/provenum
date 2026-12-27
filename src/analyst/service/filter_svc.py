"""filter.columns и filter.values: по каким колонкам можно отбирать и какие в них значения.

Колонки берутся только из таблиц, которые читают плитки дашборда; скрытые колонки не предлагаются и не читаются. Запросы строятся
выражениями sqlglot, значение поиска идёт параметром. Те же Guard, права и пределы источника, что у обычного запроса.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from sqlglot import exp

from analyst.contracts import AnalystError, Author, Limits, Query
from analyst.service import analyses as an
from analyst.service import columns as colsvc
from analyst.service import dashboards as dsh
from analyst.service import dfilter, learn_svc
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service.errors import ServiceError, from_exception
from analyst.service.i18n import T
from analyst.service.rpc import Context
from analyst.service.util import cell

MAX_DISTINCT = 1000
SHOW = 200
OK_FAMILIES = {"text", "int", "num", "date", "bool"}


async def _catalog(ctx: Context, root: Path, pdoc: dict[str, Any], source: str) -> dict[str, Any]:
    cat = await learn_svc.catalog(ctx, root, pdoc, source, whole=True)
    return {k.lower(): t for k, t in cat.items()}


def _resolve(raw: str, source: str, low: dict[str, Any]) -> str | None:
    """Имя таблицы в каталоге (как записано там) для имени из запроса."""
    if source == "local":
        t = low.get(f"main.{raw}")
        return t.name if t is not None else None
    found = learn_svc.resolve([raw], list(low))
    return low[next(iter(found))].name if len(found) == 1 else None


def tile_reads(root: Path, dash: dict[str, Any]) -> dict[str, set[tuple[str, str]]]:
    """Плитка -> {(источник, сырое имя таблицы)} по всей цепочке её шагов."""
    out: dict[str, set[tuple[str, str]]] = {}
    for tile in dash["tiles"]:
        if not dsh.is_step(tile):
            continue
        try:
            adoc, step = dsh._step_of(root, tile)  # noqa: SLF001
            chain, _ = dsh.chain_steps(root, adoc, step)
        except ServiceError:
            continue
        names = {s["name"].lower() for s in adoc["steps"]}
        reads: set[tuple[str, str]] = set()
        for st in chain:
            if st.get("kind") != "sql":
                continue
            got = dfilter.read_tables(an.sql_of(root, adoc["id"], st), an.step_dialect(st), names)
            for n in got or ():
                reads.add((str(st.get("source") or ""), n))
        out[tile["id"]] = reads
    return out


async def _distinct(ctx: Context, root: Path, pdoc: dict[str, Any], source: str, schema: str | None, table: str, cols: list[str]) -> dict[str, int | None]:
    """Число разных значений каждой колонки одним чтением таблицы; не вышло — None (неизвестно)."""
    tbl = exp.Table(this=exp.to_identifier(table, quoted=True), db=exp.to_identifier(schema, quoted=True) if schema else None)
    items = [exp.alias_(exp.Count(this=exp.Distinct(expressions=[exp.column(exp.to_identifier(c, quoted=True))])), f"c{i}", quoted=False) for i, c in enumerate(cols)]
    sql = exp.select(*items).from_(tbl).sql(dialect="duckdb" if source == "local" else "postgres")
    try:
        data = await _run(ctx, root, pdoc, source, sql, {})
    except (AnalystError, ServiceError):
        return {c: None for c in cols}
    row = data.to_pylist()[0] if data.num_rows else {}
    return {c: (int(row[f"c{i}"]) if row.get(f"c{i}") is not None else None) for i, c in enumerate(cols)}


async def _run(ctx: Context, root: Path, pdoc: dict[str, Any], source: str, sql: str, params: dict[str, Any]) -> Any:
    if source == "local":
        ex = await an.local_executor(ctx, root)
        entry = None
        limits = Limits()
        sid = "local"
    else:
        entry = sv.find(pdoc, source)
        ex = await sv.get_executor(ctx, root, pdoc, entry)
        lim = entry.get("limits") or sv.DEFAULT_LIMITS
        limits = Limits(seconds=float(lim["seconds"]), rows=int(lim["rows"]))
        sid = entry["id"]
    res = await ex.run(Query(sql, sid, Author.USER, params), limits)
    try:
        return pq.read_table(res.path)
    finally:
        ex.release(res.ref)


async def columns(ctx: Context, root: Path, dash: dict[str, Any]) -> dict[str, Any]:
    pdoc = pj.load_doc(root)
    reads = tile_reads(root, dash)
    hidden = dfilter.hidden_columns(root)
    by_source: dict[str, set[str]] = {}
    for rs in reads.values():
        for src, raw in rs:
            if src:
                by_source.setdefault(src, set()).add(raw)
    found: dict[tuple[str, str], tuple[str, Any, set[str]]] = {}  # (источник, таблица каталога) -> (сырое имя, схема таблицы, плитки)
    cats: dict[str, dict[str, Any]] = {}
    for src, raws in by_source.items():
        try:
            cats[src] = await _catalog(ctx, root, pdoc, src)
        except (AnalystError, ServiceError):
            continue
        for raw in raws:
            name = _resolve(raw, src, cats[src])
            if name is None:
                continue
            tiles = {tid for tid, rs in reads.items() if (src, raw) in rs}
            old = found.get((src, name))
            found[(src, name)] = (raw, cats[src][name.lower()], (old[2] if old else set()) | tiles)
    entries: dict[tuple[str, str], dict[str, Any]] = {}
    for (src, name), (_raw, table, tiles) in sorted(found.items()):
        schema, _, bare = name.rpartition(".")
        local = src == "local"
        shown = name.removeprefix("main.") if local else name
        cols = [c for c in table.columns if c.readable and c.family in OK_FAMILIES and (src.lower(), shown.lower(), c.name.lower()) not in hidden]
        counts = await _distinct(ctx, root, pdoc, src, None if local else schema, bare, [c.name for c in cols]) if cols else {}
        for c in cols:
            n = counts.get(c.name)
            if n is not None and n > MAX_DISTINCT:
                continue
            e = entries.setdefault((c.name.lower(), c.family), {"label": c.name, "targets": [], "distinct": 0, "tiles": [], "_known": True})
            e["targets"].append({"source": src, "table": shown, "column": c.name})
            e["tiles"] = sorted(set(e["tiles"]) | tiles)
            if n is None:
                e["_known"] = False
            else:
                e["distinct"] = max(e["distinct"], n)
    out = []
    for e in entries.values():
        out.append({"label": e["label"], "targets": e["targets"], "distinct": e["distinct"] if e.pop("_known") else None, "tiles": e["tiles"]})
        e.pop("_known", None)
    return {"columns": sorted(out, key=lambda c: (c["label"].lower(), len(c["targets"])))}


def _like(text: str) -> str:
    return "%" + text.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


async def values(ctx: Context, root: Path, target: dict[str, str], search: str | None) -> dict[str, Any]:
    pdoc = pj.load_doc(root)
    src, table, column = target["source"], target["table"], target["column"]
    if (src.lower(), table.lower(), column.lower()) in dfilter.hidden_columns(root):
        raise ServiceError("not_found", T("s_flt_hidden_col"))
    allowed = False
    cat: dict[str, Any] = {}
    for did in dsh.ids(root):
        dash = dsh.load(root, did)
        reads = tile_reads(root, dash)
        raws = {raw for rs in reads.values() for s, raw in rs if s == src}
        if not raws:
            continue
        cat = cat or await _catalog(ctx, root, pdoc, src)
        for raw in raws:
            name = _resolve(raw, src, cat)
            if name is not None and (name.removeprefix("main.") if src == "local" else name).lower() == table.lower():
                allowed = True
        if allowed:
            break
    if not allowed:
        raise ServiceError("not_found", T("s_flt_not_tile_table"))
    t = cat[(f"main.{table}" if src == "local" else table).lower()]
    col = next((c for c in t.columns if c.name.lower() == column.lower() and c.readable), None)
    if col is None:
        raise ServiceError("not_found", T("s_flt_no_column", column=column, table=table))
    schema, _, bare = t.name.rpartition(".")
    dialect = "duckdb" if src == "local" else "postgres"
    tbl = exp.Table(this=exp.to_identifier(bare, quoted=True), db=exp.to_identifier(None if src == "local" else schema, quoted=True) if schema and src != "local" else None)
    ccol = exp.column(exp.to_identifier(col.name, quoted=True))
    q = exp.select(exp.alias_(ccol.copy(), "value", quoted=False), exp.alias_(exp.Count(this=exp.Star()), "n", quoted=False)).from_(tbl)
    params: dict[str, Any] = {}
    if search and search.strip():
        params["needle"] = _like(search.strip())
        like = exp.ILike(this=exp.Cast(this=ccol.copy(), to=exp.DataType.build("text")), expression=exp.Literal.string("__needle__"))
        q = q.where(exp.Escape(this=like, expression=exp.Literal.string("!")))
    q = q.group_by(ccol.copy()).order_by(exp.Ordered(this=exp.column("n"), desc=True), exp.Ordered(this=exp.column("value"))).limit(SHOW + 1)
    sql = q.sql(dialect=dialect).replace("'__needle__'", "{{needle}}")
    try:
        data = await _run(ctx, root, pdoc, src, sql, params)
    except AnalystError as exc:
        raise from_exception(exc) from None
    cols = colsvc.read(data, ["value", "n"], str(pdoc.get("timezone") or "UTC"), "window", {})
    rows = [{"value": cell(cols[0][i]), "count": int(cols[1][i])} for i in range(data.num_rows)]
    return {"values": rows[:SHOW], "more": len(rows) > SHOW}
