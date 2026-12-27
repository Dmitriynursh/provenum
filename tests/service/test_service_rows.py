"""0.4.0, пункт 4: result.rows — строки за числом, сверка суммы и числа, отказ для сложных запросов, скрытые колонки."""

from __future__ import annotations

import os
from decimal import Decimal

import pytest
from dash_support import add_steps, csv_project, pg_project, refresh, tile
from pg_support import direct_rows
from svc_client import RpcFailure, Service

STEPS = {
    "status": "SELECT status, count(*) AS n, sum(total_amount) AS s, avg(total_amount) AS a, count(DISTINCT customer_id) AS u FROM public.orders GROUP BY status ORDER BY status",
    "ship": "SELECT ship_date, count(*) AS n, sum(total_amount) AS s FROM public.orders GROUP BY ship_date ORDER BY ship_date NULLS FIRST",
    "join": "SELECT c.city, count(*) AS n, sum(o.total_amount) AS s FROM public.orders o JOIN public.customers c ON c.customer_id = o.customer_id WHERE o.status <> 'cancelled' GROUP BY c.city ORDER BY c.city",
    "month": "SELECT date_trunc('month', order_date)::date AS m, count(*) AS n FROM public.orders WHERE order_date >= '2025-01-01' GROUP BY 1 ORDER BY 1",
    "having": "SELECT status, count(*) AS n FROM public.orders GROUP BY status HAVING count(*) > 100 ORDER BY status",
    "distinct": "SELECT DISTINCT status FROM public.orders",
    "window": "SELECT status, count(*) AS n, sum(count(*)) OVER () AS total FROM public.orders GROUP BY status",
    "cte": "WITH x AS (SELECT * FROM public.orders) SELECT status, count(*) AS n FROM x GROUP BY status",
    "union": "SELECT status, count(*) AS n FROM public.orders GROUP BY status UNION ALL SELECT 'all', count(*) FROM public.orders",
    "sub": "SELECT s.status, count(*) AS n FROM (SELECT status, customer_id FROM public.orders GROUP BY status, customer_id) s GROUP BY s.status",
    "plain": "SELECT order_id, total_amount FROM public.orders ORDER BY order_id",
    "expr": "SELECT status, count(*) * 2 AS twice, max(total_amount) AS mx FROM public.orders GROUP BY status",
    "total": "SELECT count(*) AS n, sum(total_amount) AS s FROM public.orders WHERE status = 'new'",
    "limited": "SELECT status, count(*) AS n FROM public.orders GROUP BY status ORDER BY status LIMIT 2",
    "ratio": "SELECT status, sum(total_amount) / count(*) AS r FROM public.orders GROUP BY status",
}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("rows")
    svc = Service(tmp)
    proj = pg_project(svc, tmp)
    a, steps = add_steps(svc, proj, "Строки", [{"title": k, "sql": v} for k, v in STEPS.items()])
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 600)
    got = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]
    yield svc, proj, a, {s["title"]: s for s in got}
    svc.close()


def cell_row(svc, proj, step, key_col, key):
    page = svc.call("result.page", {"project": proj["path"], "ref": step["result"]["ref"], "offset": 0, "limit": 500})
    names = [c["name"] for c in step["result"]["columns"]]
    i = names.index(key_col)
    return next(r for r, row in zip(page["index"], page["rows"], strict=True) if row[i] == key)


def rows(svc, proj, step, column, row, **kw):
    return svc.call("result.rows", {"project": proj["path"], "ref": step["result"]["ref"], "column": column, "row": row, **kw})


def test_count_and_sum_rows_match_the_number_and_the_independent_query(env):
    svc, proj, a, st = env
    s = st["status"]
    for status in ("new", "cancelled", "shipped"):
        r = cell_row(svc, proj, s, "status", status)
        n, total = direct_rows(f"select count(*), sum(total_amount) from public.orders where status = '{status}'")[0]
        got = rows(svc, proj, s, "n", r, limit=7)
        assert got["total"] == n and len(got["rows"]) == min(7, n) and got["more"] == (n > 7)
        assert got["check"] == {"kind": "count", "number": str(n), "rows": str(n), "ok": True}
        names = [c["name"] for c in got["columns"]]
        assert names == ["order_id", "customer_id", "order_date", "ship_date", "status", "total_amount"]
        assert {row[names.index("status")] for row in got["rows"]} == {status}  # строки именно этой группы
        got = rows(svc, proj, s, "s", r, limit=3)
        assert got["check"]["kind"] == "sum" and got["check"]["ok"] is True and Decimal(got["check"]["rows"]) == total and Decimal(got["check"]["number"]) == total
        assert got["total"] == n
    r = cell_row(svc, proj, s, "status", "new")
    avg = rows(svc, proj, s, "a", r)  # среднее и число разных не складываются: строки есть, сверки нет и сказано почему
    assert avg["check"] is None and "сумма и число строк" in avg["checkNote"] and avg["total"] == 87
    assert rows(svc, proj, s, "u", r)["check"] is None
    one = rows(svc, proj, s, "n", r, limit=500)
    assert len(one["rows"]) == 87 and one["more"] is False


def test_null_key_selects_the_rows_with_null(env):
    svc, proj, a, st = env
    s = st["ship"]
    page = svc.call("result.page", {"project": proj["path"], "ref": s["result"]["ref"], "offset": 0, "limit": 2})
    assert page["rows"][0][0] is None  # группа «нет даты отгрузки» стоит первой
    got = rows(svc, proj, s, "n", 0, limit=500)
    exp = direct_rows("select count(*), sum(total_amount) from public.orders where ship_date is null")[0]
    assert got["total"] == exp[0] == 588 and got["check"]["ok"] is True
    names = [c["name"] for c in got["columns"]]
    assert all(row[names.index("ship_date")] is None for row in got["rows"])
    got = rows(svc, proj, s, "s", 0)
    assert Decimal(got["check"]["rows"]) == exp[1]
    # дата — обычный ключ
    day = page["rows"][1][0]
    got = rows(svc, proj, s, "n", 1)
    assert got["total"] == direct_rows(f"select count(*) from public.orders where ship_date = '{day[:10]}'")[0][0] and got["check"]["ok"] is True


def test_join_rows_show_both_tables_and_the_where_of_the_query_is_kept(env):
    svc, proj, a, st = env
    s = st["join"]
    page = svc.call("result.page", {"project": proj["path"], "ref": s["result"]["ref"], "offset": 0, "limit": 1})
    city = page["rows"][0][0]
    got = rows(svc, proj, s, "s", 0, limit=4)
    q = "'" + city.replace("'", "''") + "'"
    n, total = direct_rows(f"select count(*), sum(o.total_amount) from public.orders o join public.customers c on c.customer_id = o.customer_id where o.status <> 'cancelled' and c.city = {q}")[0]
    assert got["total"] == n and Decimal(got["check"]["rows"]) == total and got["check"]["ok"] is True
    names = [c["name"] for c in got["columns"]]
    assert "o.order_id" in names and "c.city" in names and all(row[names.index("c.city")] == city and row[names.index("o.status")] != "cancelled" for row in got["rows"])


def test_date_step_key_gives_the_month_rows(env):
    svc, proj, a, st = env
    s = st["month"]
    page = svc.call("result.page", {"project": proj["path"], "ref": s["result"]["ref"], "offset": 0, "limit": 3})
    m = page["rows"][1][0][:10]
    got = rows(svc, proj, s, "n", 1, limit=500)
    exp = direct_rows(f"select count(*) from public.orders where order_date >= '{m}' and order_date < ('{m}'::date + interval '1 month')")[0][0]
    assert got["total"] == exp and got["check"]["ok"] is True


def test_total_without_a_group_opens_all_rows_that_were_counted(env):
    svc, proj, a, st = env
    got = rows(svc, proj, st["total"], "s", 0, limit=500)
    assert got["total"] == 87 and got["check"]["ok"] is True and len(got["rows"]) == 87


@pytest.mark.parametrize("title,column,word", [
    ("having", "n", "having"), ("distinct", "status", "distinct"), ("window", "n", "оконные"), ("cte", "n", "with"), ("union", "n", "несколько запросов"),
    ("sub", "n", "подзапрос"), ("plain", "total_amount", "нет суммы"), ("limited", "n", "limit"), ("expr", "twice", None), ("expr", "mx", None)])
def test_complex_queries_say_why_the_rows_cannot_be_opened(env, title, column, word):
    svc, proj, a, st = env
    if word is None:  # max: агрегат есть, строки открываются, но сверить нельзя
        got = rows(svc, proj, st[title], column, 0)
        assert got["check"] is None and got["total"] > 0
        return
    with pytest.raises(RpcFailure) as e:
        rows(svc, proj, st[title], column, 0)
    assert e.value.code == "cannot_open_rows" and word in e.value.data["message"]


def test_ratio_is_not_a_sum_and_has_no_check(env):
    svc, proj, a, st = env
    got = rows(svc, proj, st["ratio"], "r", 0)
    assert got["check"] is None and got["total"] > 0


def test_limits_and_bad_requests(env):
    svc, proj, a, st = env
    for lim in (0, 501, -3):
        with pytest.raises(RpcFailure) as e:
            rows(svc, proj, st["status"], "n", 0, limit=lim)
        assert e.value.code == "bad_request"
    with pytest.raises(RpcFailure) as e:
        rows(svc, proj, st["status"], "n", 99)
    assert e.value.code == "not_found"
    with pytest.raises(RpcFailure) as e:
        rows(svc, proj, st["status"], "zzz", 0)
    assert e.value.code == "bad_request"


def test_hidden_columns_are_not_given_out(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        svc.op("source.update", {"project": proj["path"], "source": "база", "hidden": ["public.orders.total_amount", "public.orders.customer_id"]})
        a, steps = add_steps(svc, proj, "Скрытое", [{"title": "g", "sql": STEPS["status"]}])
        svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
        st = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]
        cols = {c["name"]: c for c in st["result"]["columns"]}
        assert cols["s"]["hidden"] is True and cols["n"]["hidden"] is False
        got = rows(svc, proj, st, "n", 0, limit=3)
        assert [c["name"] for c in got["columns"]] == ["order_id", "order_date", "ship_date", "status"]  # скрытых колонок в строках нет
        assert all(len(r) == 4 for r in got["rows"])
        with pytest.raises(RpcFailure) as e:  # само число скрытой колонки открыть нельзя
            rows(svc, proj, st, "s", 0)
        assert e.value.code == "cannot_open_rows" and "скрыта" in e.value.data["message"]
    finally:
        svc.close()


def test_rows_of_a_dashboard_tile_with_a_filter_are_the_filtered_rows(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        a, steps = add_steps(svc, proj, "Плитка", [{"title": "g", "sql": STEPS["status"]}])
        d = svc.op("dashboard.create", {"project": proj["path"], "title": "Д"})
        f = {"id": "f", "label": "city", "targets": [{"source": "база", "table": "public.customers", "column": "city"}], "values": []}
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "tiles": [tile(1, steps[0], a["id"])], "filters": [
            {"id": "f", "label": "status", "targets": [{"source": "база", "table": "public.orders", "column": "status"}], "values": ["new", "shipped"]}]})
        got = refresh(svc, proj, d["id"])
        t = got["tiles"][0]
        assert [r[0] for r in t["preview"]] == ["new", "shipped"]
        r = rows(svc, proj, {"result": t["result"]}, "n", 0, limit=500)
        assert r["total"] == 87 and r["check"]["ok"] is True and {row[4] for row in r["rows"]} == {"new"}
        r = rows(svc, proj, {"result": t["result"]}, "n", 1, limit=2)
        assert r["total"] == 7585 and r["more"] is True and r["check"]["ok"] is True
    finally:
        svc.close()


@pytest.mark.skipif(os.name != "nt", reason="чтение файлов: Windows")
def test_file_rows_and_a_step_dependency(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = csv_project(svc, tmp_path, ["1;north;10;100;2025-01-05", "2;north;11;50;2025-01-20", "3;south;10;70;2025-02-02", "4;;12;30;2025-02-03"])
        a, steps = add_steps(svc, proj, "Файл", [
            {"title": "r", "source": "local", "sql": "SELECT region, sum(amount) AS s, count(*) AS n FROM prodazhi GROUP BY region ORDER BY region NULLS LAST"},
            {"title": "t", "source": "local", "sql": "SELECT sum(s) AS total FROM r"}])
        svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
        got = {s["title"]: s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]}
        r = rows(svc, proj, got["r"], "s", 0)
        assert r["total"] == 2 and r["check"] == {"kind": "sum", "number": "150", "rows": "150", "ok": True} or r["check"]["ok"] is True
        r = rows(svc, proj, got["r"], "n", 2)  # группа без региона
        assert r["total"] == 1 and r["check"]["ok"] is True and r["rows"][0][1] is None
        with pytest.raises(RpcFailure) as e:
            rows(svc, proj, got["t"], "total", 0)
        assert e.value.code == "cannot_open_rows"
    finally:
        svc.close()
