"""Команды модели (model.*): лёгкий модуль, подключается вместе с app.info, не тянет разбор SQL и агента."""

from __future__ import annotations

from typing import Any

from analyst.service import model_svc as ms
from analyst.service.rpc import Context, rpc
from analyst.service.schema import enum, list_of, obj

PRICE = obj({"input": str, "cached": str, "output": str})
MODEL = obj({"provider": enum("anthropic", "openai_compat"), "model": str, "turnLimit": str, "monthLimit": str},
            {"baseUrl": str, "key": str, "price": PRICE})
KIND = enum("anthropic", "openai", "deepseek", "local", "custom")


@rpc("model.status", obj())
async def model_status(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.status(ctx)


@rpc("model.configure", MODEL, op=True)
async def model_configure(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.configure(ctx, p)


@rpc("model.forget", obj(), op=True)
async def model_forget(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.forget(ctx)


@rpc("model.test", obj({}, {"connection": str, "model": str}))
async def model_test(ctx: Context, p: dict[str, Any]) -> Any:
    return await ms.test(ctx, p.get("connection"), p.get("model"))


@rpc("model.save", obj({"kind": KIND, "models": list_of(obj({"id": str}, {"price": PRICE}))}, {"id": str, "name": str, "baseUrl": str, "key": str}), op=True)
async def model_save(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.save(ctx, p)


@rpc("model.use", obj({"connection": str, "model": str}), op=True)
async def model_use(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.use(ctx, p["connection"], p["model"])


@rpc("model.remove", obj({"connection": str}), op=True)
async def model_remove(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.remove(ctx, p["connection"])


@rpc("model.limits", obj({"turnLimit": str, "monthLimit": str}), op=True)
async def model_limits(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.set_limits(ctx, p["turnLimit"], p["monthLimit"])


@rpc("model.list", obj({"kind": KIND}, {"id": str, "baseUrl": str, "key": str}))
async def model_list(ctx: Context, p: dict[str, Any]) -> Any:
    return await ms.available(ctx, p)


@rpc("model.local", obj())
async def model_local(ctx: Context, p: dict[str, Any]) -> Any:
    return await ms.local(ctx)


