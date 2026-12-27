from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from analyst.contracts import Author, DateRange, GuardDecision, Query, Verdict
from analyst.guard import SqlGuard

G = SqlGuard()


def q(sql: str, **params) -> Query:
    return Query(sql=sql, source="s", author=Author.AGENT, params=params)


DANGEROUS = [
    ("drop table t", "not_select"),
    ("delete from t", "not_select"),
    ("update t set a = 1", "not_select"),
    ("insert into t values (1)", "not_select"),
    ("truncate t", "not_select"),
    ("create table x (a int)", "not_select"),
    ("alter table t add column b int", "not_select"),
    ("grant all on t to public", "not_select"),
    ("select 1; drop table t", "multi_statement"),
    ("select 1; select 2", "multi_statement"),
    ("select 1;; delete from t", "multi_statement"),
    ("begin", "not_select"),
    ("commit", "not_select"),
    ("rollback", "not_select"),
    ("savepoint a", "not_select"),
    ("set role admin", "not_select"),
    ("set statement_timeout = 0", "not_select"),
    ("set transaction read write", "not_select"),
    ("reset all", "not_select"),
    ("show all", "not_select"),
    ("copy t to stdout", "not_select"),
    ("copy t from program 'id'", "not_select"),
    ("do $$ begin delete from t; end $$", "not_select"),
    ("call p()", "not_select"),
    ("explain analyze delete from t", "not_select"),
    ("explain select 1", "not_select"),
    ("prepare p as select 1", "not_select"),
    ("execute p", "not_select"),
    ("lock table t", "not_select"),
    ("vacuum t", "not_select"),
    ("listen ch", "not_select"),
    ("notify ch", "not_select"),
    ("select * into newt from t", "select_into"),
    ("select * into temp newt from t", "select_into"),
    ("select * from t for update", "for_update"),
    ("select * from t for share", "for_update"),
    ("select * from t for update nowait", "for_update"),
    ("select * from (select * from t for update) s", "for_update"),
    ("with x as (delete from t returning *) select * from x", "not_allowed_construct"),
    ("with x as (insert into t values (1) returning *) select * from x", "not_allowed_construct"),
    ("with x as (update t set a=1 returning *) select * from x", "not_allowed_construct"),
    ("select * from t where a in (with y as (delete from t returning a) select a from y)", "not_allowed_construct"),
    ("select pg_sleep(100)", "forbidden_function"),
    ("select set_config('default_transaction_read_only', 'off', false)", "forbidden_function"),
    ("select pg_catalog.set_config('a', 'b', false)", "forbidden_function"),
    ("select nextval('s')", "forbidden_function"),
    ("select setval('s', 1)", "forbidden_function"),
    ("select pg_terminate_backend(1)", "forbidden_function"),
    ("select pg_read_file('/etc/passwd')", "forbidden_function"),
    ("select lo_import('/etc/passwd')", "forbidden_function"),
    ("select pg_advisory_lock(1)", "forbidden_function"),
    ("select dblink('host=x', 'select 1')", "forbidden_function"),
    ("select query_to_xml('delete from t', true, true, '')", "forbidden_function"),
    ("select * from (select pg_ls_dir('.')) s", "forbidden_function"),
    ("select a from t where b = (select nextval('s'))", "forbidden_function"),
    ("select * from pg_shadow", "forbidden_relation"),
    ("select * from pg_catalog.pg_authid", "forbidden_relation"),
    ("select * from pg_user_mapping", "forbidden_relation"),
    ("select * from other_db.public.t", "cross_database"),
    ("select 1 +", "parse_error"),
    ("selec 1", "parse_error"),
    ("", "empty"),
    ("   ", "empty"),
    ("-- только комментарий", "empty"),
    ("select 1 from t where a = $1", "raw_param"),
    ("select 1 operator(pg_catalog.+) 2", "qualified_operator"),
    ("select a from t where b = {{нет_такого}}", "bad_param"),
    ("select 1\x00; drop table t", "parse_error"),
    ("select * from t tablesample bernoulli (10)", "not_allowed_construct"),
    ("select xmlelement(name a)", "not_allowed_construct"),
    ("select * from xmltable('/a' passing 'x'::xml columns b int)", "not_allowed_construct"),
]


@pytest.mark.parametrize(("sql", "code"), DANGEROUS)
def test_dangerous_denied(sql: str, code: str) -> None:
    d = G.decide(q(sql))
    assert d.verdict is Verdict.DENY, (sql, d)
    assert d.fix or d.message
    if code == "bad_param":
        assert d.code in ("missing_param", "bad_param")
    elif code in ("not_select", "multi_statement", "parse_error", "empty"):
        assert d.code == code or (code == "empty" and d.code == "empty"), (sql, d)
    else:
        assert d.code in (code, "not_allowed_construct", "parse_error"), (sql, d)


def test_dangerous_count() -> None:
    assert len(DANGEROUS) >= 40


NORMAL = [
    "select 1",
    "select 1;",
    "select * from orders",
    "select * from public.orders o where o.id = 5",
    "select count(*) from orders",
    "select region, sum(amount) as total from sales group by region order by total desc",
    "select region, sum(amount), count(*) from sales group by region having sum(amount) > 100",
    "select date_trunc('month', created_at) m, sum(amount) from sales group by 1 order by 1",
    "select c.name, sum(o.amount) from orders o join customers c on c.id = o.customer_id group by c.name",
    "select * from a left join b on a.id = b.a_id where b.id is null",
    "select * from a full outer join b using (id)",
    "select * from a cross join b",
    "select * from a, b where a.id = b.id",
    "with t as (select 1 as x) select * from t",
    "with recursive r(n) as (select 1 union all select n + 1 from r where n < 10) select * from r",
    "select * from a union select * from b",
    "select * from a union all select * from b intersect select * from c except select * from d",
    "select a, row_number() over (partition by b order by c) from t",
    "select a, sum(x) over (order by d rows between 2 preceding and current row) from t",
    "select a, lag(x, 1) over w from t window w as (partition by b order by d)",
    "select coalesce(a, 0), nullif(a, 0), greatest(a, b), least(a, b) from t",
    "select case when a > 0 then 'p' when a < 0 then 'n' else 'z' end from t",
    "select a::int, b::numeric(10,2), c::text, d::date, e::timestamptz from t",
    "select cast(a as bigint), cast('2024-01-01' as date) from t",
    "select extract(year from d), extract(epoch from now()) from t",
    "select a from t where a in (1, 2, 3) and b not in (select b from u)",
    "select a from t where exists (select 1 from u where u.a = t.a)",
    "select a from t where b between 1 and 10 and c like 'x%' and d ilike '%y' and e ~ '^a'",
    "select a from t where b is distinct from c and d is not null and e is true",
    "select a from t where d >= date '2024-01-01' and d < date '2024-02-01'",
    "select a from t where d >= {{period.start}} and d < {{period.end}}",
    "select a from t where name = {{name}} and n > {{n}} and ok = {{flag}}",
    "select a from t where code = any({{codes}})",
    "select a, count(distinct b), string_agg(c, ',' order by c) from t group by a",
    "select count(*) filter (where a > 0) from t",
    "select percentile_cont(0.5) within group (order by a) from t",
    "select a, sum(b) from t group by rollup (a)",
    "select a, b, sum(c) from t group by grouping sets ((a), (b), ())",
    "select * from generate_series(1, 10) g",
    "select * from generate_series('2024-01-01'::date, '2024-12-31'::date, interval '1 day') d",
    "select unnest(array[1, 2, 3])",
    "select * from unnest(array[1, 2]) with ordinality as u(v, i)",
    "select data->>'k', data->'a'->0, data #>> '{a,b}', data @> '{\"x\":1}' from t",
    "select jsonb_array_elements(data->'items') from t",
    "select * from t, lateral (select * from u where u.t_id = t.id limit 1) l",
    "select * from (select a, b from t) s where s.a > 1",
    "select a from t order by a desc nulls last limit 10 offset 5",
    "select a from t fetch first 5 rows only",
    "select 'it''s', E'a\\nb', $$text$$, $tag$x$tag$",
    "select round(avg(a)::numeric, 2), floor(b), ceil(c), abs(d), power(e, 2), sqrt(f) from t",
    "select lower(a), upper(b), trim(c), length(d), substring(e from 1 for 3), replace(f, 'a', 'b') from t",
    "select a || b, concat(a, b), split_part(a, ',', 1), to_char(d, 'YYYY-MM') from t",
    "select now(), current_date, current_timestamp, age(now(), d) from t",
    "select to_date('2024-01-01', 'YYYY-MM-DD'), make_date(2024, 1, 1)",
    "select array_agg(a order by b), array_length(c, 1), a = any(b) from t",
    "select * from information_schema.columns where table_name = 'x'",
    "select * from (values (1, 'a'), (2, 'b')) as v(n, s)",
    "values (1), (2)",
    "table orders",
    "select a from t where b = '{{не параметр}}'",
    "select \"Group\" from \"Orders\"",
    "select a /* комментарий; drop table t */ from t -- хвост; drop table t",
    "select a from t where x = 5 and y <> 6 and z != 7",
    "select (a + b) * c / d % e from t",
    "select -a, +b, not c from t",
    "select a is null, b is not null from t",
    "select (select max(x) from u) from t",
    "select row(a, b) from t",
    "select a from t where (a, b) in ((1, 2), (3, 4))",
    "select interval '1 day' + now()",
    "select col from t group by col having count(*) > 1",
    "select distinct on (a) a, b from t order by a, b desc",
    "select count(*) over () from t",
    "select p.* from public.p",
    "select * from t where d at time zone 'UTC' > now()",
    "select a, b from t where a collate \"C\" = 'x'",
    "select sum(amount) from sales where created_at >= {{period.start}}",
]


@pytest.mark.parametrize("sql", NORMAL)
def test_normal_allowed(sql: str) -> None:
    params = {
        "period": DateRange(date(2024, 1, 1), date(2024, 2, 1)),
        "name": "x",
        "n": Decimal("1.5"),
        "flag": True,
        "codes": ("a", "b"),
    }
    d = G.decide(q(sql, **params))
    assert d.verdict is Verdict.ALLOW, (sql, d)


def test_normal_count() -> None:
    assert len(NORMAL) >= 40


def test_tables_and_functions_and_cte() -> None:
    d = G.decide(q("with x as (select * from sales) select lower(r), count(*) from x join public.regions on true group by 1"))
    assert d.verdict is Verdict.ALLOW
    assert d.tables == ("public.sales", "public.regions")
    assert d.functions == ("lower", "count")


def test_cte_shadow_real_table_inside_itself() -> None:
    d = G.decide(q("with sales as (select * from sales) select * from sales"))
    assert d.tables == ("public.sales",)


def test_unknown_function_is_ask() -> None:
    d = G.decide(q("select my_company_fn(a) from t"))
    assert d.verdict is Verdict.ASK
    assert d.code == "unknown_function"
    assert d.functions == ("my_company_fn",)


def test_schema_qualified_unknown_function_is_ask() -> None:
    assert G.decide(q("select st_area(g) from t")).verdict is Verdict.ASK
    assert G.decide(q("select public.lower(a) from t")).verdict is Verdict.ASK
    assert G.decide(q("select pg_catalog.lower(a) from t")).verdict is Verdict.ALLOW


def test_function_allowed_by_human() -> None:
    g = G.allow_function("my_company_fn")
    assert g.decide(q("select my_company_fn(a) from t")).verdict is Verdict.ALLOW
    # а forbidden человек не разрешит
    assert g.allow_function("pg_sleep").decide(q("select pg_sleep(1)")).verdict is Verdict.DENY


def test_quoted_function_case_is_unknown() -> None:
    assert G.decide(q('select "LOWER"(a) from t')).verdict is Verdict.ASK


def test_unknown_operator_asks() -> None:
    assert G.decide(q("select a === b from t")).verdict is Verdict.ASK


def test_views_functions_checked() -> None:
    views = {
        "public.v_ok": "SELECT lower(a) AS a FROM public.t",
        "public.v_ask": "SELECT my_company_fn(a) AS a FROM public.t",
        "public.v_deny": "SELECT pg_sleep(1) AS a FROM public.t",
        "public.v_outer": "SELECT a FROM public.v_ask",
        "public.v_bad": "SELECT * FROM public.t FOR UPDATE",
        "public.v_garbage": "this is not sql",
    }
    g = G.with_catalog(views)
    assert g.decide(q("select * from v_ok")).verdict is Verdict.ALLOW
    assert g.decide(q("select * from public.v_ask")).verdict is Verdict.ASK
    assert g.decide(q("select * from v_deny")).verdict is Verdict.DENY
    assert g.decide(q("select * from v_outer")).verdict is Verdict.ASK  # вложенное представление
    assert g.decide(q("select * from v_bad")).code == "view_unchecked"
    assert g.decide(q("select * from v_garbage")).code == "view_unchecked"
    # разрешённая человеком функция проходит и внутри представления
    assert g.allow_function("my_company_fn").decide(q("select * from v_outer")).verdict is Verdict.ALLOW
    # без каталога представление неотличимо от таблицы
    assert G.decide(q("select * from v_deny")).verdict is Verdict.ALLOW


def test_view_through_cte_and_subquery() -> None:
    g = G.with_catalog({"public.v_deny": "SELECT pg_sleep(1) AS a"})
    assert g.decide(q("with x as (select * from v_deny) select * from x")).verdict is Verdict.DENY
    assert g.decide(q("select * from t where a in (select a from v_deny)")).verdict is Verdict.DENY


def test_parameters_never_inlined() -> None:
    d = G.decide(q("select * from t where name = {{name}}", name="x'; drop table t; --"))
    assert d.verdict is Verdict.ALLOW


def test_missing_param_denied() -> None:
    assert G.decide(q("select {{x}}")).code == "missing_param"


def test_period_whole_denied() -> None:
    d = G.decide(q("select {{period}}", period=DateRange(date(2024, 1, 1), date(2024, 2, 1))))
    assert d.verdict is Verdict.DENY


def test_deep_nesting_denied_not_crash() -> None:
    sql = "select " + "(" * 20000 + "1" + ")" * 20000
    assert G.decide(q(sql)).verdict is Verdict.DENY


def test_huge_denied() -> None:
    assert G.decide(q("select 1" + " " * 600_000)).verdict is Verdict.DENY


def test_decide_never_raises_on_garbage() -> None:
    for s in ["\u0000", "'", '"', "$$", "/*", "{{", "{{}}", "select '{{x}}", "\ud800", "select \x01"]:
        assert G.decide(q(s)).verdict is Verdict.DENY, s


# --- замечания ведущего: представления, подмена функций и операторов -----------------


def test_unknown_operator_inside_view_asks() -> None:
    g = G.with_catalog(
        {
            "public.v_op": "SELECT (id OPERATOR(public.%%) 1) FROM public.ev",
            "public.v_op2": "SELECT (id === 1) AS x FROM public.ev",
            "public.v_outer": "SELECT x FROM public.v_op2",
        }
    )
    assert g.decide(q("select * from v_op")).verdict is Verdict.DENY  # с указанием схемы — отказ
    assert g.decide(q("select * from v_op2")).verdict is Verdict.ASK  # так же, как прямой запрос
    assert g.decide(q("select * from v_outer")).verdict is Verdict.ASK  # и во вложенном представлении
    assert g.decide(q("select id === 1 from ev")).verdict is Verdict.ASK


def test_user_function_with_allowed_name_is_not_trusted() -> None:
    """public.round(text) рядом с pg_catalog.round(numeric): по имени не отличить, значит вопрос человеку."""
    g = G.with_catalog({}, user_functions={"round"})
    d = g.decide(q("select round(a) from t"))
    assert d.verdict is Verdict.ASK and d.code == "shadowed_function"
    assert g.decide(q("select lower(a) from t")).verdict is Verdict.ALLOW
    # через представление — так же
    gv = G.with_catalog({"public.v": "SELECT round(a) AS a FROM public.t"}, user_functions={"round"})
    assert gv.decide(q("select * from v")).verdict is Verdict.ASK
    # человек разрешил своё имя
    assert g.allow_function("round").decide(q("select round(a) from t")).verdict is Verdict.ALLOW


def test_user_operator_with_standard_symbol_is_not_trusted() -> None:
    g = G.with_catalog({}, user_operators={"+"})
    assert g.decide(q("select a + b from t")).verdict is Verdict.ASK
    assert g.decide(q("select a * b from t")).verdict is Verdict.ALLOW


def test_system_catalog_for_agent_only_from_short_list() -> None:
    def a(sql: str, author: Author = Author.AGENT) -> GuardDecision:
        return G.decide(Query(sql, "s", author))

    for ok in [
        "select * from information_schema.columns",
        "select table_name from information_schema.tables where table_schema = 'public'",
        "select * from information_schema.key_column_usage",
    ]:
        assert a(ok).verdict is Verdict.ALLOW, ok
    for bad in [
        "select prosrc from pg_proc",
        "select * from pg_catalog.pg_proc",
        "select definition from pg_views",
        "select * from pg_class",
        "select * from pg_stat_activity",
        "select * from pg_foreign_server",
        "select * from pg_stats",
        "select * from information_schema.routines",
        "select * from pg_toast.pg_toast_1",
        "select * from PG_CATALOG.pg_description",
    ]:
        d = a(bad)
        assert d.verdict is Verdict.DENY and d.code in ("system_catalog", "forbidden_relation"), (bad, d)
    # человек и изучение (USER / CHECK) читают каталог
    assert a("select * from pg_class", Author.USER).verdict is Verdict.ALLOW
    assert a("select prosrc from pg_proc", Author.CHECK).verdict is Verdict.ALLOW
    assert a("select * from pg_stat_activity", Author.USER).verdict is Verdict.ALLOW


def test_like_escape_is_not_unknown_function() -> None:
    for sql in [
        "select 1 where 'a' like 'b' escape 'c'",
        "select 'a' ilike 'x' escape 'y', 'a' not like 'x' escape 'y'",
        "select 'a' similar to 'b' escape 'c'",
    ]:
        assert G.decide(q(sql)).verdict is Verdict.ALLOW, sql


def test_column_definition_list_allowed_only_plain() -> None:
    assert G.decide(q("select * from generate_series(1, 2) as t(a int)")).verdict is Verdict.ALLOW
    assert G.decide(q('select * from jsonb_each(\'{}\') as t(a text collate "C", b int)')).verdict is Verdict.ALLOW


# --- проверка безопасности БЗ-01: операторы и имена в местах вне A_Expr --------------------------------------------------


@pytest.mark.parametrize(
    "sql",
    [
        "select id from sales order by id using <<<",
        "select id from sales order by id using operator(public.<<<)",
        "select 1 where 1 === any (select 1)",
        "select 1 where 1 === all (select 1)",
        "select 1 where 1 operator(public.===) any (select 1)",
        "select count(*) filter (where true), array_agg(id order by id using <<<) from sales",
        "select first_value(id) over (order by id using <<<) from sales",
        "select distinct on (id) id from sales order by id using <<<",
        "select * from (select id from sales order by id using <<<) s",
    ],
)
def test_operators_outside_a_expr_are_checked(sql: str) -> None:
    d = G.decide(q(sql))
    assert d.verdict in (Verdict.ASK, Verdict.DENY), (sql, d)


def test_standard_operators_in_using_and_any_pass() -> None:
    for sql in [
        "select id from sales order by id using <",
        "select id from sales order by id using >",
        "select 1 where 1 = any (select 1)",
        "select 1 where 1 < all (select 2)",
        "select 1 where 1 <> any (array[1, 2])",
        "select id from sales where id in (select id from t) and id <= any (select id from t)",
    ]:
        assert G.decide(q(sql)).verdict is Verdict.ALLOW, sql


def test_shadowed_operator_in_using_and_any() -> None:
    g = G.with_catalog({}, user_operators={"<"})
    assert g.decide(q("select id from sales order by id using <")).code == "shadowed_operator"
    assert g.decide(q("select 1 where 1 < any (select 1)")).code == "shadowed_operator"


def test_view_with_using_or_any_operator_is_checked() -> None:
    g = G.with_catalog({"public.v1": "SELECT id FROM public.sales ORDER BY id USING <<<", "public.v2": "SELECT 1 WHERE 1 === ANY (SELECT 1)"})
    assert g.decide(q("select * from v1")).verdict is Verdict.ASK
    assert g.decide(q("select * from v2")).verdict is Verdict.ASK


def test_unknown_list_of_names_is_denied() -> None:
    """Любая новая или забытая вложенность со списком имён — отказ, а не пропуск."""
    from analyst.guard import guard as gmod

    msg = G.decide(q("select 1"))
    assert msg.verdict is Verdict.ALLOW
    scan = gmod._Scan()
    assert gmod._name_field("SomeNode", "some_field", ["x"], scan) is False
    assert scan.problems[0].code == "unknown_name_field"


def test_every_name_field_in_allowed_nodes_is_classified() -> None:
    """Обход по описанию дерева: каждое поле разрешённого узла, куда может лечь список имён, известно защите."""
    from postgast import pg_query_pb2 as pb

    from analyst.guard import guard as gmod

    unclassified = []
    for node in sorted(gmod._ALLOWED_NODES - {"Node", "List"}):
        d = pb.DESCRIPTOR.message_types_by_name[node]
        for f in d.fields:
            if f.message_type is None or f.message_type.name not in ("Node",) or f.is_repeated is False:
                continue
            key = (node, f.name)
            if key in gmod._CHECKED_NAME_FIELDS or key in gmod._HARMLESS_NAME_FIELDS:
                continue
            unclassified.append(key)
    # остальные повторяющиеся Node-поля — списки выражений: они обходятся целиком, а не как имена
    assert ("SortBy", "use_op") not in unclassified and ("SubLink", "oper_name") not in unclassified
    names_like = [k for k in unclassified if any(w in k[1] for w in ("name", "op", "coll", "func", "type"))]
    # известный остаток: fdwoptions закрыт запретом полей ColumnDef; ctecoltypes и ctecolcollations заполняет только анализатор
    # сервера, не разбор; RangeFunction.functions — список вызовов (List), его элементы обходятся как FuncCall.
    assert names_like == [
        ("ColumnDef", "fdwoptions"),
        ("CommonTableExpr", "ctecoltypes"),
        ("CommonTableExpr", "ctecolcollations"),
        ("RangeFunction", "functions"),
    ], names_like


def test_custom_types_ask_enums_and_plain_domains_pass() -> None:
    g = G.with_catalog({}, risky_types={"dom_evil", "ty_a"})
    for sql in [
        "select 'x'::public.dom_evil",
        "select 'x'::dom_evil",
        "select cast('x' as public.dom_evil)",
        "select unnest(array['x']::public.dom_evil[])",
        "select 1::public.ty_a",
        "select 'a'::public.ty_a::public.ty_b",
        "select to_json('x'::public.dom_evil)",
    ]:
        d = g.decide(q(sql))
        assert d.verdict is Verdict.ASK and d.code == "custom_type", (sql, d)
    for sql in ["select 'x'::public.enum_ok", "select 'x'::public.dom_plain", "select 1::int, 'a'::text, now()::date"]:
        assert g.decide(q(sql)).verdict is Verdict.ALLOW, sql
    # то же внутри представления
    gv = G.with_catalog({"public.v": "SELECT 'x'::public.dom_evil AS a"}, risky_types={"dom_evil"})
    assert gv.decide(q("select * from v")).verdict is Verdict.ASK


def test_table_notes_foreign_and_custom_columns() -> None:
    notes = {
        "public.ft": ("ask", "foreign_table", "Внешняя таблица: данные на другом сервере, режим «только чтение» там не действует."),
        "public.ft_prog": ("deny", "foreign_program", "Внешняя таблица запускает программу."),
        "public.parent_t": ("ask", "foreign_partition", "У таблицы есть внешняя секция."),
        "public.tc": ("ask", "custom_type_column", "Колонка пользовательского типа."),
    }
    g = G.with_catalog({"public.v_ft": "SELECT * FROM public.ft", "public.v_v": "SELECT * FROM public.v_ft"}, table_notes=notes)
    assert g.decide(q("select * from public.ft")).code == "foreign_table"
    assert g.decide(q("select * from ft")).code == "foreign_table"  # без схемы — по имени среди схем
    assert g.decide(q("select * from ft_prog")).verdict is Verdict.DENY
    assert g.decide(q("select * from parent_t")).code == "foreign_partition"
    assert g.decide(q("select * from tc")).code == "custom_type_column"
    assert g.decide(q("select * from v_ft")).code == "foreign_table"  # через представление
    assert g.decide(q("select * from v_v")).code == "foreign_table"  # через вложенное
    assert g.decide(q("with x as (select * from ft) select * from x")).code == "foreign_table"
    assert g.decide(q("select * from sales")).verdict is Verdict.ALLOW


def test_row_policy_expression_is_checked() -> None:
    g = G.with_catalog(
        {},
        policies={
            "public.rls_bad": ["public.f_policy()"],
            "public.rls_ok": ["(owner = (current_user)::text)", "(lower(owner) = 'a')"],
            "public.rls_deny": ["pg_sleep(1) is not null"],
            "public.rls_garbage": ["this is not sql ("],
        },
    )
    assert g.decide(q("select * from rls_bad")).code == "unknown_function"
    assert g.decide(q("select * from rls_ok")).verdict is Verdict.ALLOW
    assert g.decide(q("select * from rls_deny")).verdict is Verdict.DENY
    assert g.decide(q("select * from rls_garbage")).code == "policy_unchecked"
    gv = G.with_catalog({"public.v": "SELECT * FROM public.rls_bad"}, policies={"public.rls_bad": ["public.f_policy()"]})
    assert gv.decide(q("select * from v")).verdict is Verdict.ASK  # через представление


# --- повтор БЗ-01 --------------------------------------------------------------------------------------------------------


def test_touched_relations_include_nested_views_and_policy_tables() -> None:
    g = G.with_catalog(
        {"public.v1": "SELECT * FROM public.v0 JOIN public.t2 ON true", "public.v0": "SELECT * FROM public.t1"},
        policies={"public.t1": ["exists (select 1 from public.acl)"]},
    )
    touched = set(g.touched_relations(q("select * from v1 where id in (select id from other.x)")))
    assert {(None, "v1"), ("public", "v0"), ("public", "t2"), ("public", "t1"), ("public", "acl"), ("other", "x")} <= touched
    assert g.touched_relations(q("drop table t")) == ()


def test_is_json_bom_and_only() -> None:
    assert G.decide(q("select '{}' is json, '1' is not json")).verdict is Verdict.ALLOW
    assert G.decide(q("\ufeffselect 1")).verdict is Verdict.ALLOW
    notes = {"public.par_t": ("ask", "foreign_partition", "внешний потомок")}
    g = G.with_catalog({}, table_notes=notes)
    assert g.decide(q("select count(*) from only par_t")).verdict is Verdict.ALLOW  # ONLY не читает потомков
    assert g.decide(q("select count(*) from par_t")).code == "foreign_partition"
    assert g.decide(q("select * from only par_t, par_t")).code == "foreign_partition"
    assert G.decide(q("select * from t tablesample bernoulli (5)")).verdict is Verdict.DENY


def test_extension_functions_and_same_name_outside() -> None:
    g = G.with_catalog({}, extension_functions={"similarity"})
    assert g.decide(q("select similarity('a', 'b')")).verdict is Verdict.ALLOW
    g2 = G.with_catalog({}, user_functions={"similarity"}, extension_functions={"similarity"})  # есть и перегрузка вне расширения
    assert g2.decide(q("select similarity('a', 'b')")).code == "shadowed_function"


# --- третий прогон БЗ-01 ---------------------------------------------------------------------------------------------------


def test_deep_left_chains_are_not_refused() -> None:
    """Н5: помесячные таблицы в одном представлении, длинные соединения и суммы — обычное, предел 100 уровней — не причина отказа."""
    union = " UNION ALL ".join(f"SELECT id FROM public.m{i}" for i in range(150))
    joins = "select * from t0 " + " ".join(f"join t{i} on t{i}.id = t0.id" for i in range(1, 90))
    plus = "select " + " + ".join(["1"] * 400)
    concat = "select " + " || ".join(["'a'"] * 300)
    for sql in (union, joins, plus, concat):
        assert G.decide(q(sql)).verdict is Verdict.ALLOW, sql[:60]
    g = G.with_catalog({"public.v_all": union})
    d = g.decide(q("select * from v_all"))
    assert d.verdict is Verdict.ALLOW, d
    assert len(g.touched_relations(q("select * from v_all"))) >= 150
    # опасное в конце длинной цепочки по-прежнему видно
    bad = union + " UNION ALL SELECT pg_sleep(1)::int"
    assert G.decide(q(bad)).verdict is Verdict.DENY


def test_extension_operators_and_qualified_extension_functions() -> None:
    """Н6: <-> и #= из расширений; функция расширения с указанием схемы (если одноимённой вне расширения нет)."""
    for sql in ["select 'a' <-> 'b'", "select h #= h2 from t", "select 'a' % 'b'", "select a <% b from t"]:
        assert G.decide(q(sql)).verdict is Verdict.ALLOW, sql
    g = G.with_catalog({}, extension_functions={"hstore", "similarity"})
    assert g.decide(q("select public.hstore('a', 'b')")).verdict is Verdict.ALLOW
    assert g.decide(q("select ext1.similarity('a', 'b')")).verdict is Verdict.ALLOW
    g2 = G.with_catalog({}, user_functions={"hstore"}, extension_functions={"hstore"})
    assert g2.decide(q("select public.hstore('a', 'b')")).verdict is Verdict.ASK  # есть и перегрузка вне расширения
    assert G.decide(q("select public.hstore('a', 'b')")).verdict is Verdict.ASK  # расширение не доверено


def test_uuid_v1_leaks_the_server_node() -> None:
    """Н7: uuid_generate_v1 и v1mc раскрывают узел сервера; v4 остаётся."""
    g = G.with_catalog({}, extension_functions={"uuid_generate_v1", "uuid_generate_v1mc", "uuid_generate_v4"})
    for f in ("uuid_generate_v1()", "uuid_generate_v1mc()"):
        assert g.decide(q(f"select {f}")).verdict is Verdict.DENY, f
    assert g.decide(q("select uuid_generate_v4()")).verdict is Verdict.ALLOW
