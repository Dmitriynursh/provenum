"""0.4.1: ошибки 0.4.0 из docs/issues.md (ОШ-12…25), часть службы. Каждая проверка — сценарий, в котором 0.4.0 ошибалась."""

from __future__ import annotations

import os
import time
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from dash_support import add_steps, csv_project, pg_project, refresh, tile
from pg_support import direct_rows
from svc_client import RpcFailure, Service

from analyst.service import live
from analyst.service.dfilter import Cond, rewrite

F = Cond("f1", "local", "orders", "status", ("new",))


def ref(svc, proj, method, step, **kw):
    return svc.call(method, {"project": proj["path"], "ref": step["result"]["ref"], **kw})


# --- ОШ-17: фильтр не превращает «строки без пары» в ноль ---------------------------------------------------------------------------

SEEKS = {
    "case_in_select": "select sum(case when o.id is null then 1 else 0 end) n from customers c left join orders o on o.cid = c.id",
    "filter_where": "select count(*) filter (where o.id is null) n from customers c left join orders o on o.cid = c.id",
    "having_null": "select c.id from customers c left join orders o on o.cid = c.id group by c.id having max(o.id) is null",
    "having_zero": "select c.id from customers c left join orders o on o.cid = c.id group by c.id having count(o.id) = 0",
    "having_less": "select c.id from customers c left join orders o on o.cid = c.id group by c.id having count(o.id) < 2",
    "difference": "select count(*) - count(o.id) n from customers c left join orders o on o.cid = c.id",
    "coalesce": "select sum(case when coalesce(o.id, 0) = 0 then 1 else 0 end) n from customers c left join orders o on o.cid = c.id",
    "outer_null": "select count(*) n from (select c.id, o.id as oid from customers c left join orders o on o.cid = c.id) t where t.oid is null",
    "outer_zero": "select count(*) n from (select c.id, count(o.id) as k from customers c left join orders o on o.cid = c.id group by c.id) t where k = 0",
    "with_zero": "with t as (select c.id, count(o.id) as k from customers c left join orders o on o.cid = c.id group by c.id) select sum(case when k = 0 then 1 else 0 end) n from t",
}
FINE = {
    "sum": "select c.id, sum(o.amount) s from customers c left join orders o on o.cid = c.id group by c.id",
    "coalesce_value": "select c.id, coalesce(sum(o.amount), 0) s from customers c left join orders o on o.cid = c.id group by c.id",
    "having_more": "select c.id from customers c left join orders o on o.cid = c.id group by c.id having count(o.id) > 1",
    "null_of_other_side": "select sum(case when c.name is null then 1 else 0 end) n from customers c left join orders o on o.cid = c.id",
    "outer_more": "select count(*) n from (select c.id, count(o.id) as k from customers c left join orders o on o.cid = c.id group by c.id) t where k > 2",
}


@pytest.mark.parametrize("name", list(SEEKS))
def test_filter_is_refused_when_the_query_looks_for_unmatched_rows(name):
    rw = rewrite(SEEKS[name], "duckdb", [F], set())
    assert rw.problems.get("f1") == "s_flt_why_unsure" and not rw.hits and rw.sql == SEEKS[name]


@pytest.mark.parametrize("name", list(FINE))
def test_filter_still_applies_when_unmatched_rows_do_not_matter(name):
    rw = rewrite(FINE[name], "duckdb", [F], set())
    assert not rw.problems and rw.hits["f1"] == 1


# --- проект с базой ------------------------------------------------------------------------------------------------------------------

STEPS = {
    "cur": "SELECT status, CASE WHEN order_id % 2 = 0 THEN 'KZT' ELSE 'USD' END AS currency, sum(total_amount) AS s FROM public.orders GROUP BY 1, 2 ORDER BY 1, 2",
    "same": "SELECT status, 'KZT' AS currency, date_trunc('year', order_date)::date AS y, sum(total_amount) AS s FROM public.orders GROUP BY 1, 2, 3 ORDER BY 1, 3",
    "tz": "SELECT date_trunc('month', order_date) AS m, count(*) AS n, sum(total_amount) AS s FROM public.orders WHERE order_date >= '2025-01-01' GROUP BY 1 ORDER BY 1",
    "part": "SELECT st, count(*) AS n, sum(a) AS s FROM (SELECT status AS st, total_amount AS a, order_id, total_amount * 2 AS twice FROM public.orders) t GROUP BY st ORDER BY st",
    "deep": "SELECT z, sum(a) AS s FROM (SELECT st AS z, a FROM (SELECT status AS st, total_amount AS a FROM public.orders) q) t GROUP BY z ORDER BY z",
    "cities": "SELECT c.city, count(o.order_id) AS n FROM public.customers c LEFT JOIN public.orders o ON o.customer_id = c.customer_id GROUP BY c.city ORDER BY c.city",
    "one": "SELECT sum(total_amount) AS s FROM public.orders",
    "status": "SELECT status, count(*) AS n FROM public.orders GROUP BY status ORDER BY status",
}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("s041")
    svc = Service(tmp)
    proj = pg_project(svc, tmp)
    a, _ = add_steps(svc, proj, "Правки", [{"title": k, "sql": v} for k, v in STEPS.items()])
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 600)
    st = {s["title"]: s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]}
    yield svc, proj, a, st
    svc.close()


def test_pivot_never_adds_up_different_currencies_in_one_cell(env):
    svc, proj, a, st = env
    with pytest.raises(RpcFailure) as e:
        ref(svc, proj, "result.pivot", st["cur"], rows=["status"], cols=[], value="s")
    assert "currency" in str(e.value) and "валют" in str(e.value)
    got = ref(svc, proj, "result.pivot", st["cur"], rows=["status"], cols=["currency"], value="s")  # валюта названа: показывать можно
    assert got["cells"] and got["totals"] is None
    got = ref(svc, proj, "result.pivot", st["same"], rows=["status"], cols=[], value="s")  # одна валюта: складываем точно
    exp = dict(direct_rows("select status, sum(total_amount) from public.orders group by 1"))
    assert {r[0]: Decimal(str(c[0])) for r, c in zip(got["rows"], got["cells"], strict=True)} == exp


def test_a_business_unit_is_not_a_unit_of_measure():
    from analyst.service.pivot_svc import unit_columns

    cols = [{"name": n, "type": "text"} for n in ("business_unit", "community", "currency", "unit", "ед_изм")]
    assert unit_columns({"columns": cols}) == ["currency", "unit", "ед_изм"]


def test_rows_behind_a_group_by_time_with_a_zone(env):
    svc, proj, a, st = env
    for column, kind in (("n", "count"), ("s", "sum")):
        got = ref(svc, proj, "result.rows", st["tz"], column=column, row=2)
        assert got["check"]["kind"] == kind and got["check"]["ok"] is True and got["total"] > 0


@pytest.mark.parametrize("name", ["part", "deep"])
def test_rows_behind_a_subquery_with_a_part_of_the_columns(env, name):
    svc, proj, a, st = env
    got = ref(svc, proj, "result.rows", st[name], column="s", row=0)
    assert got["check"]["ok"] is True and got["total"] > 0
    assert [c["name"] for c in got["columns"]] == (["st", "a", "order_id"] if name == "part" else ["z", "a"])  # посчитанной колонки нет: её состав здесь не доказать


def test_filter_on_a_step_is_refused_when_the_next_step_counts_unmatched_rows(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = csv_project(svc, tmp_path, ["1;n;1;10;2025-01-01", "2;s;2;20;2025-01-02", "3;n;3;30;2025-01-03"])
        a, st = add_steps(svc, proj, "Цепочка", [
            {"title": "pairs", "source": "local", "sql": "select p.id, q.id as oid from prodazhi p left join prodazhi q on q.id = p.id + 1"},
            {"title": "lonely", "source": "local", "sql": "select count(*) as n from pairs where oid is null"},
            {"title": "allofthem", "source": "local", "sql": "select count(oid) as n from pairs"},
        ])
        d = svc.op("dashboard.create", {"project": proj["path"], "title": "Д"})
        flt = [{"id": "f1", "label": "Регион", "targets": [{"source": "local", "table": "prodazhi", "column": "region"}], "values": ["n"]}]
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "tiles": [tile(1, st[1], a["id"]), tile(2, st[2], a["id"])], "filters": flt})
        v = refresh(svc, proj, d["id"])
        assert v["tiles"][0]["filters"][0]["applied"] is False and str(v["tiles"][0]["preview"][0][0]) == "1"
        assert v["tiles"][1]["filters"][0]["applied"] is True
    finally:
        svc.close()


# --- временный вид -----------------------------------------------------------------------------------------------------------------------


def dash(svc, proj, title, tiles):
    d = svc.op("dashboard.create", {"project": proj["path"], "title": title})
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "tiles": tiles})
    return d["id"]


def test_refresh_drops_the_numbers_of_the_live_view(env):
    svc, proj, a, st = env
    did = dash(svc, proj, "Свежесть", [tile(1, st["status"], a["id"]), tile(2, st["cities"], a["id"])])
    refresh(svc, proj, did)
    pick = {"picks": [{"tile": "t1", "column": "status", "value": "new"}]}
    got = refresh(svc, proj, did, pick)
    assert got["tiles"][1]["stale"] is False
    folder = Path(proj["path"]) / ".local" / "runs" / "_live"
    assert list(folder.glob("*.json"))
    refresh(svc, proj, did)
    assert not list(folder.glob("*.json"))
    again = svc.call("dashboard.get", {"project": proj["path"], "dashboard": did, "live": pick})
    assert again["tiles"][1]["stale"] is True  # числа по прежним данным свежими не называем: окно попросит посчитать заново
    assert refresh(svc, proj, did, pick)["tiles"][1]["preview"] == got["tiles"][1]["preview"]


def test_trim_keeps_what_the_current_view_needs(tmp_path):
    folder = tmp_path / ".local" / "runs" / "_live"
    folder.mkdir(parents=True)
    for i in range(6):
        p = folder / f"c_{i}.json"
        p.write_text("{}", encoding="utf-8")
        os.utime(p, (time.time() - 100 + i, time.time() - 100 + i))
    live.trim(tmp_path, 2, {"c_0"})
    assert sorted(p.stem for p in folder.glob("*.json")) == ["c_0", "c_4", "c_5"]


# --- сохранение дашборда с устаревшей настройкой ---------------------------------------------------------------------------------------------


def as_saved(t, **over):
    keep = ("id", "stepId", "analysisId", "title", "at", "params", "ignores", "view", "compare")
    return {**{k: t[k] for k in keep if t.get(k) is not None}, **over}


def test_an_outdated_setting_of_one_tile_does_not_block_moving_another(env):
    svc, proj, a, st = env
    b, bs = add_steps(svc, proj, "План", [{"title": "План", "sql": "SELECT 5::numeric AS p"}])
    number = {"type": "number", "y": ["s"]}
    did = dash(svc, proj, "Устарело", [
        tile(1, st["one"], a["id"], view=number, compare={"with": "plan", "plan": {"analysisId": b["id"], "stepId": bs[0]["id"], "column": "p"}}),
        tile(2, st["status"], a["id"]), tile(3, bs[0], b["id"])])
    f = Path(proj["path"]) / "dashboards" / f"{did}.yaml"
    svc.op("analysis.delete", {"project": proj["path"], "analysis": b["id"]})
    v = svc.call("dashboard.get", {"project": proj["path"], "dashboard": did})
    moved = {"x": 0, "y": 9, "w": 6, "h": 4}
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "tiles": [as_saved(v["tiles"][0]), as_saved(v["tiles"][1], at=moved), as_saved(v["tiles"][2])]})
    doc = yaml.safe_load(f.read_text(encoding="utf-8"))
    assert doc["tiles"][1]["at"] == moved and doc["tiles"][0]["compare"]["plan"]["analysisId"] == b["id"] and doc["tiles"][2]["analysis"] == b["id"]
    # новое по-прежнему проверяется строго
    with pytest.raises(RpcFailure):
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "tiles": [as_saved(v["tiles"][1], compare=v["tiles"][0]["compare"], view={"type": "number", "y": ["n"]})]})
    with pytest.raises(RpcFailure):
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "tiles": [as_saved(v["tiles"][0], view={"type": "bar", "y": ["s"], "look": {"yMin": "5"}}, compare=None)]})


def test_a_hidden_column_renamed_in_a_subquery_is_not_given_out(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        svc.op("source.update", {"project": proj["path"], "source": "база", "hidden": ["public.orders.total_amount"]})
        a, _ = add_steps(svc, proj, "Скрытое", [{"title": "x", "sql": "SELECT status, count(*) AS n FROM (SELECT status, total_amount AS ship_date FROM public.orders) t GROUP BY status ORDER BY status"}])
        svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 600)
        st = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]
        got = ref(svc, proj, "result.rows", st, column="n", row=0)
        assert [c["name"] for c in got["columns"]] == ["status"] and got["check"]["ok"] is True
    finally:
        svc.close()
