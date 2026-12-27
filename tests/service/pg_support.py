"""Учебный сервер для тестов службы. Нет сервера или баз — тесты пропускаются."""

from __future__ import annotations

import json
import socket

import pytest

from analyst.app import default_paths


def pg_info() -> dict:
    path = default_paths().shared / "pg.json"
    if not path.exists():
        pytest.skip("нет .local/pg.json: учебный сервер не создан (scripts/pg.ps1)")
    info = json.loads(path.read_text(encoding="utf-8"))
    try:
        socket.create_connection((info["host"], int(info["port"])), timeout=2).close()
    except OSError:
        pytest.skip("учебный сервер не отвечает")
    return info


def pg_cfg(info: dict, role: str = "reader", database: str = "bench_clear", **over) -> dict:
    return {"host": info["host"], "port": int(info["port"]), "database": database, "user": info[role]["user"], "ssl": "disable", **over}


def direct_rows(sql: str, database: str = "bench_clear") -> list[tuple]:
    """Прямой запрос мимо службы: с ним сверяются значения."""
    import asyncio

    import asyncpg

    info = pg_info()

    async def go():
        conn = await asyncpg.connect(host=info["host"], port=int(info["port"]), database=database,
                                     user=info["reader"]["user"], password=info["reader"]["password"], timeout=5)
        try:
            return [tuple(r.values()) for r in await conn.fetch(sql)]
        finally:
            await conn.close()

    return asyncio.run(go())


def all_tables(svc, project: str, source: str = "база") -> list[str]:
    """Программа сама не изучает источник целиком: тест, которому нужны знания обо всём, называет все таблицы."""
    return [t["name"] for t in svc.call("source.tables", {"project": project, "source": source})]


# --- 0.3.0: база с ролью, у которой права выданы не на всё ---------------------------------------------------------

RIGHTS_SCHEMA = """
create schema closed;
create schema opened;
create table public.orders (order_id int primary key, order_date date, amount numeric(12,2), qty int, region text);
insert into public.orders select g, date '2024-01-01' + g % 300, 10 + g % 97, g % 7, (array['north','south','east'])[1 + g % 3] from generate_series(1, 500) g;
create table public.nogo (id int, secret text);
insert into public.nogo values (1, 'x'), (2, 'y');
create table public.partial (a int, b int, c int);
insert into public.partial values (1, 2, 3), (4, 5, 6);
insert into public.partial select g % 7, 100 + g, g % 3 from generate_series(1, 60) g;
create table closed.t_hidden (id int);
create table opened.t_new (id int, v text);
comment on table public.nogo is 'Витрина по месторождениям';
comment on column public.nogo.secret is 'Добыча нефти, м3';
insert into opened.t_new values (1, 'a');
"""


def make_rights_db(info: dict, tag: str) -> tuple[str, str, str]:
    """База `lead3_<tag>` и роль `lead3_r_<tag>`: читать можно public.orders и часть колонок public.partial; public.nogo, closed.t_hidden и opened.t_new — нет.
    Возвращает (база, роль, пароль). Убирается `drop_rights_db`."""
    import asyncio

    import asyncpg

    db, role, password = f"lead3_{tag}", f"lead3_r_{tag}", f"p-{tag}-lead3"
    adm = info["admin"]

    async def go(database: str, *sql: str) -> None:
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database=database)
        try:
            for q in sql:
                await c.execute(q)
        finally:
            await c.close()

    asyncio.run(go("postgres", f'create role "{role}" login password \'{password}\'', f'create database "{db}"'))
    asyncio.run(go(db, RIGHTS_SCHEMA, f'revoke all on database "{db}" from public', f'grant connect on database "{db}" to "{role}"',
                   "revoke create on schema public from public", f'grant usage on schema public to "{role}"',
                   f'grant select on public.orders to "{role}"', f'grant select (a, b) on public.partial to "{role}"',
                   f'grant select on closed.t_hidden to "{role}"', f'grant usage on schema opened to "{role}"', "analyze"))
    return db, role, password


def sql_as_admin(info: dict, database: str, *sql: str) -> None:
    import asyncio

    import asyncpg

    adm = info["admin"]

    async def go() -> None:
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database=database)
        try:
            for q in sql:
                await c.execute(q)
        finally:
            await c.close()

    asyncio.run(go())


def drop_rights_db(info: dict, db: str, role: str) -> None:
    sql_as_admin(info, "postgres", f'drop database if exists "{db}" with (force)', f'drop role if exists "{role}"')
