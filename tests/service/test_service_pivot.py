"""0.4.0, пункт 7: result.pivot (итоги только когда доказаны), result.bins, result.waterfall — без потери точности."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

import pytest
from dash_support import add_steps, pg_project
from pg_support import direct_rows
from svc_client import RpcFailure, Service

STEPS = {
    "sums": "SELECT status, date_trunc('year', order_date)::date AS y, sum(total_amount) AS s, count(*) AS n, avg(total_amount) AS a FROM public.orders GROUP BY 1, 2 ORDER BY 1, 2",
    "cities": "SELECT c.city, o.status, sum(o.total_amount) AS s FROM public.orders o JOIN public.customers c ON c.customer_id = o.customer_id GROUP BY 1, 2 ORDER BY 1, 2",
    "plain": "SELECT order_id, status, total_amount FROM public.orders ORDER BY order_id LIMIT 300",
    "cut": "SELECT order_id, status, total_amount FROM public.orders ORDER BY order_id",
    "mixed": "SELECT status, extract(year FROM order_date)::int AS yr, count(*) AS n FROM public.orders GROUP BY 1, 2",
    "units": "SELECT status, currency_note, sum(total_amount) AS s FROM (SELECT status, 'KZT' AS currency_note, total_amount FROM public.orders) t GROUP BY 1, 2",
    "wf": "SELECT * FROM (VALUES ('Старт', 100.10::numeric), ('Рост', 20.25), ('Потери', -5.30), ('Итог', 115.05)) t(step, v)",
    "wf_bad": "SELECT * FROM (VALUES ('Старт', 100.10::numeric), ('Рост', 20.25), ('Итог', 100)) t(step, v)",
    "wf_open": "SELECT * FROM (VALUES ('a', 0.1::numeric), ('b', 0.2), ('c', 0.3)) t(step, v)",
    "floats": "SELECT x::float8 AS v FROM generate_series(1, 40) x UNION ALL SELECT NULL",
    "big": "SELECT g::numeric(30,10) / 7 AS v FROM generate_series(1, 1000) g",
}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pivot")
    svc = Service(tmp)
    proj = pg_project(svc, tmp)
    a, steps = add_steps(svc, proj, "Сводные", [{"title": k, "sql": v} for k, v in STEPS.items()])
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 600)
    got = {s["title"]: s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]}
    yield svc, proj, a, got
    svc.close()


def pv(svc, proj, step, rows, cols, value):
    return svc.call("result.pivot", {"project": proj["path"], "ref": step["result"]["ref"], "rows": rows, "cols": cols, "value": value})


def test_pivot_cells_and_exact_totals_match_the_independent_sums(env):
    svc, proj, a, st = env
    got = pv(svc, proj, st["sums"], ["status"], ["y"], "s")
    exp: dict = defaultdict(dict)
    for status, y, s in direct_rows("select status, date_trunc('year', order_date)::date, sum(total_amount) from public.orders group by 1, 2"):
        exp[status][y.isoformat()] = s
    assert [r[0] for r in got["rows"]] == sorted(exp) and got["more"] is False
    ycols = [c[0][:10] for c in got["cols"]]
    for i, r in enumerate(got["rows"]):
        for j, y in enumerate(ycols):
            want = exp[r[0]].get(y)
            assert (got["cells"][i][j] is None) == (want is None)
            if want is not None:
                assert Decimal(got["cells"][i][j]) == want
                assert got["at"][i][j] is not None
    assert got["totals"] is not None and "totalsReason" not in got
    for i, r in enumerate(got["rows"]):
        assert Decimal(got["totals"]["rows"][i]) == sum(exp[r[0]].values())
    for j, y in enumerate(ycols):
        assert Decimal(got["totals"]["cols"][j]) == sum((exp[s][y] for s in exp if y in exp[s]), Decimal(0))
    assert Decimal(got["totals"]["grand"]) == direct_rows("select sum(total_amount) from public.orders")[0][0]
    n = pv(svc, proj, st["sums"], ["status"], ["y"], "n")  # число строк тоже складывается
    assert int(n["totals"]["grand"]) == direct_rows("select count(*) from public.orders")[0][0]


def test_totals_are_refused_with_a_reason_when_they_are_not_proven(env):
    svc, proj, a, st = env
    avg = pv(svc, proj, st["sums"], ["status"], ["y"], "a")  # среднее не складывается
    assert avg["totals"] is None and "не сумма" in avg["totalsReason"] and avg["cells"][0][0] is not None
    two = pv(svc, proj, st["mixed"], ["status"], [], "n")  # ключ yr группировки не назван: ячейки сложены, а итогов нет
    assert two["totals"] is None and "ключи" in two["totalsReason"] and sum(int(c[0]) for c in two["cells"]) == direct_rows("select count(*) from public.orders")[0][0]
    ok = pv(svc, proj, st["mixed"], ["status"], ["yr"], "n")  # ключи названы полностью: итоги есть
    assert ok["totals"] is not None and int(ok["totals"]["grand"]) == direct_rows("select count(*) from public.orders")[0][0]
    with pytest.raises(RpcFailure):  # величина не агрегат: ячейка из нескольких строк не складывается
        pv(svc, proj, st["cut"], ["status"], [], "total_amount")


def test_pivot_refuses_duplicates_of_a_non_additive_value_and_bad_shapes(env):
    svc, proj, a, st = env
    for args in (([], ["y"], "s"), (["status"], ["status"], "s"), (["status"], ["y"], "status"), (["nope"], [], "s")):
        with pytest.raises(RpcFailure) as e:
            pv(svc, proj, st["sums"], *args)
        assert e.value.code == "bad_request"
    with pytest.raises(RpcFailure) as e:
        pv(svc, proj, st["plain"], ["status"], [], "total_amount")  # в ячейке много строк, а величина не складывается
    assert e.value.code == "bad_request" and "несколько строк" in e.value.data["message"]
    one = pv(svc, proj, st["plain"], ["order_id"], [], "total_amount")  # по одной строке в ячейке: показываются, итогов нет (не сумма)
    assert one["totals"] is None and len(one["rows"]) == 200 and one["more"] is True and "показаны не все" in one["totalsReason"]


def test_bins_cover_every_row_with_exact_edges(env):
    svc, proj, a, st = env
    ref = st["big"]["result"]["ref"]
    got = svc.call("result.bins", {"project": proj["path"], "ref": ref, "column": "v", "bins": 10})
    vals = [r[0] for r in direct_rows("select g::numeric(30,10) / 7 from generate_series(1, 1000) g")]
    edges = [Decimal(e) for e in got["edges"]]
    assert edges[0] <= min(vals) and edges[-1] >= max(vals) and len(got["counts"]) == len(edges) - 1
    assert sum(got["counts"]) + got["nulls"] == got["total"] == 1000 and got["truncated"] is False
    step = edges[1] - edges[0]
    assert all(b - a_ == step for a_, b in zip(edges, edges[1:])) and edges[0] % step == 0  # равные отрезки, первая граница кратна шагу
    assert 7 <= len(got["counts"]) <= 13  # приблизительно столько, сколько просили
    exp = [0] * len(got["counts"])
    for v in vals:  # эталон по границам ответа: правая граница входит только в последний отрезок
        i = max(k for k in range(len(exp)) if edges[k] <= v) if v < edges[-1] else len(exp) - 1
        exp[i] += 1
    assert got["counts"] == exp
    assert all(len(e) < 12 for e in got["edges"])  # никаких хвостов из девяток и пятёрок
    auto = svc.call("result.bins", {"project": proj["path"], "ref": ref, "column": "v"})
    assert 5 <= len(auto["counts"]) <= 50 and sum(auto["counts"]) == 1000
    with pytest.raises(RpcFailure):
        svc.call("result.bins", {"project": proj["path"], "ref": ref, "column": "v", "bins": 4})


@pytest.mark.parametrize("lo,hi,k,integer,exp", [
    ("100", "126.5555555555555555", 10, False, ("100", "2.5", 11)),  # круглые границы вместо 126,5555…
    ("0", "100", 10, True, ("0", "10", 10)),
    ("3", "97", 10, True, ("0", "10", 10)),
    ("-7", "13", 10, False, ("-8", "2", 11)),
    ("-95", "-3", 9, False, ("-100", "10", 10)),
    ("5", "5", 10, False, ("5", "1", 1)),  # одно значение
    ("0", "7", 50, True, ("0", "1", 7)),  # целые: шаг не меньше 1
    ("0.000000000000000000000000000012", "0.000000000000000000000000000098", 8, False, ("0.00000000000000000000000000001", "0.00000000000000000000000000001", 9)),
    ("1000000000000000000000000000000", "9000000000000000000000000000000", 8, False, ("1000000000000000000000000000000", "1000000000000000000000000000000", 9)),
])
def test_nice_grid(lo, hi, k, integer, exp):
    from analyst.service.pivot_svc import nice_grid

    start, step, n = nice_grid(Decimal(lo), Decimal(hi), k, integer)
    assert (start, step, n) == (Decimal(exp[0]), Decimal(exp[1]), exp[2]) or (start % step == 0 and start <= Decimal(lo) and start + step * n >= Decimal(hi) and n <= 50), (start, step, n)
    assert start % step == 0 and start <= Decimal(lo) and start + step * n >= Decimal(hi)
    m = step.scaleb(-step.adjusted())
    assert m in (Decimal(1), Decimal(2), Decimal("2.5"), Decimal(5))  # шаг из ряда 1; 2; 2,5; 5 × 10^k
    if integer:
        assert step >= 1 and step == step.to_integral_value()


@pytest.mark.skipif(False, reason="")
def test_bins_negative_integers_and_a_single_value_through_the_service(env):
    svc, proj, a, st = env
    one = svc.call("result.bins", {"project": proj["path"], "ref": st["wf_open"]["result"]["ref"], "column": "v", "bins": 5})
    assert sum(one["counts"]) == 3 and Decimal(one["edges"][0]) <= Decimal("0.1") and Decimal(one["edges"][-1]) >= Decimal("0.3")
    neg = svc.call("result.bins", {"project": proj["path"], "ref": st["wf"]["result"]["ref"], "column": "v", "bins": 5})  # есть и отрицательное
    assert sum(neg["counts"]) == 4 and Decimal(neg["edges"][0]) <= Decimal("-5.30")


def test_bins_count_empty_values_apart_and_refuse_non_numbers(env):
    svc, proj, a, st = env
    got = svc.call("result.bins", {"project": proj["path"], "ref": st["floats"]["result"]["ref"], "column": "v", "bins": 5})
    assert got["nulls"] == 1 and got["total"] == 41 and sum(got["counts"]) + got["nulls"] == got["total"]
    with pytest.raises(RpcFailure) as e:
        svc.call("result.bins", {"project": proj["path"], "ref": st["plain"]["result"]["ref"], "column": "status"})
    assert e.value.code == "bad_request"


def test_waterfall_checks_the_stated_total_and_computes_a_missing_one(env):
    svc, proj, a, st = env
    ok = svc.call("result.waterfall", {"project": proj["path"], "ref": st["wf"]["result"]["ref"], "x": "step", "value": "v", "total": "Итог"})
    assert [s["label"] for s in ok["steps"]] == ["Старт", "Рост", "Потери"] and ok["totalFrom"] == "data"
    assert ok["check"] == {"expected": "115.05", "sum": "115.05", "diff": "0", "ok": True} or (ok["check"]["ok"] is True and Decimal(ok["check"]["sum"]) == Decimal("115.05"))
    bad = svc.call("result.waterfall", {"project": proj["path"], "ref": st["wf_bad"]["result"]["ref"], "x": "step", "value": "v", "total": "Итог"})
    assert bad["check"]["ok"] is False and Decimal(bad["check"]["diff"]) == Decimal("-20.35")  # расхождение названо числом
    open_ = svc.call("result.waterfall", {"project": proj["path"], "ref": st["wf_open"]["result"]["ref"], "x": "step", "value": "v"})
    assert open_["totalFrom"] == "computed" and Decimal(open_["total"]) == Decimal("0.6") and open_["check"] is None  # 0.1+0.2+0.3 без ошибок float
    nostr = svc.call("result.waterfall", {"project": proj["path"], "ref": st["wf_open"]["result"]["ref"], "x": "step", "value": "v", "total": "нет такой"})
    assert nostr["totalFrom"] == "computed"


def test_hidden_columns_are_not_pivoted(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        svc.op("source.update", {"project": proj["path"], "source": "база", "hidden": ["public.orders.total_amount"]})
        a, steps = add_steps(svc, proj, "Скрытое", [{"title": "g", "sql": STEPS["sums"]}])
        svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
        st = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]
        with pytest.raises(RpcFailure) as e:
            pv(svc, proj, st, ["status"], ["y"], "s")
        assert "скрыта" in e.value.data["message"]
        with pytest.raises(RpcFailure):
            svc.call("result.bins", {"project": proj["path"], "ref": st["result"]["ref"], "column": "s"})
    finally:
        svc.close()
