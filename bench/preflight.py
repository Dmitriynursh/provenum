"""Осмотр перед живым прогоном (`python -m bench check --live`): при любом «нет» прогон не начинается.

Проверяется: сервер отвечает (все базы набора), свободных подключений хватает, знания подготовлены и отпечатки сходятся с
`prepare.json` (и с манифестом продолжаемого прогона), цена для выбранной модели есть, ключ есть (только «да» или «нет»,
сам ключ не читается в вывод), место на диске есть.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bench.config import load_server_info, own_local
from bench.prepare import knowledge_state
from bench.taskset import TaskSet


@dataclass(frozen=True, slots=True)
class Item:
    name: str
    ok: bool
    detail: str


async def _server(ts: TaskSet, need_free: int) -> list[Item]:
    import asyncpg

    info = load_server_info()
    if info is None:
        return [Item("сервер отвечает", False, "нет .local/pg.json: scripts\\\\pg.ps1 start"),
                Item("свободных подключений", False, "сервер не проверен")]
    bad: list[str] = []
    free = None
    for src in ts.sources():
        try:
            c = await asyncio.wait_for(asyncpg.connect(info.dsn("reader", src)), 8)
        except Exception as exc:  # noqa: BLE001
            bad.append(f"{src}: {type(exc).__name__}")
            continue
        try:
            await c.fetchval("select 1")
            if free is None:
                mx = int(await c.fetchval("select setting::int from pg_settings where name = 'max_connections'"))
                res = int(await c.fetchval("select setting::int from pg_settings where name = 'superuser_reserved_connections'"))
                used = int(await c.fetchval("select count(*) from pg_stat_activity"))
                free = mx - res - used
        finally:
            await c.close()
    items = [Item("сервер отвечает", not bad, "; ".join(bad) if bad else f"баз: {len(ts.sources())}")]
    items.append(Item("свободных подключений хватает", free is not None and free >= need_free,
                      "не проверено" if free is None else f"свободно {free}, нужно не меньше {need_free}"))
    return items


def knowledge_item(ts: TaskSet, conditions: set[str], manifest_path: Path | None = None, strict: bool = True) -> Item:
    if not (conditions & {"auto", "confirmed"}):
        return Item("знания подготовлены, отпечатки сходятся", True, "условия без знаний")
    now = knowledge_state(ts)
    if now is None:
        return Item("знания подготовлены, отпечатки сходятся", False, "нет знаний: python -m bench prepare")
    prep = (ts.projects / "prepare.json") if ts.projects else None
    if (prep is None or not prep.exists()) and not strict:  # агент без сети: знания собраны не командой prepare, сверять не с чем
        return Item("знания подготовлены, отпечатки сходятся", True, "знания есть; prepare.json нет, отпечатки не сверены")
    if prep is None or not prep.exists():
        return Item("знания подготовлены, отпечатки сходятся", False, "нет prepare.json: python -m bench prepare")
    recorded = json.loads(prep.read_text(encoding="utf-8")).get("sources", {})
    for src, fp in now.items():
        rec = recorded.get(src, {})
        for k in ("auto", "confirmed"):
            if rec.get(f"{k}_fingerprint") != fp[k]:
                return Item("знания подготовлены, отпечатки сходятся", False,
                            f"отпечаток {k} у источника {sorted(now).index(src) + 1} не совпал с prepare.json: знания менялись после подготовки")
    if manifest_path is not None and manifest_path.exists():
        have = json.loads(manifest_path.read_text(encoding="utf-8")).get("knowledge") or {}
        for src, fps in have.items():
            for k, v in fps.items():
                if now.get(src, {}).get(k) != v:
                    return Item("знания подготовлены, отпечатки сходятся", False, "не совпали с манифестом продолжаемого прогона")
    return Item("знания подготовлены, отпечатки сходятся", True, f"источников {len(now)}")


def price_item(provider: str, model: str) -> Item:
    from analyst.models.base import ModelConfigError
    from analyst.models.pricing import PriceTable

    try:
        PriceTable.load().price_for(provider, model)
        return Item("цена для модели есть", True, f"{provider}/{model}")
    except ModelConfigError:
        return Item("цена для модели есть", False, f"нет цены для {provider}/{model} в prices.toml")


def key_item(key_name: str | None) -> Item:
    if not key_name:
        return Item("ключ есть", True, "ключ не нужен (свой сервер)")
    from analyst.models.base import ModelConfigError
    from analyst.models.keys import get_key

    try:
        get_key(key_name)
        return Item("ключ есть", True, "да")
    except ModelConfigError:
        return Item("ключ есть", False, "нет")


def disk_item(path: Path, need_gb: float) -> Item:
    path.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(path).free / 1e9
    return Item("место на диске есть", free >= need_gb, f"свободно {free:.1f} ГБ, нужно не меньше {need_gb:g}")


def run_preflight(ts: TaskSet, *, conditions: set[str], provider: str, model: str, key_name: str | None,
                  need_connections: int = 20, need_disk_gb: float = 2.0, manifest_path: Path | None = None,
                  disk_path: Path | None = None, network: bool = True) -> list[Item]:
    items = asyncio.run(_server(ts, need_connections))
    items.append(knowledge_item(ts, conditions, manifest_path, strict=network))
    if network:  # ключ и цена нужны только агенту, который ходит в сеть
        items.append(price_item(provider, model))
        items.append(key_item(key_name))
    items.append(disk_item(disk_path or own_local(), need_disk_gb))
    return items


def render(items: list[Item]) -> str:
    L = ["Осмотр перед живым прогоном:"]
    for i in items:
        L.append(f"  [{'да ' if i.ok else 'НЕТ'}] {i.name}: {i.detail}")
    L.append("Итог: " + ("можно начинать" if all(i.ok for i in items) else "живой прогон не начинается: есть «нет»"))
    return "\n".join(L)
