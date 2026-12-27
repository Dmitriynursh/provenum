"""Команды договора, которые ещё не сделаны: понятный отказ `not_implemented`, а не «неизвестная команда»."""

from __future__ import annotations

from typing import Any

from analyst.service.errors import ServiceError
from analyst.service.rpc import REGISTRY, Context, Method
from analyst.service.i18n import T

PENDING = (
    
    
)


def _make(name: str):
    async def handler(ctx: Context, p: dict[str, Any]) -> Any:
        raise ServiceError("not_implemented", T("s_m_stubs_001", name=name))

    return handler


for _name in PENDING:
    if _name not in REGISTRY:
        REGISTRY[_name] = Method(_name, _make(_name), "any", False, False)
