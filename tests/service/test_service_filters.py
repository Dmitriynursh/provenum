"""0.4.0, пункт 2: фильтры дашборда. Условие ложится на чтение таблицы до группировки; числа сверяются с независимым расчётом по строкам таблиц."""

from __future__ import annotations

import os
import re
import uuid
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from dash_support import add_steps, csv_project, pg_project, refresh, tile
from pg_support import direct_rows, drop_rights_db, make_rights_db, pg_info
from svc_client import RpcFailure, Service

from analyst.service.dfilter import Cond, rewrite

# --- переписывание запроса: сверка с независимым расчётом на DuckDB в этом же процессе ----------------------------------------------


@pytest.fixture(scope="module")
def duck():
    import duckdb

    con = duckdb.connect()
    con.execute("create table orders(id int, cust int, region text, amount decimal(10,2), d date)")
    con.execute("insert into orders values (1,1,'n',10,'2024-01-01'),(2,2,'s',20,'2024-01-02'),(3,3,null,30,'2024-02-01'),(4,1,'n',5,'2024-02-03'),(5,9,'e',7,'2024-03-01'),(6,2,null,3,'2024-03-02')")
    con.execute("create table cust(cid int, name text)")
    con.execute("insert into cust values (1,'a'),(2,'b'),(3,'c'),(4,'z')")
    yield con
    con.close()


CASES = {
    "inner": "select c.name, sum(o.amount) s from orders o join cust c on c.cid=o.cust group by 1 order by 1",
    "subquery": "select count(*) from (select * from orders where amount>5) x",
    "cte": "with a as (select * from orders) select region, count(*) from a group by 1 order by 1",
    "cte_same_name": "with orders as (select * from orders where amount>5) select count(*) from orders",
    "union": "select id from orders where amount>8 union all select id from orders where amount<8 order by 1",
    "exists": "select cid from cust c where exists (select 1 from orders o where o.cust=c.cid) order by 1",
    "in": "select cid from cust where cid in (select cust from orders) order by 1",
    "two_aliases": "select a.id, b.id from orders a join orders b on a.cust=b.cust and a.id<b.id order by 1,2",
    "having": "select cust, sum(amount) s from orders group by cust having sum(amount)>5 order by 1",
    "scalar_sub": "select cid, (select count(*) from orders o where o.cust=c.cid) n from cust c order by 1",
    "window": "select id, sum(amount) over (partition by cust) from orders order by 1",
    "star_qualified": "select o.*, c.name from orders o left join cust c on c.cid=o.cust order by o.id",
}
VALUES = [("n",), ("n", None), (None,), ("s", "e"), ("zzz",)]


@pytest.mark.parametrize("values", VALUES)
@pytest.mark.parametrize("name", list(CASES))
def test_rewritten_query_gives_the_same_answer_as_the_query_on_the_prefiltered_table(duck, name, values):
    sql = CASES[name]
    rw = rewrite(sql, "duckdb", [Cond("f1", "local", "orders", "region", values)], set())
    assert not rw.problems and rw.hits["f1"] >= 1 and ("{{__flt" in rw.sql) == any(v is not None for v in values)
    marks = ",".join("?" for v in values if v is not None)
    where = " or ".join(([f"region in ({marks})"] if marks else []) + (["region is null"] if None in values else []))
    duck.execute("create or replace temp table orders_f as select * from orders where " + where, [v for v in values if v is not None])
    duck.execute("alter table orders rename to orders_full")
    duck.execute("alter table orders_f rename to orders")
    try:
        expected = duck.execute(sql).fetchall()
    finally:
        duck.execute("drop table orders")
        duck.execute("alter table orders_full rename to orders")
    args = [rw.params[n] for n in re.findall(r"\{\{(__flt\d+)\}\}", rw.sql)]
    got = duck.execute(re.sub(r"\{\{__flt\d+\}\}", "?", rw.sql), args).fetchall()
    assert got == expected, (name, values)
    assert not [v for v in values if v is not None and f"'{v}'" in rw.sql]  # значения человека в текст не попадают


def test_unsure_queries_are_left_alone_with_a_reason():
    cond = [Cond("f1", "local", "orders", "region", ("n",))]
    assert rewrite("select 1 from", "duckdb", cond, set()).problems == {"f1": "s_flt_why_parse"}
    assert rewrite("select * from orders tablesample 10 percent", "duckdb", cond, set()).problems == {"f1": "s_flt_why_unsure"}
    got = rewrite("select cid from cust", "duckdb", cond, set())  # таблицу запрос не читает
    assert not got.problems and not got.hits and got.sql == "select cid from cust"
    got = rewrite("select * from orders", "duckdb", cond, {"orders"})  # результат шага с тем же именем — не таблица источника
    assert not got.hits


def test_params_of_the_query_survive_the_rewrite():
    cond = [Cond("f1", "local", "orders", "region", ("n",))]
    rw = rewrite("select count(*) from orders where d >= {{period.start}} and d < {{period.end}}", "duckdb", cond, set())
    assert "{{period.start}}" in rw.sql and "{{period.end}}" in rw.sql and rw.hits == {"f1": 1}


# --- база: числа сверяются с расчётом по строкам таблиц ------------------------------------------------------------------------------

STEPS = [
    {"title": "A по статусам", "sql": "SELECT status, count(*) AS n, sum(total_amount) AS s FROM public.orders GROUP BY status ORDER BY status"},
    {"title": "B левое соединение", "sql": "SELECT c.city, count(o.order_id) AS n FROM public.customers c LEFT JOIN public.orders o ON o.customer_id = c.customer_id GROUP BY c.city ORDER BY c.city"},
    {"title": "C внутреннее и having", "sql": "SELECT c.city, sum(o.total_amount) AS s FROM public.orders o JOIN public.customers c ON c.customer_id = o.customer_id GROUP BY c.city HAVING count(*) > 2 ORDER BY c.city"},
    {"title": "D два псевдонима", "sql": "SELECT count(*) AS n FROM public.orders a JOIN public.orders b ON a.customer_id = b.customer_id AND a.order_id < b.order_id"},
    {"title": "E cte", "sql": "WITH x AS (SELECT * FROM public.orders WHERE total_amount > 100) SELECT count(*) AS n, count(DISTINCT customer_id) AS u FROM x"},
    {"title": "F union", "sql": "SELECT count(*) AS n FROM (SELECT order_id FROM public.orders WHERE status = 'new' UNION ALL SELECT order_id FROM public.orders WHERE status = 'shipped') t"},
    {"title": "G exists и in", "sql": "SELECT count(*) AS n FROM public.customers c WHERE EXISTS (SELECT 1 FROM public.orders o WHERE o.customer_id = c.customer_id) AND c.customer_id IN (SELECT customer_id FROM public.orders)"},
    {"title": "H без таблицы", "sql": "SELECT count(*) AS n FROM public.products"},
    {"title": "I полное соединение", "sql": "SELECT count(*) AS n FROM public.orders o FULL JOIN public.customers c ON c.customer_id = o.customer_id"},
]
LETTERS = "ABCDEFGHI"


def dec(x):
    return Decimal(str(x))


def expected(statuses: set, ship_values: set | None = None) -> dict:
    """Независимый расчёт по строкам таблиц: оставляем заказы нужных статусов и считаем каждый запрос руками."""
    orders = direct_rows("select order_id, customer_id, status, total_amount, ship_date from public.orders")
    cust = dict(direct_rows("select customer_id, city from public.customers"))
    keep = [o for o in orders if (o[2] in statuses if ship_values is None else o[4] in ship_values)]
    out: dict = {}
    g: dict = defaultdict(lambda: [0, Decimal(0)])
    for o in keep:
        g[o[2]][0] += 1
        g[o[2]][1] += o[3]
    out["A"] = [[k, v[0], v[1]] for k, v in sorted(g.items())]
    by_city_n = Counter()
    for o in keep:
        by_city_n[cust[o[1]]] += 1
    out["B"] = [[c, n] for c, n in sorted(by_city_n.items())]  # левое соединение: города без отобранных заказов отпадают (условие и в where)
    s: dict = defaultdict(lambda: [0, Decimal(0)])
    for o in keep:
        s[cust[o[1]]][0] += 1
        s[cust[o[1]]][1] += o[3]
    out["C"] = [[c, v[1]] for c, v in sorted(s.items()) if v[0] > 2]
    per = Counter(o[1] for o in keep)
    out["D"] = [[sum(n * (n - 1) // 2 for n in per.values())]]
    big = [o for o in keep if o[3] > 100]
    out["E"] = [[len(big), len({o[1] for o in big})]]
    out["F"] = [[sum(1 for o in keep if o[2] in ("new", "shipped"))]]
    out["G"] = [[len(per)]]
    out["H"] = [[direct_rows("select count(*) from public.products")[0][0]]]
    out["I"] = [[len(keep)]]  # полное соединение: строки без пары (клиенты без отобранных заказов) отпадают
    return out


def same(rows, exp):
    assert len(rows) == len(exp), (rows, exp)
    for r, e in zip(rows, exp, strict=True):
        assert len(r) == len(e)
        for a, b in zip(r, e, strict=True):
            if isinstance(b, Decimal) or isinstance(b, int) and not isinstance(a, str):
                assert dec(a) == dec(b), (rows, exp)
            else:
                assert a == b, (rows, exp)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("filters")
    svc = Service(tmp)
    proj = pg_project(svc, tmp)
    a, steps = add_steps(svc, proj, "Фильтры", STEPS)
    dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Фильтры"})
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": [tile(i, s, a["id"]) for i, s in enumerate(steps, 1)]})
    yield svc, proj, a, dash["id"], steps
    svc.close()


def flt(fid, values, table="public.orders", column="status", label=None):
    return {"id": fid, "label": label or column, "targets": [{"source": "база", "table": table, "column": column}], "values": values}


def rows_of(view):
    return {LETTERS[i]: t["preview"] for i, t in enumerate(view["tiles"])}


def test_filter_changes_every_number_correctly_and_keeps_old_numbers_honest(env):
    svc, proj, a, did, steps = env
    base = refresh(svc, proj, did)
    full = expected({"new", "cancelled", "shipped"})
    for k, rows in rows_of(base).items():
        same(rows, full[k])
    assert not any(t.get("filters") for t in base["tiles"])
    # фильтр сохранён, но не пересчитан: плитки устарели, старые числа показаны как старые, не как отфильтрованные
    saved = svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f1", ["new", "cancelled"])]})
    assert saved["filters"][0]["values"] == ["new", "cancelled"]
    for i, t in enumerate(saved["tiles"]):
        if LETTERS[i] == "H":
            assert t["stale"] is False and t["filters"] == [{"id": "f1", "applied": False, "reason": t["filters"][0]["reason"]}] and "таблиц" in t["filters"][0]["reason"]
        else:
            assert t["stale"] is True and t["filters"] == [{"id": "f1", "applied": True}], LETTERS[i]
            same(t["preview"], full[LETTERS[i]])
    got = refresh(svc, proj, did)
    exp = expected({"new", "cancelled"})
    for k, rows in rows_of(got).items():
        same(rows, exp[k])
    assert not any(t["stale"] for t in got["tiles"])
    # пустой список значений — фильтр не действует, прежние числа возвращаются без пересчёта и не выдаются за отфильтрованные
    off = svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f1", [])]})
    assert not any(t["stale"] for t in off["tiles"]) and not any(t.get("filters") for t in off["tiles"])
    for k, rows in rows_of(off).items():
        same(rows, full[k])
    # и обратно: те же значения снова — отфильтрованные числа находятся по отпечатку
    on = svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f1", ["new", "cancelled"])]})
    assert not any(t["stale"] for t in on["tiles"])
    same(rows_of(on)["B"], exp["B"])
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": []})


def test_null_in_values_means_is_null_and_dates_are_typed_parameters(env):
    svc, proj, a, did, steps = env
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f2", [None], column="ship_date")]})
    got = refresh(svc, proj, did)
    exp = expected(set(), {None})
    unfiltered = expected({"new", "cancelled", "shipped"})
    for i, (k, rows) in enumerate(rows_of(got).items()):
        if k in "BI":  # таблица на «пустой» стороне, среди значений пустое: «нет пары» и «пустое» не различить — фильтр не применён
            same(rows, unfiltered[k])
            assert got["tiles"][i]["filters"][0]["applied"] is False and "уверены" in got["tiles"][i]["filters"][0]["reason"]
        else:
            same(rows, exp[k])
    assert rows_of(got)["A"] == [["cancelled", 501, "{}".format(rows_of(got)["A"][0][2])], ["new", 87, rows_of(got)["A"][1][2]]]  # 588 заказов без даты отгрузки
    day = direct_rows("select ship_date from public.orders where ship_date is not null group by 1 order by count(*) desc, 1 limit 1")[0][0]
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f2", [None, day.isoformat()], column="ship_date")]})
    got = refresh(svc, proj, did)
    exp = expected(set(), {None, day})
    for k, rows in rows_of(got).items():
        same(rows, unfiltered[k] if k in "BI" else exp[k])
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": []})


def test_two_filters_on_two_tables_apply_together_and_the_value_of_another_type_is_refused(env):
    svc, proj, a, did, steps = env
    city = direct_rows("select city from public.customers group by 1 order by count(*) desc, 1 limit 1")[0][0]
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f1", ["shipped"]), flt("f3", [city], table="public.customers", column="city")]})
    got = refresh(svc, proj, did)
    orders = direct_rows("select o.order_id, o.total_amount from public.orders o join public.customers c on c.customer_id = o.customer_id where o.status = 'shipped' and c.city = %s" % ("'" + city.replace("'", "''") + "'"))
    g = got["tiles"][0]  # A читает только orders: действует один фильтр
    assert [f["applied"] for f in g["filters"]] == [True, False] and "таблицу" in g["filters"][1]["reason"]
    c = got["tiles"][2]  # C соединяет обе таблицы: действуют оба
    assert [f["applied"] for f in c["filters"]] == [True, True]
    same(rows_of(got)["C"], [[city, sum((o[1] for o in orders), Decimal(0))]] if len(orders) > 2 else [])
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f4", ["abc"], column="order_id")]})
    bad = refresh(svc, proj, did)  # значения должны подходить к колонке: не угадываем, плитка показывает причину
    assert bad["tiles"][0]["state"] == "blocked" and "order_id" not in bad["tiles"][0]["error"]["message"] and "abc" in bad["tiles"][0]["error"]["message"]
    assert bad["tiles"][7]["state"] != "blocked"  # плитка без этой таблицы не затронута
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": []})


def test_filter_columns_and_values(env):
    svc, proj, a, did, steps = env
    cols = svc.call("filter.columns", {"project": proj["path"], "dashboard": did})["columns"]
    by = {c["label"]: c for c in cols}
    assert by["status"]["distinct"] == 3 and by["status"]["targets"] == [{"source": "база", "table": "public.orders", "column": "status"}]
    assert by["city"]["distinct"] == 7 and set(by["city"]["tiles"]) == {"t2", "t3", "t7", "t9"}  # плитки, где читается customers
    assert "order_id" not in by  # больше тысячи значений
    assert {t["table"] for t in by["customer_id"]["targets"]} == {"public.orders", "public.customers"}  # одна колонка в разных таблицах — один фильтр
    assert "total_amount" not in by  # числа с дробью по значениям не отбирают
    vals = svc.call("filter.values", {"project": proj["path"], "target": by["status"]["targets"][0]})
    assert vals == {"values": [{"value": "shipped", "count": 7585}, {"value": "cancelled", "count": 501}, {"value": "new", "count": 87}], "more": False}
    found = svc.call("filter.values", {"project": proj["path"], "target": by["status"]["targets"][0], "search": "ship"})["values"]
    assert found == [{"value": "shipped", "count": 7585}]
    assert svc.call("filter.values", {"project": proj["path"], "target": by["status"]["targets"][0], "search": "100%"})["values"] == []  # % и _ ищутся как знаки
    ship = svc.call("filter.values", {"project": proj["path"], "target": {"source": "база", "table": "public.orders", "column": "ship_date"}})
    assert {"value": None, "count": 588} in ship["values"] and len(ship["values"]) == 200 and ship["more"] is True
    with pytest.raises(RpcFailure) as e:  # таблица, которую не читает ни одна плитка
        svc.call("filter.values", {"project": proj["path"], "target": {"source": "база", "table": "public.payments", "column": "status"}})
    assert e.value.code == "not_found"


def test_hidden_columns_are_not_offered_read_or_saved(env):
    svc, proj, a, did, steps = env
    svc.op("source.update", {"project": proj["path"], "source": "база", "hidden": ["public.customers.city"]})
    try:
        cols = svc.call("filter.columns", {"project": proj["path"], "dashboard": did})["columns"]
        assert "city" not in {c["label"] for c in cols}
        with pytest.raises(RpcFailure) as e:
            svc.call("filter.values", {"project": proj["path"], "target": {"source": "база", "table": "public.customers", "column": "city"}})
        assert e.value.code == "not_found"
        with pytest.raises(RpcFailure) as e:
            svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f3", ["x"], table="public.customers", column="city")]})
        assert e.value.code == "bad_request"
    finally:
        svc.op("source.update", {"project": proj["path"], "source": "база", "hidden": []})


def test_bad_filters_are_refused(env):
    svc, proj, a, did, steps = env
    good = flt("f1", ["new"])
    for bad in ([{**good, "id": ""}], [good, good], [{**good, "targets": []}], [{**good, "label": " "}], [{**good, "values": [{"x": 1}]}], [{**good, "values": ["x"] * 201}],
                [{**good, "targets": [{"source": "база", "table": "public.orders"}]}], [{**good, "id": "pick"}]):
        with pytest.raises(RpcFailure) as e:
            svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": bad})
        assert e.value.code == "bad_request", bad


def test_filter_is_in_the_file_only_when_set_old_dashboards_stay_as_they_were(env):
    svc, proj, a, did, steps = env
    path = Path(proj["path"]) / "dashboards" / f"{did}.yaml"
    assert "filters" not in yaml.safe_load(path.read_text(encoding="utf-8"))
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f1", ["new", None])]})
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["filters"] == [flt("f1", ["new", None])]
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": []})
    assert "filters" not in yaml.safe_load(path.read_text(encoding="utf-8"))


def test_passport_shows_the_query_that_gave_the_number_with_the_filter(env):
    svc, proj, a, did, steps = env
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": [flt("f1", ["new"])]})
    got = refresh(svc, proj, did)
    t = got["tiles"][0]
    p = svc.call("result.passport", {"project": proj["path"], "ref": t["result"]["ref"], "column": "n", "row": 0})
    assert "{{__flt" in p["sql"] and "status" in p["sql"] and p["value"] == 87
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "filters": []})


# --- права и файлы ----------------------------------------------------------------------------------------------------------------


def test_rewritten_query_reads_only_columns_the_role_may_read_and_has_the_same_rights(tmp_path):
    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    db, role, password = make_rights_db(info, uuid.uuid4().hex[:8])
    svc = Service(tmp_path)
    try:
        proj = svc.op("project.create", {"name": "Права", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
        svc.op("source.connect", {"project": proj["path"], "name": "lead", "pg": {"host": info["host"], "port": int(info["port"]), "database": db, "user": role, "ssl": "disable"},
                                  "password": password, "tables": [], "trustExtensions": [], "acceptWarnings": True})
        a, steps = add_steps(svc, proj, "Права", [{"title": "По a", "source": "lead", "sql": "SELECT a, count(*) AS n, sum(b) AS sb FROM public.partial GROUP BY a ORDER BY a"},
                                                  {"title": "Закрыта", "source": "lead", "sql": "SELECT count(*) AS n FROM public.nogo"}])
        dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Права"})
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": [tile(1, steps[0], a["id"]), tile(2, steps[1], a["id"])],
                                  "filters": [{"id": "f", "label": "a", "targets": [{"source": "lead", "table": "public.partial", "column": "a"}], "values": [1, 4]}]})
        got = refresh(svc, proj, dash["id"])
        from pg_support import sql_as_admin  # noqa: F401

        import asyncpg  # noqa: F401
        adm = info["admin"]
        import asyncio

        async def q():
            c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database=db)
            try:
                return [tuple(r.values()) for r in await c.fetch("select a, count(*), sum(b) from public.partial where a in (1,4) group by a order by a")]
            finally:
                await c.close()

        exp = asyncio.run(q())
        same(got["tiles"][0]["preview"], [list(r) for r in exp])
        assert got["tiles"][0]["filters"] == [{"id": "f", "applied": True}]
        assert got["tiles"][1]["state"] == "blocked" and got["tiles"][1]["error"]["code"] == "no_access"  # права те же, что у обычного запроса
    finally:
        svc.close()
        drop_rights_db(info, db, role)


ROWS = ["1;north;10;100;2025-01-05", "2;north;11;50;2025-01-20", "3;south;10;70;2025-02-02", "4;east;12;30;2025-02-03", "5;south;13;20;2025-03-09", "6;north;14;5;2025-03-10"]


@pytest.mark.skipif(os.name != "nt", reason="чтение файлов: Windows")
def test_filter_on_a_file_table_flows_through_local_steps(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = csv_project(svc, tmp_path, ROWS)
        a, steps = add_steps(svc, proj, "Файл", [
            {"title": "По регионам", "source": "local", "sql": "SELECT region, sum(amount) AS s, count(*) AS n FROM prodazhi GROUP BY region ORDER BY region"},
            {"title": "Итог", "source": "local", "sql": "SELECT sum(s) AS total, sum(n) AS cnt FROM po_regionam"},
            {"title": "Самосоединение", "source": "local", "sql": "SELECT count(*) AS n FROM prodazhi a JOIN prodazhi b ON a.cust = b.cust AND a.id < b.id"}])
        dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Файл"})
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": [tile(i, s, a["id"]) for i, s in enumerate(steps, 1)]})
        got = refresh(svc, proj, dash["id"])
        assert got["tiles"][1]["preview"] == [[sum(int(r.split(";")[3]) for r in ROWS), len(ROWS)]] or [float(x) for x in got["tiles"][1]["preview"][0]] == [sum(int(r.split(";")[3]) for r in ROWS), len(ROWS)]
        f = {"id": "f", "label": "region", "targets": [{"source": "local", "table": "prodazhi", "column": "region"}], "values": ["north", "east"]}
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "filters": [f]})
        got = refresh(svc, proj, dash["id"])
        keep = [r.split(";") for r in ROWS if r.split(";")[1] in ("north", "east")]
        assert [[x[0], float(x[1]), x[2]] for x in [[r[0], r[1], r[2]] for r in got["tiles"][0]["preview"]]] == [["east", 30.0, 1], ["north", 155.0, 3]]
        assert [float(x) for x in got["tiles"][1]["preview"][0]] == [185.0, 4]  # цепочка: условие действует на шаг-источник, его результат идёт дальше
        per = Counter(r[2] for r in keep)
        assert [float(x) for x in got["tiles"][2]["preview"][0]] == [sum(n * (n - 1) // 2 for n in per.values())]
        assert all(t["filters"] == [{"id": "f", "applied": True}] for t in got["tiles"])
        cols = svc.call("filter.columns", {"project": proj["path"], "dashboard": dash["id"]})["columns"]
        by = {c["label"]: c for c in cols}
        assert by["region"]["distinct"] == 3 and by["region"]["targets"] == [{"source": "local", "table": "prodazhi", "column": "region"}]
        vals = svc.call("filter.values", {"project": proj["path"], "target": by["region"]["targets"][0]})["values"]
        assert vals[0] == {"value": "north", "count": 3} and len(vals) == 3
    finally:
        svc.close()
