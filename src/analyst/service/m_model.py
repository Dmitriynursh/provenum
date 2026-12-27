"""Команды модели (model.*): лёгкий модуль, подключается вместе с app.info, не тянет разбор SQL и агента."""

from __future__ import annotations

from typing import Any

from analyst.service import model_svc as ms
from analyst.service.rpc import Context, rpc
from analyst.service.schema import enum, obj

PRICE = obj({"input": str, "cached": str, "output": str})
MODEL = obj({"provider": enum("anthropic", "openai_compat"), "model": str, "turnLimit": str, "monthLimit": str},
            {"baseUrl": str, "key": str, "price": PRICE})
@rpc("model.status", obj())
async def model_status(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.status(ctx)


@rpc("model.configure", MODEL, op=True)
async def model_configure(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.configure(ctx, p)


@rpc("model.forget", obj(), op=True)
async def model_forget(ctx: Context, p: dict[str, Any]) -> Any:
    return ms.forget(ctx)


@rpc("model.test", obj())
async def model_test(ctx: Context, p: dict[str, Any]) -> Any:
    return await ms.test(ctx)


