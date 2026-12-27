"""Учебный сервер: данные для входа лежат в .local/pg.json основной папки (её находят через git).

Нет файла или сервер не отвечает — тесты с базой пропускаются с причиной. Пропуск — не успех, это видно в итоге.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest

from analyst.sources import PostgresConfig, PostgresExecutor


def _pg_json() -> Path | None:
    try:
        common = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, check=True, cwd=Path(__file__).parent,
        ).stdout.strip()
    except Exception:
        return None
    path = Path(common).parent / ".local" / "pg.json"
    return path if path.is_file() else None


def _load() -> dict | None:
    p = _pg_json()
    return json.loads(p.read_text(encoding="utf8")) if p else None


@pytest.fixture(scope="session")
def pg() -> dict:
    cfg = _load()
    if cfg is None:
        pytest.skip("нет .local/pg.json: учебный сервер не поднят")
    return cfg


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


async def _admin(pg: dict, database: str = "postgres") -> asyncpg.Connection:
    a = pg["admin"]
    try:
        return await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=database, timeout=5)
    except Exception as e:  # сервер не отвечает — пропуск, а не падение
        pytest.skip(f"учебный сервер не отвечает: {type(e).__name__}")


def cfg_for(pg: dict, role: str, database: str, **kw) -> PostgresConfig:
    r = pg[role]
    return PostgresConfig(host=pg["host"], port=pg["port"], database=database, user=r["user"], password=r["password"], ssl=kw.pop("ssl", "disable"), **kw)


SCHEMA = """
create table public.sales (id serial primary key, region text, amount numeric(18,2), n numeric, d date, ts timestamptz, note text);
insert into public.sales (region, amount, n, d, ts, note) values
 ('north', 100.10, 123456789012345678.123456, '2024-01-05', '2024-01-05 10:00+00', 'a'),
 ('south', 200.20, 0.1, '2024-01-20', '2024-01-20 10:00+00', 'it''s; drop table sales; --'),
 ('north', 300.30, null, '2024-02-03', '2024-02-03 10:00+00', null),
 ('east', 1.50, 1.50, '2024-03-01', '2024-03-01 10:00+00', 'x');
create table public.big as select g as i, (g * 1.1)::numeric(12,3) as v from generate_series(1, 5000) g;
create function public.sneaky() returns int language sql volatile as 'insert into public.sales(region) values (''z'') returning 1';
create view public.v_sleepy as select region, pg_sleep(0)::text as s from public.sales;
create view public.v_plain as select region, amount from public.sales;
"""


@pytest.fixture
async def db(pg: dict) -> AsyncIterator[str]:
    """Отдельная база с уникальным именем; удаляется после теста."""
    name = f"t_core_{uuid.uuid4().hex[:12]}"
    adm = await _admin(pg)
    reader, writer = pg["reader"]["user"], pg["writer"]["user"]
    try:
        await adm.execute(f'create database "{name}"')
    finally:
        await adm.close()
    conn = await _admin(pg, name)
    try:
        await conn.execute(SCHEMA)
        await conn.execute(f'revoke all on database "{name}" from public')
        await conn.execute(f'grant connect on database "{name}" to "{reader}", "{writer}"')
        await conn.execute(f'grant usage on schema public to "{reader}", "{writer}"')
        await conn.execute(f'grant select on all tables in schema public to "{reader}", "{writer}"')
        await conn.execute(f'grant insert, update, delete on public.sales to "{writer}"')
    finally:
        await conn.close()
    try:
        yield name
    finally:
        adm = await _admin(pg)
        try:
            await adm.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = $1", name)
            await adm.execute(f'drop database if exists "{name}"')
        finally:
            await adm.close()


@pytest.fixture
def make_executor(pg: dict, db: str, tmp_path):
    def make(role: str = "reader", **kw) -> PostgresExecutor:
        guard = kw.pop("guard", None)
        return PostgresExecutor(cfg_for(pg, role, db, **kw), "s", tmp_path / "results", guard)

    return make
