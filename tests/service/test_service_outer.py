"""Фильтр и внешнее соединение: пять правил. Эталон — вручную написанный запрос, не то же переписывание. DuckDB и PostgreSQL."""

from __future__ import annotations

import asyncio
import re
from decimal import Decimal

import pytest
from pg_support import direct_rows, pg_info

from analyst.service.dfilter import Cond, rewrite

# имена в шаблонах: O — заказы, C — клиенты, fk — ключ клиента в заказах, ck — ключ в клиентах, id, amt, f — колонка фильтра, cn — подпись клиента
DUCK = dict(O="orders", C="cust", fk="cust", ck="cid", id="id", amt="amount", f="region", cn="name", otab="orders", ctab="cust", dialect="duckdb", src="local")
PG = dict(O="public.orders", C="public.customers", fk="customer_id", ck="customer_id", id="order_id", amt="total_amount", f="status", cn="city",
          otab="public.orders", ctab="public.customers", dialect="postgres", src="база")


@pytest.fixture(scope="module")
def duck():
    import duckdb

    con = duckdb.connect()
    con.execute("create table orders(id int, cust int, region text, amount decimal(10,2))")
    con.execute("insert into orders values (1,1,'n',10),(2,2,'s',20),(3,3,null,30),(4,1,'n',5),(5,9,'e',7),(6,2,null,3),(7,2,'n',1)")
    con.execute("create table cust(cid int, name text)")
    con.execute("insert into cust values (1,'a'),(2,'b'),(3,'c'),(4,'z')")
    yield con
    con.close()


def run_duck(con, sql, params):
    args = [params[n] for n in re.findall(r"\{\{(__flt\d+)\}\}", sql)]
    return con.execute(re.sub(r"\{\{__flt\d+\}\}", "?", sql), args).fetchall()


def run_pg(sql, params):
    import asyncpg

    from analyst.guard.params import bind

    info = pg_info()
    bound = bind(sql, params)

    async def go():
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), database="bench_clear", user=info["reader"]["user"], password=info["reader"]["password"], timeout=10)
        try:
            return [tuple(r.values()) for r in await c.fetch(bound.text, *bound.args)]
        finally:
            await c.close()

    return asyncio.run(go())


def values_of(eng, which):
    if eng is DUCK:
        return {"O": ("n",), "C": ("a", "b"), "ONULL": ("n", None)}[which]
    if which == "C":
        return tuple(r[0] for r in direct_rows("select city from public.customers group by 1 order by count(*) desc, 1 limit 2"))
    return {"O": ("new",), "ONULL": ("new", None)}[which]


def lit(vals):
    return ", ".join("'" + str(v).replace("'", "''") + "'" for v in vals if v is not None)


def norm(rows):
    return sorted(([str(x) if isinstance(x, Decimal) else x for x in r] for r in rows), key=lambda r: [("" if x is None else str(x)) for x in r])


def engines():
    return [pytest.param(DUCK, id="duckdb"), pytest.param(PG, id="postgres")]


def execute(eng, duck, sql, params):
    return run_duck(duck, sql, params) if eng is DUCK else run_pg(sql, params)


def plain(eng, duck, sql):
    return duck.execute(sql).fetchall() if eng is DUCK else direct_rows(sql)


def cond(eng, which, vals):
    if which == "C":
        return Cond("f1", eng["src"], eng["ctab"], eng["cn"], vals)
    return Cond("f1", eng["src"], eng["otab"], eng["f"], vals)


# --- правила 1 и «условие до группировки»: фильтр применён, число верно ------------------------------------------------------------

APPLIED = {
    # (запрос, фильтруемая таблица, эталон — написан вручную)
    "left_nullable": ("select {cn}, count(o.{id}) n, sum(o.{amt}) s from {C} c left join {O} o on c.{ck}=o.{fk} group by 1 order by 1", "O",
                      "select {cn}, count(o.{id}) n, sum(o.{amt}) s from {C} c join {O} o on c.{ck}=o.{fk} where o.{f} in ({V}) group by 1 order by 1"),
    "right_nullable": ("select {cn}, count(o.{id}) n, sum(o.{amt}) s from {O} o right join {C} c on c.{ck}=o.{fk} group by 1 order by 1", "O",
                       "select {cn}, count(o.{id}) n, sum(o.{amt}) s from {C} c join {O} o on c.{ck}=o.{fk} where o.{f} in ({V}) group by 1 order by 1"),
    "full_both_sides": ("select c.{cn}, o.{id} from {O} o full join {C} c on c.{ck}=o.{fk} order by 1,2", "O",
                        "select c.{cn}, o.{id} from {O} o left join {C} c on c.{ck}=o.{fk} where o.{f} in ({V}) order by 1,2"),
    "left_preserved_side": ("select {cn}, count(o.{id}) n from {C} c left join {O} o on c.{ck}=o.{fk} group by 1 order by 1", "C",
                            "select {cn}, count(o.{id}) n from {C} c left join {O} o on c.{ck}=o.{fk} where c.{cn} in ({V}) group by 1 order by 1"),
    "chain": ("select count(*) n from {O} o join {C} c on c.{ck}=o.{fk} left join {O} o2 on o2.{fk}=o.{fk} and o2.{id}<>o.{id}", "O",
              "select count(*) n from {O} o join {C} c on c.{ck}=o.{fk} join {O} o2 on o2.{fk}=o.{fk} and o2.{id}<>o.{id} where o.{f} in ({V}) and o2.{f} in ({V})"),
    "inside_grouping_derived": ("select {cn}, sum(x.s) s from {C} c left join (select {fk}, sum({amt}) s from {O} group by {fk}) x on c.{ck}=x.{fk} group by 1 order by 1", "O",
                                "select {cn}, sum(x.s) s from {C} c left join (select {fk}, sum({amt}) s from {O} where {f} in ({V}) group by {fk}) x on c.{ck}=x.{fk} group by 1 order by 1"),
    "inner_derived": ("select count(*) n from (select * from {O}) x join {C} c on c.{ck}=x.{fk}", "O",
                      "select count(*) n from {O} x join {C} c on c.{ck}=x.{fk} where x.{f} in ({V})"),
    "in_subquery_under_left": ("select {cn}, count(o.{id}) n from {C} c left join {O} o on c.{ck}=o.{fk} where c.{ck} in (select {fk} from {O}) group by 1 order by 1", "O",
                               "select {cn}, count(o.{id}) n from {C} c join {O} o on c.{ck}=o.{fk} where c.{ck} in (select {fk} from {O} where {f} in ({V})) and o.{f} in ({V}) group by 1 order by 1"),
}


@pytest.mark.parametrize("eng", engines())
@pytest.mark.parametrize("name", list(APPLIED))
def test_filter_on_outer_join_sides_gives_the_hand_written_answer(duck, eng, name):
    sql, which, oracle = APPLIED[name]
    vals = values_of(eng, which)
    rw = rewrite(sql.format(**eng), eng["dialect"], [cond(eng, which, vals)], set())
    assert not rw.problems and rw.hits["f1"] >= 1, (name, rw.problems)
    got = execute(eng, duck, rw.sql, rw.params)
    exp = plain(eng, duck, oracle.format(V=lit(vals), **eng))
    assert norm(got) == norm(exp) and exp, (name, got, exp)  # эталон не пуст: иначе проверка ничего не доказывает


@pytest.mark.parametrize("eng", engines())
def test_nullable_side_gets_the_condition_in_where_too(eng):
    sql, which, _ = APPLIED["left_nullable"]
    rw = rewrite(sql.format(**eng), eng["dialect"], [cond(eng, which, values_of(eng, which))], set())
    assert rw.sql.upper().count(" WHERE ") == 2  # подзапрос с условием и where того же select (правило 1)
    sql, which, _ = APPLIED["left_preserved_side"]
    rw = rewrite(sql.format(**eng), eng["dialect"], [cond(eng, which, values_of(eng, which))], set())
    assert rw.sql.upper().count(" WHERE ") == 1  # сторона, которую соединение не пополняет, — только подзапрос


# --- отказы: правила 2–5 ------------------------------------------------------------------------------------------------------------------

REFUSED = {
    "rule3_where_is_null": "select {cn} from {C} c left join {O} o on c.{ck}=o.{fk} where o.{id} is null order by 1",
    "rule3_on_is_null": "select {cn}, count(*) from {C} c left join {O} o on c.{ck}=o.{fk} and o.{amt} is null group by 1",
    "rule3_unqualified": "select {cn} from {C} c left join {O} o on c.{ck}=o.{fk} where {id} is null",
    "rule4_not_exists": "select count(*) from {C} c where not exists (select 1 from {O} o where o.{fk}=c.{ck})",
    "rule4_not_in": "select count(*) from {C} c where c.{ck} not in (select {fk} from {O} where {fk} is not null)",
    "rule4_all": "select count(*) from {C} c where c.{ck} <> all (select {fk} from {O})",
    "rule4_except": "select {ck} from {C} except select {fk} from {O}",
    "rule5_derived_rows": "select {cn}, count(x.{id}) n from {C} c left join (select * from {O}) x on c.{ck}=x.{fk} group by 1",
    "rule5_cte_rows": "with x as (select * from {O}) select {cn}, count(x.{id}) n from {C} c left join x on c.{ck}=x.{fk} group by 1",
    "rule5_two_levels": "select {cn}, count(y.{id}) n from {C} c left join (select * from (select * from {O}) x) y on c.{ck}=y.{fk} group by 1",
    "rule5_union_branch": "select {cn}, count(y.{id}) n from {C} c left join (select {id}, {fk} from {O} union all select {id}, {fk} from {O}) y on c.{ck}=y.{fk} group by 1",
}


@pytest.mark.parametrize("eng", engines())
@pytest.mark.parametrize("name", list(REFUSED))
def test_filter_is_refused_whole_with_a_reason(eng, name):
    rw = rewrite(REFUSED[name].format(**eng), eng["dialect"], [cond(eng, "O", values_of(eng, "O"))], set())
    assert rw.problems == {"f1": "s_flt_why_unsure"}, name
    assert not rw.hits and rw.sql == REFUSED[name].format(**eng) and not rw.params  # ни одного чтения не тронуто: смеси нет


@pytest.mark.parametrize("eng", engines())
def test_rule2_null_value_on_a_nullable_side_is_refused_but_fine_on_a_preserved_one(duck, eng):
    sql, _, _ = APPLIED["left_nullable"]
    rw = rewrite(sql.format(**eng), eng["dialect"], [cond(eng, "O", values_of(eng, "ONULL"))], set())
    assert rw.problems == {"f1": "s_flt_why_unsure"} and not rw.hits
    sql, _, _ = APPLIED["inner_derived"]  # не на «пустой» стороне пустое значение разрешено
    rw = rewrite(sql.format(**eng), eng["dialect"], [cond(eng, "O", values_of(eng, "ONULL"))], set())
    assert not rw.problems and rw.hits == {"f1": 1}


@pytest.mark.parametrize("eng", engines())
def test_one_refused_read_cancels_the_filter_for_every_read(eng):
    sql = "select count(*) from {O} o join {C} c on c.{ck}=o.{fk} where exists (select 1 from {O} o2 where o2.{fk}=c.{ck}) and not exists (select 1 from {O} o3 where o3.{id}=o.{id}+1000000)"
    rw = rewrite(sql.format(**eng), eng["dialect"], [cond(eng, "O", values_of(eng, "O"))], set())
    assert rw.problems == {"f1": "s_flt_why_unsure"} and rw.sql == sql.format(**eng)


# --- через службу: граница шага и «Показать строки» --------------------------------------------------------------------------------------

import os  # noqa: E402

from dash_support import add_steps, csv_project, pg_project, refresh, tile  # noqa: E402
from svc_client import Service  # noqa: E402

ROWS = ["1;north;10;100;2025-01-05", "2;north;11;50;2025-01-20", "3;south;10;70;2025-02-02", "4;east;12;30;2025-02-03", "5;south;13;20;2025-03-09"]
REGIONS = "(SELECT 'north' AS region UNION ALL SELECT 'south' UNION ALL SELECT 'east' UNION ALL SELECT 'west')"


@pytest.mark.skipif(os.name != "nt", reason="чтение файлов: Windows")
def test_step_boundary_rows_step_under_a_left_join_refuses_and_grouping_step_does_not(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = csv_project(svc, tmp_path, ROWS)
        a, steps = add_steps(svc, proj, "Граница", [
            {"title": "base", "source": "local", "sql": "SELECT * FROM prodazhi"},
            {"title": "grp", "source": "local", "sql": "SELECT region, count(*) AS n FROM prodazhi GROUP BY region"},
            {"title": "rows_left", "source": "local", "sql": f"SELECT d.region, count(base.id) AS n FROM {REGIONS} d LEFT JOIN base ON base.region = d.region GROUP BY 1 ORDER BY 1"},
            {"title": "grp_left", "source": "local", "sql": f"SELECT d.region, grp.n AS n FROM {REGIONS} d LEFT JOIN grp ON grp.region = d.region ORDER BY 1"},
            {"title": "rows_inner", "source": "local", "sql": "SELECT count(*) AS n FROM base JOIN (SELECT 1 AS one) o ON o.one = 1"}])
        dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Граница"})
        f = {"id": "f", "label": "region", "targets": [{"source": "local", "table": "prodazhi", "column": "region"}], "values": ["north"]}
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "filters": [f], "tiles": [tile(i, s, a["id"]) for i, s in enumerate(steps[2:], 1)]})
        got = refresh(svc, proj, dash["id"])
        t_rows, t_grp, t_inner = got["tiles"]
        # шаг без группировки под левым соединением: отказ целиком, числа без фильтра
        assert t_rows["filters"][0]["applied"] is False and "уверены" in t_rows["filters"][0]["reason"]
        assert {r[0]: int(r[1]) for r in t_rows["preview"]} == {"east": 1, "north": 2, "south": 2, "west": 0}
        # шаг с группировкой: условие до группировки верно, остальные регионы остаются пустыми
        assert t_grp["filters"] == [{"id": "f", "applied": True}]
        assert {r[0]: (None if r[1] is None else int(r[1])) for r in t_grp["preview"]} == {"east": None, "north": 2, "south": None, "west": None}
        # шаг-источник читается во внутреннем соединении: фильтр действует
        assert t_inner["filters"] == [{"id": "f", "applied": True}] and int(t_inner["preview"][0][0]) == 2
    finally:
        svc.close()


def test_rows_behind_a_filtered_left_join_tile_agree_with_the_number(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        a, steps = add_steps(svc, proj, "Строки", [{"title": "g", "sql": "SELECT c.city, count(o.order_id) AS n, sum(o.total_amount) AS s FROM public.customers c LEFT JOIN public.orders o ON o.customer_id = c.customer_id GROUP BY c.city ORDER BY c.city"}])
        dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Д"})
        f = {"id": "f", "label": "status", "targets": [{"source": "база", "table": "public.orders", "column": "status"}], "values": ["cancelled"]}
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "filters": [f], "tiles": [tile(1, steps[0], a["id"])]})
        t = refresh(svc, proj, dash["id"])["tiles"][0]
        exp = direct_rows("select c.city, count(*), sum(o.total_amount) from public.customers c join public.orders o on o.customer_id = c.customer_id where o.status = 'cancelled' group by 1 order by 1")
        assert [(r[0], int(r[1]), Decimal(r[2])) for r in t["preview"]] == [(r[0], r[1], r[2]) for r in exp]  # города без отменённых заказов отпали
        for i, (city, n, s) in enumerate(exp):
            for col, want in (("n", n), ("s", s)):
                r = svc.call("result.rows", {"project": proj["path"], "ref": t["result"]["ref"], "column": col, "row": i, "limit": 500})
                assert r["total"] == n and r["check"]["ok"] is True and Decimal(r["check"]["number"]) == want
                names = [c["name"] for c in r["columns"]]
                assert all(row[names.index("o.status")] == "cancelled" and row[names.index("c.city")] == city for row in r["rows"])
        # отбор щелчком работает по тем же правилам
        got = svc.call("dashboard.get", {"project": proj["path"], "dashboard": dash["id"], "live": {"picks": [{"tile": "t1", "column": "city", "value": exp[0][0]}]}})
        assert got["tiles"][0]["filters"] == [{"id": "f", "applied": True}]
    finally:
        svc.close()
