"""Команды внешних инструментов: mcp.*."""

from __future__ import annotations

from typing import Any

from analyst.service import mcp_svc as mc
from analyst.service.rpc import Context, rpc
from analyst.service.schema import any_, enum, list_of, obj


@rpc("mcp.list", obj())
async def mcp_list(ctx: Context, p: dict[str, Any]) -> Any:
    return mc.view(ctx)


@rpc("mcp.save", obj({"name": str, "kind": enum("command", "http")},
                     {"id": str, "on": bool, "command": str, "args": list_of(str), "env": any_, "url": str, "key": str, "forgetKey": bool}), op=True)
async def mcp_save(ctx: Context, p: dict[str, Any]) -> Any:
    env = p.get("env")
    if env is not None and not (isinstance(env, dict) and all(isinstance(v, str) for v in env.values())):
        from analyst.service.errors import ServiceError
        from analyst.service.i18n import T

        raise ServiceError("bad_request", T("s_mcp_bad_env"))
    return mc.save(ctx, p)


@rpc("mcp.remove", obj({"id": str}), op=True)
async def mcp_remove(ctx: Context, p: dict[str, Any]) -> Any:
    return mc.remove(ctx, p["id"])


@rpc("mcp.tools", obj({"id": str, "on": list_of(str)}), op=True)
async def mcp_tools(ctx: Context, p: dict[str, Any]) -> Any:
    return mc.set_tools(ctx, p["id"], p["on"])


@rpc("mcp.check", obj({"id": str}))
async def mcp_check(ctx: Context, p: dict[str, Any]) -> Any:
    return await mc.check(ctx, p["id"])
