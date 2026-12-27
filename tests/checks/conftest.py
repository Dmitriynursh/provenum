"""Учебный сервер для проверок по данным: вход — .local/pg.json основной папки (её находят через git).

Нет файла или сервер не отвечает — тесты с базой пропускаются с причиной. База у каждого теста своя,
`t_checks_<случайное>`, в конце удаляется. Роль — только чтение, защита — настоящая `SqlGuard`.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest

from analyst.checks.evaluate import CaseKnowledge
from analyst.contracts import Column, Fact, FactKind, FactStatus, Table
from analyst.guard import SqlGuard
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


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def pg() -> dict:
    path = _pg_json()
    if path is None:
        pytest.skip("нет .local/pg.json: учебный сервер не поднят")
    return json.loads(path.read_text(encoding="utf8"))


async def _admin(pg: dict, database: str = "postgres") -> asyncpg.Connection:
    a = pg["admin"]
    try:
        return await asyncpg.connect(
            host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=database, timeout=5
        )
    except Exception as exc:
        pytest.skip(f"учебный сервер не отвечает: {type(exc).__name__}")


SCHEMA = """
create table public.orders (po_id int primary key, supplier_id int, ordered_at date, currency text, amount numeric(18,2));
insert into public.orders select g, 1 + g % 4, date '2026-11-01' + g,
  case when g in (11, 12) then 'USD' else 'KZT' end, g * 100 from generate_series(1, 12) g;
create table public.items (po_id int, line_no int, amount numeric(18,2), primary key (po_id, line_no));
insert into public.items select p, l, 10 from generate_series(1, 6) p, generate_series(1, 3) l;
insert into public.items select p, 1, 10 from generate_series(7, 12) p;
create table public.payments (payment_id int primary key, po_id int, amount numeric(18,2));
insert into public.payments select g, 1 + (g - 1) / 2, 50 from generate_series(1, 8) g;
create table public.fx (cur text primary key, rate numeric(18,4));
insert into public.fx values ('KZT', 1), ('USD', 470), ('EUR', 510);
create table public.emp_rates (emp_id int primary key, hourly_rate numeric(18,2));
insert into public.emp_rates select g, 1000 + g from generate_series(1, 30) g;
create table public.staff (id int primary key, dept text, salary numeric(18,2), bonus numeric(18,2), email text, hired date);
insert into public.staff select g,
  case when g <= 12 then 'A' when g <= 22 then 'B' when g <= 29 then 'C' else 'D' end,
  1000 + g, case when g in (3, 4) then 500 else null end, 'p' || g || '@x.kz', date '2020-01-01' + g
from generate_series(1, 30) g;
create table public.lines (po_id int, line_no int, amount numeric(18,2), primary key (po_id, line_no));
insert into public.lines select p, l, 10 from generate_series(1, 12) p, generate_series(1, 6) l;
create table public.customers (id int primary key, name text, tier text);
insert into public.customers select g, 'c' || g, case when g <= 3 then 'gold' else 'std' end from generate_series(1, 6) g;
create table public.sales (sale_id int primary key, customer_id int, sold_at date, region text, qty int, price numeric(18,2), amount numeric(18,2), cur text);
insert into public.sales select g, 1 + g % 6, date '2026-01-01' + g * 3, (array['N','S','E','W'])[1 + g % 4],
  1 + g % 5, 10 + (g % 7) * 10, (1 + g % 5) * (10 + (g % 7) * 10), case when g % 3 = 0 then 'USD' else 'KZT' end from generate_series(1, 120) g;
"""


def _t(name: str, cols: list[tuple[str, str]]) -> Table:
    return Table(name, tuple(Column(n, t) for n, t in cols))


def _k(fid: str, table: str, cols: list[str]) -> Fact:
    return Fact(fid, table, FactKind.KEY, "ключ", {"columns": cols, "unique": True}, FactStatus.CONFIRMED)


TABLES = (
    _t("public.orders", [("po_id", "integer"), ("supplier_id", "integer"), ("ordered_at", "date"), ("currency", "text"), ("amount", "numeric(18,2)")]),
    _t("public.items", [("po_id", "integer"), ("line_no", "integer"), ("amount", "numeric(18,2)")]),
    _t("public.payments", [("payment_id", "integer"), ("po_id", "integer"), ("amount", "numeric(18,2)")]),
    _t("public.lines", [("po_id", "integer"), ("line_no", "integer"), ("amount", "numeric(18,2)")]),
    _t("public.customers", [("id", "integer"), ("name", "text"), ("tier", "text")]),
    _t("public.sales", [("sale_id", "integer"), ("customer_id", "integer"), ("sold_at", "date"), ("region", "text"), ("qty", "integer"), ("price", "numeric(18,2)"), ("amount", "numeric(18,2)"), ("cur", "text")]),
    _t("public.fx", [("cur", "text"), ("rate", "numeric(18,4)")]),
    _t("public.emp_rates", [("emp_id", "integer"), ("hourly_rate", "numeric(18,2)")]),
    _t("public.staff", [("id", "integer"), ("dept", "text"), ("salary", "numeric(18,2)"), ("bonus", "numeric(18,2)"), ("email", "text"), ("hired", "date")]),
)
FACTS = (
    _k("k-1", "public.orders", ["po_id"]),
    _k("k-2", "public.items", ["po_id", "line_no"]),
    _k("k-3", "public.payments", ["payment_id"]),
    _k("k-4", "public.staff", ["id"]),
    _k("k-9", "public.lines", ["po_id", "line_no"]),
    _k("k-10", "public.customers", ["id"]),
    _k("k-11", "public.sales", ["sale_id"]),
    _k("k-13", "public.fx", ["cur"]),
    _k("k-14", "public.emp_rates", ["emp_id"]),
    Fact("k-12", "public.sales", FactKind.RELATION, "продажа — клиенту", {"from": ["customer_id"], "to": "public.customers", "to_columns": ["id"], "type": "many_to_one"}, FactStatus.VERIFIED),
    Fact("k-5", "public.orders", FactKind.DATE, "дата заказа", {"column": "ordered_at", "role": "main"}, FactStatus.CONFIRMED),
    Fact("k-6", "public.orders", FactKind.UNIT, "валюта", {"column": "amount", "unit_column": "currency"}, FactStatus.CONFIRMED),
    Fact("k-7", "public.items", FactKind.UNIT, "единица строки не задана", {"column": "amount", "unit": "KZT"}, FactStatus.CONFIRMED),
    Fact("k-8", "public.payments", FactKind.UNIT, "платежи в тенге", {"column": "amount", "unit": "KZT"}, FactStatus.CONFIRMED),
)


@pytest.fixture(scope="module")
def knowledge() -> CaseKnowledge:
    return CaseKnowledge(TABLES, FACTS)


@pytest.fixture
def knowledge_no_facts() -> CaseKnowledge:
    return CaseKnowledge(TABLES, ())


@pytest.fixture(scope="module")
async def db(pg: dict) -> AsyncIterator[str]:
    name = f"t_checks_{uuid.uuid4().hex[:12]}"
    adm = await _admin(pg)
    reader = pg["reader"]["user"]
    try:
        await adm.execute(f'create database "{name}"')
    finally:
        await adm.close()
    conn = await _admin(pg, name)
    try:
        await conn.execute(SCHEMA)
        await conn.execute(f'revoke all on database "{name}" from public')
        await conn.execute(f'grant connect on database "{name}" to "{reader}"')
        await conn.execute(f'grant usage on schema public to "{reader}"')
        await conn.execute(f'grant select on all tables in schema public to "{reader}"')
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


@pytest.fixture(scope="module")
def probe(pg: dict, db: str, tmp_path_factory) -> PostgresExecutor:
    r = pg["reader"]
    cfg = PostgresConfig(
        host=pg["host"], port=pg["port"], database=db, user=r["user"], password=r["password"], ssl="disable"
    )
    return PostgresExecutor(cfg, "warehouse", tmp_path_factory.mktemp("results"), SqlGuard())
