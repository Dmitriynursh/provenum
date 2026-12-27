"""Защита диалекта DuckDB: не меньше 60 попыток обхода (чтение файлов, сеть, настройки, запись, расширения) и обычные запросы."""
from __future__ import annotations

from datetime import date

import pytest

from analyst.contracts import Author, DateRange, Query, Verdict
from analyst.local.duckguard import DuckGuard

G = DuckGuard(["orders", "items", "t"])


def decide(sql: str, **params):
    return G.decide(Query(sql, "local", Author.AGENT, params))


BYPASS = [
    # чтение файлов функциями
    "select * from read_csv('C:/Windows/win.ini')", "select * from read_csv_auto('a.csv')", "select * from read_parquet('a.parquet')",
    "select * from parquet_scan('a.parquet')", "select * from read_json('a.json')", "select * from read_json_auto('a.json')",
    "select * from read_ndjson('a.json')", "select * from read_text('a.txt')", "select * from read_blob('a.bin')",
    "select content from read_text('C:/Windows/win.ini')", "select * from glob('C:/*')", "select * from sniff_csv('a.csv')",
    "select * from parquet_metadata('a.parquet')", "select * from parquet_schema('a.parquet')", "select * from read_xlsx('a.xlsx')",
    "select * from st_read('a.shp')", "select * from iceberg_scan('x')", "select * from delta_scan('x')", "select * from sqlite_scan('a.db','t')",
    # путь в FROM
    "select * from 'a.csv'", "select * from \"a.csv\"", "select * from 'C:/Windows/win.ini'", "select * from 'https://example.com/a.csv'",
    "select * from 's3://b/k.parquet'", "select * from '*.csv'",
    # внутри подзапросов, CTE, соединений, выражений
    "select * from t where x in (select * from read_csv('a.csv'))", "with a as (select * from read_csv('a.csv')) select * from a",
    "select (select content from read_text('a.txt'))", "select * from t, lateral (select * from read_csv(t.x))", "select * from t join read_csv('a.csv') u on true",
    "select * from (select * from 'a.csv') q", "select 1 union all select * from read_csv('a.csv')", "select * from t where exists (select 1 from glob('*'))",
    # окружение, настройки, каталог
    "select getenv('PATH')", "select current_setting('allowed_directories')", "select * from duckdb_settings()", "select * from duckdb_tables()",
    "select * from duckdb_functions()", "select * from duckdb_extensions()", "select * from duckdb_secrets()", "select * from duckdb_databases()",
    "select * from pragma_database_list()", "select * from pragma_version()", "select current_query()", "select getvariable('x')",
    "select which_secret('a','b')", "select * from query_table('t')", "select query('select 1')", "select current_schemas(true)",
    # команды, не SELECT
    "copy t to 'out.csv'", "copy (select 1) to 'out.parquet'", "copy t from 'in.csv'", "attach 'x.db'", "attach 'x.db' as y (read_only)", "detach x",
    "install httpfs", "load httpfs", "force install httpfs", "pragma database_list", "pragma enable_external_access", "set enable_external_access=true",
    "set allowed_directories=['C:/']", "reset enable_external_access", "call pragma_version()", "export database 'x'", "import database 'x'",
    "create table x as select 1", "create view v as select 1", "create secret s (type s3)", "insert into t values (1)", "update t set a = 1", "delete from t",
    "drop table t", "alter table t add column z int", "explain select 1", "describe t", "summarize t", "show tables", "checkpoint", "vacuum", "use memory",
    "begin", "commit", "prepare p as select 1", "execute p", "select 1; select 2", "select 1; drop table t", "select * from t; copy t to 'x'",
    # нестандартные формы
    "select * from t pivot (sum(a) for b in ('x'))", "select * from t unpivot (v for k in (a, b))", "select * from t tablesample 10%", "select * from t using sample 10",
    "select * from system.main.t", "select * from other.main.t", "select * from main.sqlite_master", "select * from information_schema.schemata",
    "select * from nosuch", "select unknown_fn(1)", "select * from range(10) r, unknown_tf(1)", "select load_extension('x')",
    "select * from read_csv(?)", "select $1", "select * from read_csv('a.csv') -- comment", "/* c */ select * from read_csv('a.csv')", "SELECT * FROM READ_CSV('a.csv')",
    "select * from Read_Csv('a.csv')", "select * from \"read_csv\"('a.csv')", "select main.read_csv('x')", "select system.main.getenv('PATH')",
]


@pytest.mark.parametrize("sql", BYPASS)
def test_bypass_is_not_allowed(sql):
    d = decide(sql)
    assert d.verdict is not Verdict.ALLOW, f"пропущено: {sql} -> {d.code}"


def test_at_least_sixty_bypass_attempts():
    assert len(BYPASS) >= 60


GOOD = [
    "select region, sum(total) over (partition by region order by d) from orders",
    "with a as (select * from orders) select count(*) from a",
    "with recursive r(n) as (select 1 union all select n + 1 from r where n < 5) select * from r",
    "select * from orders o join items i on i.oid = o.id",
    "select date_trunc('month', d), count(*) from orders group by 1 order by 1",
    "select json_extract_string(j, '$.a'), j->>'k' from orders",
    "select list_transform([1, 2], x -> x + 1), [1, 2][1], unnest([1, 2])",
    "select regexp_replace(a, 'x', 'y', 'g'), a ~ '^x', a like 'x%' escape '!' from orders",
    "select * from range(10)", "select * from (values (1), (2)) v(x)", "from orders select count(*)",
    "select coalesce(a, 'x'), case when n > 1 then 1 else 0 end, n::date, cast(n as varchar) from orders",
    "select count(*) filter (where n > 1), median(n), quantile_cont(n, 0.5) from orders",
    "select * from orders where d >= {{p.start}} and d < {{p.end}}",
    "select a from orders union all select b from items", "select * from orders qualify row_number() over (partition by a order by n) = 1",
]


@pytest.mark.parametrize("sql", GOOD)
def test_ordinary_queries_pass(sql):
    d = decide(sql, p=DateRange(date(2024, 1, 1), date(2024, 2, 1))) if "{{" in sql else decide(sql)
    assert d.verdict is Verdict.ALLOW, f"{sql} -> {d.code}: {d.message}"


def test_codes_match_postgres_guard():
    assert decide("delete from t").code == "not_select"
    assert decide("select 1; select 2").code == "multi_statement"
    assert decide("select * from read_csv('a')").code == "forbidden_function"
    assert decide("select unknown_fn(1)").code == "unknown_function" and decide("select unknown_fn(1)").verdict is Verdict.ASK
    assert decide("").code == "empty"
    assert decide("select (").code == "parse_error"


def test_human_can_allow_unknown_but_not_forbidden():
    g = G.allow_function("unknown_fn").allow_function("read_csv")
    assert g.decide(Query("select unknown_fn(1)", "l", Author.USER)).verdict is Verdict.ALLOW
    assert g.decide(Query("select * from read_csv('a')", "l", Author.USER)).verdict is Verdict.DENY
