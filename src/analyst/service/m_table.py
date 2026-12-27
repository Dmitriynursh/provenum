"""Выбор данных: table.list, table.rows, source.grant."""

from __future__ import annotations

from typing import Any

from analyst.service import projects as pj
from analyst.service import table_svc
from analyst.service.rpc import Context, rpc
from analyst.service.schema import list_of, obj


@rpc("table.list", obj({"project": str}, {"source": str, "search": str, "refresh": bool}))
async def table_list(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    pj.require_trusted(ctx, root)
    return await table_svc.list_tables(ctx, root, doc, p.get("source"), p.get("search"), bool(p.get("refresh")))


@rpc("table.rows", obj({"project": str, "source": str, "table": str, "limit": int}))
async def table_rows(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    pj.require_trusted(ctx, root)
    return await table_svc.rows(ctx, root, doc, p["source"], p["table"], p["limit"])


@rpc("source.grant", obj({"project": str, "source": str}, {"schemas": list_of(str)}))
async def source_grant(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    pj.require_trusted(ctx, root)
    return await table_svc.grant(ctx, root, doc, p["source"], p.get("schemas"))
