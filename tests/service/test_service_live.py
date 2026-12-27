"""0.4.0, пункт 3 (и быстрые периоды, пункт 6): отбор щелчком, провал по дате, временные результаты, period.presets."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from dash_support import add_steps, pg_project, refresh, tile
from pg_support import direct_rows
from svc_client import RpcFailure, Service

from analyst import service as _svc  # noqa: F401
from analyst.service import live, presets
from analyst.service.live import Origin, trace

PERIOD = {"name": "period", "type": "date_range", "value": {"start": "2025-01-01", "end": "2025-07-01"}}
STEPS = [
    {"title": "Статусы", "sql": "SELECT status, count(*) AS n, sum(total_amount) AS s FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}} GROUP BY status ORDER BY status"},
    {"title": "Месяцы", "sql": "SELECT date_trunc('month', order_date)::date AS m, count(*) AS n FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}} GROUP BY 1 ORDER BY 1"},
    {"title": "Города", "sql": "SELECT c.city, count(o.order_id) AS n FROM public.customers c LEFT JOIN public.orders o ON o.customer_id = c.customer_id AND o.order_date >= {{period.start}} AND o.order_date < {{period.end}} GROUP BY c.city ORDER BY c.city"},
    {"title": "Посчитанное", "sql": "SELECT CASE WHEN total_amount > 100 THEN 'big' ELSE 'small' END AS bucket, upper(status) AS st, count(*) AS n FROM public.orders GROUP BY 1, 2 ORDER BY 1, 2"},
    {"title": "Платежи", "sql": "SELECT count(*) AS n FROM public.payments"},
]


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("live")
    svc = Service(tmp)
    proj = pg_project(svc, tmp)
    a, steps = add_steps(svc, proj, "Временный вид", STEPS, [PERIOD])
    dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Живой"})
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "params": [PERIOD], "tiles": [tile(i, s, a["id"]) for i, s in enumerate(steps, 1)]})
    base = refresh(svc, proj, dash["id"])
    yield svc, proj, a, dash["id"], steps, base
    svc.close()


def orders():
    return direct_rows("select order_id, customer_id, status, order_date from public.orders where order_date >= '2025-01-01' and order_date < '2025-07-01'")


def cities():
    return dict(direct_rows("select customer_id, city from public.customers"))


def by_city(rows):
    cm = cities()
    cnt = Counter()  # левое соединение с отбором по заказам: города без отобранных заказов отпадают
    for r in rows:
        cnt[cm[r[1]]] += 1
    return [[c, n] for c, n in sorted(cnt.items())]


def snap(view):
    return [t["preview"] for t in view["tiles"]]


def test_pick_by_a_plain_column_filters_the_other_tiles_only_and_leaves_saved_results_alone(env):
    svc, proj, a, did, steps, base = env
    path = Path(proj["path"]) / "dashboards" / f"{did}.yaml"
    yaml_before = path.read_text(encoding="utf-8")
    live_req = {"picks": [{"tile": "t1", "column": "status", "value": "cancelled"}]}
    pre = svc.call("dashboard.get", {"project": proj["path"], "dashboard": did, "live": live_req})  # ещё не посчитано: прежние числа, помечены устаревшими
    assert pre["tiles"][2]["stale"] is True and pre["tiles"][2]["preview"] == base["tiles"][2]["preview"]
    assert pre["tiles"][2]["filters"] == [{"id": "pick", "applied": True}]
    assert pre["tiles"][0]["stale"] is False and "filters" not in pre["tiles"][0]  # своя плитка щелчком не отбирается
    got = refresh(svc, proj, did, live_req)
    new_orders = [o for o in orders() if o[2] == "cancelled"]
    assert [[c, int(n)] for c, n in got["tiles"][2]["preview"]] == by_city(new_orders)  # соединение левое: города без заказов остались с нулём
    assert got["tiles"][2]["stale"] is False
    assert got["tiles"][0]["preview"] == base["tiles"][0]["preview"] and got["tiles"][4]["filters"] == [{"id": "pick", "applied": False, "reason": got["tiles"][4]["filters"][0]["reason"]}]
    assert "таблиц" in got["tiles"][4]["filters"][0]["reason"]
    # сохранённый вид и файл дашборда не тронуты
    plain = svc.call("dashboard.get", {"project": proj["path"], "dashboard": did})
    assert snap(plain) == snap(base) and not any(t["stale"] for t in plain["tiles"]) and not any("filters" in t for t in plain["tiles"])
    assert path.read_text(encoding="utf-8") == yaml_before
    # отметка «посчитано» у плиток прежняя, временные результаты лежат отдельно
    assert any((Path(proj["path"]) / ".local" / "runs" / "_live").glob("*.json"))
    p = svc.call("result.passport", {"project": proj["path"], "ref": got["tiles"][2]["result"]["ref"], "column": "n", "row": 0})
    assert "{{__flt" in p["sql"] and p["stale"] is False


def test_two_picks_on_one_column_are_or_and_on_two_columns_are_and(env):
    svc, proj, a, did, steps, base = env
    live_req = {"picks": [{"tile": "t1", "column": "status", "value": "new"}, {"tile": "t1", "column": "status", "value": "cancelled"}]}
    got = refresh(svc, proj, did, live_req)
    rows = [o for o in orders() if o[2] in ("new", "cancelled")]
    assert [[c, int(n)] for c, n in got["tiles"][2]["preview"]] == by_city(rows)


def test_pick_on_a_date_step_becomes_a_period_by_the_step(env):
    svc, proj, a, did, steps, base = env
    live_req = {"picks": [{"tile": "t2", "column": "m", "value": "2025-03-01"}]}
    got = refresh(svc, proj, did, live_req)
    rows = [o for o in orders() if date(2025, 3, 1) <= o[3] < date(2025, 4, 1)]  # март: [1 марта, 1 апреля)
    assert [[c, int(n)] for c, n in got["tiles"][2]["preview"]] == by_city(rows)
    exp = Counter(o[2] for o in rows)
    assert {r[0]: int(r[1]) for r in got["tiles"][0]["preview"]} == dict(exp)
    # квартал в конце года и февраль високосного года считаются календарём, а не тридцатью днями
    assert live.next_start(date(2025, 10, 1), "quarter") == date(2026, 1, 1) and live.next_start(date(2024, 2, 1), "month") == date(2024, 3, 1)
    assert live.next_start(date(2025, 12, 1), "month") == date(2026, 1, 1) and live.next_start(date(2025, 1, 1), "year") == date(2026, 1, 1)
    assert live.next_start(date(2025, 12, 29), "week") == date(2026, 1, 5)


@pytest.mark.parametrize("tileid,column,word", [("t4", "bucket", "посчитан"), ("t4", "st", "посчитан"), ("t1", "n", "посчитан"), ("t1", "nope", "нет такой"), ("t99", "n", "нет")])
def test_pick_that_cannot_be_derived_is_refused_with_a_reason_and_nothing_changes(env, tileid, column, word):
    svc, proj, a, did, steps, base = env
    live_req = {"picks": [{"tile": tileid, "column": column, "value": "x"}]}
    with pytest.raises(RpcFailure) as e:
        svc.call("dashboard.get", {"project": proj["path"], "dashboard": did, "live": live_req})
    assert e.value.code in ("cannot_pick", "not_found") and word in e.value.data["message"]
    with pytest.raises(RpcFailure):
        svc.op("dashboard.refresh", {"project": proj["path"], "dashboard": did, "live": live_req})
    assert snap(svc.call("dashboard.get", {"project": proj["path"], "dashboard": did})) == snap(base)


def test_drill_changes_the_date_step_and_narrows_the_period(env):
    svc, proj, a, did, steps, base = env
    live_req = {"drill": {"t2": {"grain": "day", "start": "2025-03-01", "end": "2025-04-01"}}}
    got = refresh(svc, proj, did, live_req)
    exp = Counter(o[3] for o in orders() if date(2025, 3, 1) <= o[3] < date(2025, 4, 1))
    t = got["tiles"][1]
    assert [r[0][:10] for r in t["preview"]] == [d.isoformat() for d in sorted(exp)] and [int(r[1]) for r in t["preview"]] == [exp[d] for d in sorted(exp)]
    assert {c["name"]: c for c in t["result"]["columns"]}["m"]["dateStep"] == "day" and t["stale"] is False
    other = [tt for i, tt in enumerate(got["tiles"]) if i != 1]  # другие плитки провалом не меняются
    assert all(x["preview"] == base["tiles"][i if i < 1 else i + 1]["preview"] for i, x in enumerate(other))
    plain = svc.call("dashboard.get", {"project": proj["path"], "dashboard": did})
    assert plain["tiles"][1]["preview"] == base["tiles"][1]["preview"] and plain["params"][0]["value"]["start"] == "2025-01-01"  # сохранённое прежнее


@pytest.mark.parametrize("tileid,drill,word", [
    ("t2", {"grain": "month", "start": "2025-03-01", "end": "2025-04-01"}, "мелкому"),  # тот же шаг
    ("t2", {"grain": "day", "start": "2025-04-01", "end": "2025-03-01"}, "конец"),
    ("t2", {"grain": "day", "start": "2026-01-01", "end": "2026-02-01"}, "не пересекается"),
    ("t1", {"grain": "day", "start": "2025-03-01", "end": "2025-04-01"}, "шаг даты"),  # шаг не доказан
])
def test_drill_that_is_not_honest_is_refused(env, tileid, drill, word):
    svc, proj, a, did, steps, base = env
    with pytest.raises(RpcFailure) as e:
        svc.call("dashboard.get", {"project": proj["path"], "dashboard": did, "live": {"drill": {tileid: drill}}})
    assert e.value.code == "cannot_drill" and word in e.value.data["message"].lower()


def test_live_results_are_trimmed_and_cleaned_on_open(env, tmp_path):
    svc, proj, a, did, steps, base = env
    base_dir = Path(proj["path"]) / ".local" / "runs" / "_live"
    assert base_dir.is_dir() and any(base_dir.glob("*.json"))
    res_dir = Path(proj["path"]) / ".local" / "results" / "база"
    for i in range(5):  # лишние временные результаты: остаются только свежие
        (base_dir / f"c_junk{i}.json").write_text(json.dumps({"ref": f"база:r-junk{i}", "executorRef": f"r-junk{i}", "sourceId": "база"}), encoding="utf-8")
        (res_dir / f"r-junk{i}.parquet").write_bytes(b"x")
    live.trim(Path(proj["path"]), keep=2)
    assert len(list(base_dir.glob("*.json"))) == 2
    assert len(list(res_dir.glob("r-junk*.parquet"))) <= 2
    svc.call("project.open", {"path": proj["path"]})
    assert not base_dir.exists()
    # сохранённые результаты дашборда остались: числа те же
    assert snap(svc.call("dashboard.get", {"project": proj["path"], "dashboard": did})) == snap(base)


def test_trace_follows_columns_through_steps_and_subqueries_and_refuses_calculated_values():
    steps = {"orders_step": ("SELECT status, order_date, total_amount FROM public.orders", "pg")}
    one = lambda sql, name, **kw: trace(sql, kw.get("dialect", "postgres"), "pg", name, kw.get("steps", {}))  # noqa: E731
    assert one("SELECT status, count(*) n FROM public.orders GROUP BY status", "status") == Origin("pg", "public.orders", "status")
    assert one("SELECT o.status AS s FROM orders o", "s") == Origin("pg", "public.orders", "status")
    assert one("SELECT s FROM (SELECT status AS s FROM public.orders) t", "s") == Origin("pg", "public.orders", "status")
    assert one("WITH x AS (SELECT status FROM public.orders) SELECT status FROM x", "status") == Origin("pg", "public.orders", "status")
    assert one("SELECT * FROM public.orders", "status") == Origin("pg", "public.orders", "status")
    assert one("SELECT date_trunc('month', order_date)::date AS m FROM public.orders", "m") == Origin("pg", "public.orders", "order_date", "month")
    assert one("SELECT status FROM orders_step", "status", dialect="duckdb", steps=steps) == Origin("pg", "public.orders", "status")
    assert one("SELECT region FROM prodazhi", "region", dialect="duckdb") == Origin("local", "prodazhi", "region")
    for bad in ("SELECT upper(status) AS s FROM public.orders", "SELECT count(*) AS s FROM public.orders", "SELECT status || 'x' AS s FROM public.orders",
                "SELECT status AS s FROM public.orders UNION SELECT status FROM public.orders",
                "SELECT CASE WHEN total_amount > 1 THEN 'a' END AS s FROM public.orders", "SELECT row_number() OVER () AS s FROM public.orders"):
        assert isinstance(one(bad, "s"), str), bad
    assert isinstance(one("SELECT status FROM public.orders, public.customers", "status"), str)  # неоднозначно


# --- быстрые периоды -------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("today,expect", [
    (date(2026, 1, 31), {"today": ("2026-01-31", "2026-02-01"), "yesterday": ("2026-01-30", "2026-01-31"), "last_7": ("2026-01-25", "2026-02-01"), "last_30": ("2026-01-02", "2026-02-01"),
                         "this_month": ("2026-01-01", "2026-02-01"), "prev_month": ("2025-12-01", "2026-01-01"), "this_quarter": ("2026-01-01", "2026-02-01"),
                         "prev_quarter": ("2025-10-01", "2026-01-01"), "this_year": ("2026-01-01", "2026-02-01"), "prev_year": ("2025-01-01", "2026-01-01"),
                         "last_12_months": ("2025-01-01", "2026-01-01")}),
    (date(2024, 2, 29), {"prev_month": ("2024-01-01", "2024-02-01"), "this_month": ("2024-02-01", "2024-03-01"), "last_30": ("2024-01-31", "2024-03-01"),
                         "this_quarter": ("2024-01-01", "2024-03-01"), "yesterday": ("2024-02-28", "2024-02-29"), "last_12_months": ("2023-02-01", "2024-02-01")}),
    (date(2026, 3, 1), {"prev_month": ("2026-02-01", "2026-03-01"), "this_month": ("2026-03-01", "2026-03-02"), "prev_quarter": ("2025-10-01", "2026-01-01")}),
    (date(2025, 12, 31), {"this_quarter": ("2025-10-01", "2026-01-01"), "this_year": ("2025-01-01", "2026-01-01"), "last_12_months": ("2024-12-01", "2025-12-01")}),
])
def test_quick_periods_by_calendar_end_not_included(today, expect):
    for pid, (lo, hi) in expect.items():
        got = presets.period_of(pid, today)
        assert (got[0].isoformat(), got[1].isoformat()) == (lo, hi), pid
    assert set(presets.IDS) == {"today", "yesterday", "last_7", "last_30", "this_month", "prev_month", "this_quarter", "prev_quarter", "this_year", "prev_year", "last_12_months"}


def test_presets_by_project_zone_are_remembered_and_recounted_only_by_refresh(tmp_path):
    svc = Service(tmp_path, {"PROVENUM_TEST_TODAY": "2025-03-15"})
    try:
        proj = pg_project(svc, tmp_path)
        got = svc.call("period.presets", {"project": proj["path"]})
        assert got["today"] == "2025-03-15" and {p["id"]: (p["start"], p["end"]) for p in got["presets"]}["prev_month"] == ("2025-02-01", "2025-03-01")
        a, steps = add_steps(svc, proj, "Периоды", [{"title": "Заказы", "sql": "SELECT count(*) AS n FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}}"}], [PERIOD])
        dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Периоды"})
        month = {"name": "period", "type": "date_range", "value": {"start": "2025-03-01", "end": "2025-03-16", "preset": "this_month"}}
        saved = svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "params": [month], "tiles": [tile(1, steps[0], a["id"])]})
        assert saved["params"][0]["value"] == month["value"]
        with pytest.raises(RpcFailure) as e:  # подпись не должна врать: даты те же, что считает служба
            svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "params": [{**month, "value": {**month["value"], "end": "2025-03-20"}}]})
        assert e.value.code == "bad_param"
        with pytest.raises(RpcFailure):
            svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "params": [{**month, "value": {**month["value"], "preset": "next_week"}}]})
        with pytest.raises(RpcFailure):  # быстрые периоды запоминает дашборд, не анализ
            svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [month]})
        got = refresh(svc, proj, dash["id"])
        exp = direct_rows("select count(*) from public.orders where order_date >= '2025-03-01' and order_date < '2025-03-16'")[0][0]
        assert got["tiles"][0]["preview"] in ([[exp]], [[str(exp)]])
        # наступил следующий день: открытие и просмотр дат не меняют, «Обновить» пересчитывает
        svc.close()
        svc2 = Service(tmp_path, {"PROVENUM_TEST_TODAY": "2025-03-20"})
        try:
            opened = svc2.call("dashboard.get", {"project": proj["path"], "dashboard": dash["id"]})
            assert opened["params"][0]["value"]["end"] == "2025-03-16" and opened["tiles"][0]["stale"] is False
            # назавтра дашборд по-прежнему правится: вчерашние даты те же, что в файле; новая плитка считается одна, даты и прежние числа на месте
            two = [tile(1, steps[0], a["id"]), tile(2, steps[0], a["id"], ignores=[])]
            svc2.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "params": opened["params"], "tiles": two})
            assert not svc2.job(svc2.op("dashboard.refresh", {"project": proj["path"], "dashboard": dash["id"], "tiles": ["t2"]})["job"], 300).get("error")
            one = svc2.call("dashboard.get", {"project": proj["path"], "dashboard": dash["id"]})
            assert one["params"] == opened["params"] and one["tiles"][1]["preview"] == opened["tiles"][0]["preview"] and one["tiles"][1]["stale"] is False
            svc2.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": two[:1]})
            after = refresh(svc2, proj, dash["id"])
            assert after["params"][0]["value"] == {"start": "2025-03-01", "end": "2025-03-21", "preset": "this_month"}
            exp2 = direct_rows("select count(*) from public.orders where order_date >= '2025-03-01' and order_date < '2025-03-21'")[0][0]
            assert after["tiles"][0]["preview"] in ([[exp2]], [[str(exp2)]]) and after["tiles"][0]["stale"] is False
            # живой пересчёт даты быстрых периодов не трогает
            svc2.op("dashboard.refresh", {"project": proj["path"], "dashboard": dash["id"], "live": {}})
            doc = yaml.safe_load((Path(proj["path"]) / "dashboards" / f"{dash['id']}.yaml").read_text(encoding="utf-8"))
            assert doc["params"]["period"]["preset"] == "this_month" and doc["params"]["period"]["end"] == "2025-03-21"
        finally:
            svc2.close()
    finally:
        svc.close()


def test_today_follows_the_project_zone(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from analyst.service import projects as pj

    monkeypatch.delenv("PROVENUM_TEST_TODAY", raising=False)
    svc = Service(tmp_path)
    try:
        for tz, hours in (("Pacific/Kiritimati", 14), ("Pacific/Pago_Pago", -11)):  # без летнего времени: независимый расчёт по смещению
            proj = svc.op("project.create", {"name": f"Пояс {hours}", "parent": str(tmp_path / "docs"), "timezone": tz})
            want = (datetime.now(timezone.utc) + timedelta(hours=hours)).date()
            got = presets.today_of(pj.norm(proj["path"]))
            assert got in (want, (datetime.now(timezone.utc) + timedelta(hours=hours, seconds=5)).date()), (tz, got, want)
    finally:
        svc.close()


def test_only_named_tiles_are_calculated_and_the_refresh_time_is_the_oldest_number(tmp_path):
    """Новая плитка сразу с числом: остальные плитки не запускаются, а «обновлено» не выдаёт старые числа за свежие."""
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        a, steps = add_steps(svc, proj, "Одна", [{"title": "Заказы", "sql": "SELECT count(*) AS n FROM public.orders"}, {"title": "Платежи", "sql": "SELECT count(*) AS n FROM public.payments"}])
        dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Одна"})
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": [tile(1, steps[0], a["id"])]})
        first = refresh(svc, proj, dash["id"])
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": [tile(1, steps[0], a["id"]), tile(2, steps[1], a["id"])]})
        assert not svc.job(svc.op("dashboard.refresh", {"project": proj["path"], "dashboard": dash["id"], "tiles": ["t2"]})["job"], 300).get("error")
        got = svc.call("dashboard.get", {"project": proj["path"], "dashboard": dash["id"]})
        assert got["tiles"][0]["result"] == first["tiles"][0]["result"]  # первая не пересчитывалась
        exp = direct_rows("select count(*) from public.payments")[0][0]
        assert got["tiles"][1]["preview"] in ([[exp]], [[str(exp)]]) and got["tiles"][1]["stale"] is False
        assert got["refreshedAt"] == first["refreshedAt"] <= got["tiles"][1]["result"]["executedAt"]
    finally:
        svc.close()
