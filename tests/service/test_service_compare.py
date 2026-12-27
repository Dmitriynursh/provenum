"""0.4.0, пункт 5: сравнение с прошлым периодом, годом и планом."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from dash_support import add_steps, pg_project, refresh, tile
from pg_support import direct_rows
from svc_client import RpcFailure, Service

from analyst.service import compare as cmp

D = date


@pytest.mark.parametrize("kind,s,e,until,exp", [
    ("previous", D(2025, 3, 1), D(2025, 4, 1), None, (D(2025, 2, 1), D(2025, 3, 1), None)),  # февраль: 28 дней, не 31
    ("previous", D(2024, 3, 1), D(2024, 4, 1), None, (D(2024, 2, 1), D(2024, 3, 1), None)),  # високосный февраль: 29 дней
    ("previous", D(2025, 1, 1), D(2025, 4, 1), None, (D(2024, 10, 1), D(2025, 1, 1), None)),  # квартал: три месяца назад
    ("previous", D(2025, 1, 15), D(2025, 2, 15), None, (D(2024, 12, 15), D(2025, 1, 15), None)),  # не месяцы: столько же дней
    ("previous", D(2025, 1, 31), D(2025, 2, 28), None, (D(2025, 1, 3), D(2025, 1, 31), None)),
    ("year", D(2024, 2, 29), D(2024, 3, 31), None, (D(2023, 2, 28), D(2023, 3, 31), None)),  # 29 февраля — 28 февраля
    ("year", D(2025, 1, 1), D(2026, 1, 1), None, (D(2024, 1, 1), D(2025, 1, 1), None)),
    ("previous", D(2025, 12, 1), D(2026, 2, 1), D(2025, 12, 31), (D(2025, 10, 1), D(2025, 11, 1), 31)),  # данные кончаются: столько же дней
    ("year", D(2025, 12, 1), D(2026, 1, 1), D(2025, 12, 15), (D(2024, 12, 1), D(2024, 12, 16), 15)),
    ("previous", D(2025, 12, 1), D(2026, 1, 1), D(2025, 12, 31), (D(2025, 11, 1), D(2025, 12, 1), None)),  # данные по последний день: период полный
])
def test_comparison_period(kind, s, e, until, exp):
    assert cmp.comparison_period(kind, s, e, until) == exp


def test_no_data_in_the_period_has_no_comparison():
    assert cmp.comparison_period("previous", D(2026, 1, 1), D(2026, 2, 1), D(2025, 12, 31)) == "s_cmp_why_nodata"


def _num(x):
    return Decimal(str(x))


def test_numbers_percent_rules():
    out = lambda cur, base, unit=None: cmp._numbers({"with": "previous", "percent": None}, Decimal(cur), Decimal(base), unit, None, {}, "clean")  # noqa: E731
    r = out("120", "100")
    assert r["delta"] == "20" and r["percent"] == "20" and r["deltaDisplay"].startswith("+")
    assert out("1", "3")["percent"] == "-66.666667" and out("100", "100")["percent"] == "0"
    r = out("5", "0")
    assert r["percent"] is None and r["delta"] == "5" and "ноль" in r["reason"]
    r = out("-5", "10")
    assert r["percent"] is None and r["delta"] == "-15" and "знак" in r["reason"]
    assert out("-5", "-10")["percent"] == "50"
    r = out("0.12", "0.10", "доля")
    assert r["percent"] is None and r["delta"] == "0.02" and "п. п." in r["deltaDisplay"] and r["deltaDisplay"].startswith("+2")
    r = out("12", "10", "%")
    assert r["percent"] is None and "п. п." in r["deltaDisplay"]
    assert out("0.1", "0.2")["delta"] == "-0.1"  # без потери точности


SQL = "SELECT count(*) AS n, sum(total_amount) AS s FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}}"
LINE = "SELECT date_trunc('month', order_date)::date AS m, count(*) AS n FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}} GROUP BY 1 ORDER BY 1"


def period(s, e):
    return {"name": "period", "type": "date_range", "value": {"start": s, "end": e}}


def cnt(s, e, extra=""):
    return direct_rows(f"select count(*), sum(total_amount) from public.orders where order_date >= '{s}' and order_date < '{e}' {extra}")[0]


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("cmp")
    svc = Service(tmp)
    proj = pg_project(svc, tmp)
    a, steps = add_steps(svc, proj, "Сравнение", [
        {"title": "Число", "sql": SQL, "chart": {"type": "number", "y": ["n"]}},
        {"title": "Линия", "sql": LINE, "chart": {"type": "line", "x": "m", "y": ["n"]}},
        {"title": "План", "sql": "SELECT 1000 AS plan"}], [period("2025-03-01", "2025-04-01")])
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"], "step": steps[2]["id"]})["job"], 300)
    yield svc, proj, a, steps
    svc.close()


def mk(svc, proj, a, steps, per, compare, filters=None, which=0):
    d = svc.op("dashboard.create", {"project": proj["path"], "title": f"C{abs(hash(str(compare)+str(per)))}"})
    p = {"project": proj["path"], "dashboard": d["id"], "params": [per], "tiles": [tile(1, steps[which], a["id"], compare=compare)]}
    if filters:
        p["filters"] = filters
    svc.op("dashboard.save", p)
    return d["id"]


def test_previous_year_and_leap_february_against_independent_counts(env):
    svc, proj, a, steps = env
    for s, e, kind, (cs, ce) in [("2025-03-01", "2025-04-01", "previous", ("2025-02-01", "2025-03-01")), ("2024-03-01", "2024-04-01", "previous", ("2024-02-01", "2024-03-01")),
                                 ("2025-03-01", "2025-04-01", "year", ("2024-03-01", "2024-04-01")), ("2025-01-15", "2025-02-15", "previous", ("2024-12-15", "2025-01-15"))]:
        did = mk(svc, proj, a, steps, period(s, e), {"with": kind})
        t = refresh(svc, proj, did)["tiles"][0]
        c = t["comparison"]
        cur, base = cnt(s, e)[0], cnt(cs, ce)[0]
        assert _num(t["preview"][0][0]) == cur and c["with"] == kind and _num(c["base"]) == base and _num(c["delta"]) == cur - base, (s, kind)
        if base:
            assert Decimal(c["percent"]) == ((Decimal(cur - base) / base) * 100).quantize(Decimal("0.000001")).normalize() or abs(Decimal(c["percent"]) - Decimal(cur - base) / base * 100) < Decimal("0.000001")
        assert c["period"] == {"start": cs, "end": ce} and "partialDays" not in c and c["state"] == t["state"], (c["state"], t["state"])
        assert t["compare"] == {"with": kind} and t["stale"] is False


def test_unfinished_period_compares_the_same_number_of_days(env):
    svc, proj, a, steps = env
    until = direct_rows("select max(order_date) from public.orders")[0][0]
    s, e = date(until.year, until.month, 1).isoformat(), date(until.year + 1, 1, 1).isoformat()
    did = mk(svc, proj, a, steps, period(s, e), {"with": "year"})
    c = refresh(svc, proj, did)["tiles"][0]["comparison"]
    days = (until - date.fromisoformat(s)).days + 1
    if until.month == 12 and until.day == 31:
        pytest.skip("данные по конец года: период не обрывается")
    assert c.get("partialDays") == days and "первые" in c["label"]


def test_plan_value_and_step_units_and_stale_numbers(env):
    svc, proj, a, steps = env
    did = mk(svc, proj, a, steps, period("2025-03-01", "2025-04-01"), {"with": "plan", "plan": {"value": "500.5"}})
    t = refresh(svc, proj, did)["tiles"][0]
    cur = cnt("2025-03-01", "2025-04-01")[0]
    assert _num(t["comparison"]["delta"]) == Decimal(cur) - Decimal("500.5") and t["comparison"]["label"] == "к плану"
    did = mk(svc, proj, a, steps, period("2025-03-01", "2025-04-01"), {"with": "plan", "plan": {"analysisId": a["id"], "stepId": steps[2]["id"], "column": "plan"}})
    t = refresh(svc, proj, did)["tiles"][0]
    assert _num(t["comparison"]["base"]) == 1000 and _num(t["comparison"]["delta"]) == cur - 1000
    # смена периода: пока не обновили, сравнение не выдаётся за посчитанное
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": did, "params": [period("2025-04-01", "2025-05-01")]})
    v = svc.call("dashboard.get", {"project": proj["path"], "dashboard": did})["tiles"][0]
    assert v["stale"] is True and v["comparison"]["state"] == "not_checked" and v["comparison"]["delta"] is None


def test_filters_apply_to_the_comparison_number_too(env):
    svc, proj, a, steps = env
    flt = [{"id": "f", "label": "status", "targets": [{"source": "база", "table": "public.orders", "column": "status"}], "values": ["shipped"]}]
    did = mk(svc, proj, a, steps, period("2025-03-01", "2025-04-01"), {"with": "previous"}, flt)
    t = refresh(svc, proj, did)["tiles"][0]
    cur, base = cnt("2025-03-01", "2025-04-01", "and status = 'shipped'")[0], cnt("2025-02-01", "2025-03-01", "and status = 'shipped'")[0]
    assert _num(t["preview"][0][0]) == cur and _num(t["comparison"]["base"]) == base


def test_line_gets_points_of_the_previous_period_at_the_current_places(env):
    svc, proj, a, steps = env
    did = mk(svc, proj, a, steps, period("2025-03-01", "2025-06-01"), {"with": "previous"}, which=1)
    c = refresh(svc, proj, did)["tiles"][0]["comparison"]
    exp = dict(direct_rows("select date_trunc('month', order_date)::date, count(*) from public.orders where order_date >= '2024-12-01' and order_date < '2025-03-01' group by 1"))
    assert [p["x"][:10] for p in c["points"]] == ["2025-03-01", "2025-04-01", "2025-05-01"]
    assert [_num(p["y"]) for p in c["points"]] == [exp[date(2024, 12, 1)], exp[date(2025, 1, 1)], exp[date(2025, 2, 1)]]  # март — к декабрю: сдвиг на три месяца


def test_bad_compare_is_refused(env):
    svc, proj, a, steps = env
    d = svc.op("dashboard.create", {"project": proj["path"], "title": "Плохое"})
    for bad, which in (({"with": "x"}, 0), ({"with": "plan"}, 0), ({"with": "plan", "plan": {"value": "abc"}}, 0), ({"with": "previous", "plan": {"value": "1"}}, 0),
                       ({"with": "plan", "plan": {"analysisId": a["id"], "stepId": "nope", "column": "c"}}, 0)):
        with pytest.raises(RpcFailure) as e:
            svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [period("2025-03-01", "2025-04-01")], "tiles": [tile(1, steps[which], a["id"], compare=bad)]})
        assert e.value.code in ("bad_request", "not_found")
    bar = svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Столбцы", "sql": LINE, "chart": {"type": "bar", "x": "m", "y": ["n"]}}})["steps"][-1]
    with pytest.raises(RpcFailure):
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [period("2025-03-01", "2025-04-01")], "tiles": [tile(1, bar, a["id"], compare={"with": "previous"})]})
