"""Общие помощники тестов агента (отдельный модуль: имя conftest занято и в других папках тестов)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Coroutine
from typing import Any

import pytest

from analyst.app import default_paths


def run(coro: Coroutine[Any, Any, Any]) -> Any:
    return asyncio.run(coro)


# --- учебный сервер для тестов полного пути ------------------------------------------------------------------

SHARED = default_paths().shared


def server_info():
    path = SHARED / "pg.json"
    if not path.exists():
        pytest.skip("нет .local/pg.json: учебный сервер не создан (scripts/pg.ps1)")
    return json.loads(path.read_text(encoding="utf-8"))


async def _direct(database: str, sql: str):
    import asyncpg

    info = server_info()
    try:
        conn = await asyncpg.connect(
            host=info["host"], port=int(info["port"]), database=database,
            user=info["reader"]["user"], password=info["reader"]["password"], timeout=5,
        )
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"сервер {info['host']}:{info['port']} или база {database} недоступны: {type(exc).__name__}")
    try:
        return await conn.fetchval(sql)
    except asyncpg.UndefinedTableError:
        pytest.skip(f"в базе {database} нет нужных таблиц (базы пересоздаются)")
    finally:
        await conn.close()


def direct(database: str, sql: str):
    """Прямой запрос к серверу, мимо агента: с ним сверяются ответы (числа в тест не вписываются)."""
    return asyncio.run(_direct(database, sql))


