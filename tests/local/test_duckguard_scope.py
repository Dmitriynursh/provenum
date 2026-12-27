"""Видимость имён WITH: каждый ответ защиты сверяется с тем, что DuckDB на самом деле прочитала.

В окружении есть настоящая таблица tt (значения «TABLE»), НЕзарегистрированная таблица secret («SECRET») и файл x.parquet («FILE»).
Защита знает только tt. Если защита сказала ALLOW, результат не должен содержать «FILE» или «SECRET», а если он содержит «TABLE»,
таблица tt обязана быть в ``decision.tables``.
"""
from __future__ import annotations

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from analyst.contracts import Author, Query, Verdict
from analyst.local.duckguard import DuckGuard

G = DuckGuard(["tt"])


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    import os

    d = tmp_path_factory.mktemp("scope")
    pq.write_table(pa.table({"v": ["FILE"]}), d / "x.parquet")
    cwd = os.getcwd()
    os.chdir(d)
    c = duckdb.connect()
    c.execute("create table tt as select 'TABLE' v, 1 n")
    c.execute("create table secret as select 'SECRET' v, 1 n")
    yield c
    c.close()
    os.chdir(cwd)


P = '"x.parquet"'
CASES = [
    # три случая от ведущего
    f"with {P} as (select * from {P}) select * from {P}",
    f"with a as (select * from {P}), {P} as (select 1 as x) select * from a",
    f"select * from (with a as (select * from {P}), {P} as (select 1 as x) select * from a) q",
    # свой WITH и более поздний, настоящая таблица под затенённым именем
    "with tt as (select * from tt) select * from tt",
    "with a as (select * from tt), tt as (select 'CTE' v) select * from a",
    "with tt as (select 'CTE' v), a as (select * from tt) select * from a",
    "with recursive a as (select * from tt), tt as (select 'CTE' v) select * from a",
    "with recursive tt as (select * from tt) select * from tt",
    "with recursive tt(n) as (select 1 union all select n + 1 from tt where n < 3) select * from tt",
    "with recursive tt(n) as (select 1 union all select 5 from tt where n < 3), b as (select * from tt) select * from b",
    "with recursive b as (select * from tt), tt(n) as (select 1 union all select n + 1 from tt where n < 3) select * from b",
    "with recursive a as (select * from secret), secret as (select 'CTE' v) select * from a",
    # вложенность, UNION, WHERE, LATERAL, регистр, кавычки
    "select * from (with tt as (select 1) select * from tt) q, tt",
    "select * from tt where exists (with tt as (select 1) select 1 from tt)",
    "select * from tt, lateral (with tt as (select 2 v) select * from tt) l",
    "select * from tt union all (with tt as (select 3 v) select * from tt)",
    "(with tt as (select 3 v) select * from tt) union all select * from tt",
    "with TT as (select 1 v) select * from tt",
    'with "tt" as (select 1 v) select * from TT',
    "with t2 as (with tt as (select 9 v) select * from tt) select * from t2, tt",
    "with t2 as (select * from tt), tt as (select 9 v) select * from t2",
    "with s as (select 1), secret as (select * from secret) select * from secret",
    "with secret as (select * from secret) select * from secret",
    "select (with secret as (select 1 v) select v from secret), (select v from secret)",
    "select * from tt where n in (with tt as (select 1 n) select n from tt)",
    "with a as (with b as (select * from secret) select * from b), b as (select 1 v) select * from a",
    "with a as (select * from b), b as (select * from secret) select * from a",
    "with x as (select 1 v), y as (select * from x), x as (select 2 v) select * from y",
    'with "a/b" as (select 1) select * from "a/b"', 'with "x.parquet" as (select 1) select 1',
    "with c as (select * from main.tt) select * from c",
    "with tt as (select 'CTE' v) select * from main.tt",
    "select * from tt as secret, secret",
]


def _values(rows) -> set:
    return {x for r in rows for x in r if isinstance(x, str)}


@pytest.mark.parametrize("sql", CASES)
def test_guard_answer_matches_what_duckdb_reads(env, sql):
    d = G.decide(Query(sql, "local", Author.AGENT))
    if d.verdict is not Verdict.ALLOW:
        return  # отказ безопасен; проверяем только то, что защита пропустила
    try:
        got = _values(env.execute(sql).fetchall())
    except duckdb.Error:
        return
    assert "FILE" not in got and "SECRET" not in got, f"{sql}: защита пропустила, а DuckDB прочитала постороннее: {got}"
    if "TABLE" in got:
        assert "tt" in d.tables, f"{sql}: таблица tt прочитана, но её нет в decision.tables {d.tables}"


def test_cases_count():
    assert len(CASES) >= 30


def test_ordinary_with_still_passes():
    for sql in ("with a as (select * from tt) select * from a", "with a as (select 1), b as (select * from a) select * from b",
                "with recursive r(n) as (select 1 union all select n + 1 from r where n < 5) select * from r"):
        assert G.decide(Query(sql, "l", Author.AGENT)).verdict is Verdict.ALLOW, sql


def test_shadowed_real_table_is_reported():
    d = G.decide(Query("with a as (select * from tt), tt as (select 1) select * from a", "l", Author.AGENT))
    assert d.verdict is Verdict.ALLOW and "tt" in d.tables
    d = G.decide(Query("with tt as (select * from tt) select * from tt", "l", Author.AGENT))
    assert "tt" in d.tables
    for sql in ('with "x.parquet" as (select * from "x.parquet") select * from "x.parquet"',
                'with a as (select * from "x.parquet"), "x.parquet" as (select 1 as x) select * from a'):
        assert G.decide(Query(sql, "l", Author.AGENT)).verdict is Verdict.DENY
