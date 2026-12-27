"""0.3.0: каталог говорит, может ли роль читать таблицу (USAGE на схему и SELECT на таблицу или на колонку)."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator

import asyncpg
import pytest

from analyst.knowledge.schema import read_schema
from analyst.sources import PostgresConfig, PostgresExecutor

from conftest import _admin

pytestmark = pytest.mark.anyio

PASSWORD = "lead3-" + secrets.token_hex(8)


@pytest.fixture
async def rights_db(pg: dict) -> AsyncIterator[tuple[str, str]]:
    tag = secrets.token_hex(4)
    db, role = f"lead3_{tag}", f"lead3_r_{tag}"
    adm = await _admin(pg)
    try:
        await adm.execute(f'create role "{role}" login password \'{PASSWORD}\'')
        await adm.execute(f'create database "{db}"')
    finally:
        await adm.close()
    conn = await _admin(pg, db)
    try:
        await conn.execute(f"""
            create schema closed; create schema opened;
            create table opened.t_ok (id int, v int);
            create table opened.t_none (id int);
            create table opened.t_cols (a int, b int, c int);
            create view opened.v_ok as select id from opened.t_ok;
            create table closed.t_hidden (id int);
            revoke all on database "{db}" from public;
            grant connect on database "{db}" to "{role}";
            grant usage on schema opened to "{role}";
            grant select on opened.t_ok, opened.v_ok to "{role}";
            grant select (a, b) on opened.t_cols to "{role}";
            grant select on closed.t_hidden to "{role}";
        """)
    finally:
        await conn.close()
    try:
        yield db, role
    finally:
        adm = await _admin(pg)
        try:
            await adm.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = $1", db)
            await adm.execute(f'drop database if exists "{db}"')
            await adm.execute(f'drop role if exists "{role}"')
        finally:
            await adm.close()


def _executor(pg: dict, db: str, role: str, tmp_path) -> PostgresExecutor:
    cfg = PostgresConfig(host=pg["host"], port=pg["port"], database=db, user=role, password=PASSWORD, ssl="disable")
    return PostgresExecutor(cfg, "s", tmp_path / "results")


async def test_catalog_says_who_can_read(pg, rights_db, tmp_path) -> None:
    db, role = rights_db
    schema = await read_schema(_executor(pg, db, role, tmp_path))
    ok = {n: t.readable for n, t in schema.items()}
    assert ok["opened.t_ok"] is True and ok["opened.v_ok"] is True  # представление — так же
    assert ok["opened.t_none"] is False  # нет SELECT
    assert ok["opened.t_cols"] is True  # право на часть колонок: читать можно
    assert ok["closed.t_hidden"] is False  # SELECT есть, а USAGE на схему нет
    cols = {c.name: c.readable for c in schema["opened.t_cols"].columns}
    assert cols == {"a": True, "b": True, "c": False}
    assert all(not c.readable for c in schema["opened.t_none"].columns)


async def test_readable_part_keeps_fingerprint(pg, rights_db, tmp_path) -> None:
    db, role = rights_db
    t = (await read_schema(_executor(pg, db, role, tmp_path)))["opened.t_cols"]
    part = t.readable_part()
    assert [c.name for c in part.columns] == ["a", "b"]
    assert part.fingerprint == t.fingerprint  # выдача права не считается сменой схемы


async def test_catalog_functions_stay_closed_for_everyone_else(pg, rights_db, tmp_path) -> None:
    """Функции прав разрешены только готовому набору: запрос человека или агента с ними по-прежнему не проходит."""
    from analyst.contracts import AnalystError, Author, Limits, Query

    db, role = rights_db
    ex = _executor(pg, db, role, tmp_path)
    with pytest.raises(AnalystError):
        await ex.run(Query("select has_table_privilege('opened.t_ok', 'SELECT') as x", "s", Author.USER), Limits(seconds=10))
    with pytest.raises(AnalystError):
        await ex.run(Query("select has_column_privilege('opened.t_cols', 'c', 'SELECT') as x", "s", Author.AGENT), Limits(seconds=10))


async def test_table_with_column_rights_only_can_be_queried(pg, rights_db, tmp_path) -> None:
    """Блокировка таблицы (LOCK … ACCESS SHARE) требует права на всю таблицу: при праве на колонки её пропускаем, запрос идёт."""
    from analyst.contracts import Author, Limits, Query

    db, role = rights_db
    ex = _executor(pg, db, role, tmp_path)
    res = await ex.run(Query('select a, b from opened.t_cols', "s", Author.USER), Limits(seconds=10))
    assert res.rows == 0


class _Probe:
    """Каталог из готовых строк; любой запрос к данным записывается и отклоняется."""

    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows
        self.sql: list[str] = []

    async def run_catalog(self, name: str, limits=None):
        from types import SimpleNamespace

        rows = self._rows if name == "columns" else []
        self._last = rows
        return SimpleNamespace(ref=name, rows=len(rows))

    async def read(self, ref: str, offset: int = 0, limit: int = 50):
        return self._rows if ref == "columns" else []

    async def run(self, query, limits):
        from analyst.contracts import AnalystError, ErrorCode

        self.sql.append(query.sql)
        raise AnalystError(ErrorCode.SQL, "нет данных в тесте")


def _row(table: str, col: str, ordinal: int, can_read: bool, col_read: bool) -> dict:
    return {"schema_name": "public", "table_name": table, "kind": "r", "rows_estimate": 10, "table_comment": "", "ordinal": ordinal, "column_name": col,
            "column_type": "integer", "not_null": False, "column_comment": "", "can_read": can_read, "column_can_read": col_read}


async def test_learning_never_asks_for_unreadable_tables_or_columns() -> None:
    from analyst.knowledge import Discoverer
    from analyst.knowledge.discover import DiscoverConfig

    rows = [_row("nogo", "id", 1, False, False), _row("nogo", "secret_col", 2, False, False),
            _row("partial", "a", 1, True, True), _row("partial", "b", 2, True, True), _row("partial", "hidden_c", 3, True, False)]
    probe = _Probe(rows)
    learned = await Discoverer(probe, "s", DiscoverConfig(tables=("public.nogo", "public.partial")), None, {}).learn()
    text = "\n".join(probe.sql)
    assert probe.sql, "читаемая таблица изучается"
    assert "nogo" not in text and "secret_col" not in text  # таблица без права: ни одного запроса
    assert "hidden_c" not in text  # колонка без права: ни в одном запросе
    assert set(learned.tables) == {"public.partial"}
    assert [c.name for c in learned.tables["public.partial"].schema.columns] == ["a", "b"]
