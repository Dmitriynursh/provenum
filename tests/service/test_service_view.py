"""0.4.0, пункт 1: вид графика (Chart.look), свой вид плитки, текстовые плитки, additive и dateStep."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from dash_support import add_steps, pg_project, refresh, tile
from pg_support import direct_rows, pg_info
from svc_client import RpcFailure, Service

from analyst.service import look
from analyst.service.errors import ServiceError

BAR = {"type": "bar", "x": "status", "y": ["s"]}


def bad(chart, **kw):
    with pytest.raises(ServiceError) as e:
        look.check_chart(chart, **kw)
    assert e.value.code == "bad_request"
    return str(e.value)


# --- строгая проверка (без службы) ----------------------------------------------------------------------------------------------


def test_look_accepts_a_full_valid_look_and_keeps_it_unchanged():
    chart = {**BAR, "sort": "value_desc", "limit": 5, "other": True, "look": {
        "colors": {"north": "c1", "s": "c8"}, "labels": "last", "legend": "bottom", "xTitle": "Статус", "yTitle": "Сумма", "yMin": "0", "yMax": "1000.5",
        "format": {"decimals": 2, "scale": "thousand", "percent": False, "unit": "тг"}, "horizontal": True, "goal": {"value": "500", "label": "План"},
        "rules": [{"column": "s", "op": "between", "value": "1", "to": "10", "tone": "warn"}, {"column": "s", "op": "gt", "value": "-3.5", "tone": "good"}], "shade": True}}
    assert look.check_chart(chart) == chart


@pytest.mark.parametrize("patch,why", [
    ({"colors": {"x": "red"}}, "c1"), ({"colors": {"x": "c9"}}, "c1"), ({"colors": {"x": "#ff0000"}}, "c1"), ({"labels": "some"}, "all"), ({"legend": "top"}, "bottom"),
    ({"yMin": 0}, "строк"), ({"yMin": "abc"}, "строк"), ({"yMin": "NaN"}, "строк"), ({"yMin": "Infinity"}, "строк"), ({"yMax": ""}, "строк"),
    ({"yMin": "5", "yMax": "5"}, "меньше"), ({"yMin": "10", "yMax": "2"}, "меньше"),
    ({"format": {"decimals": 7}}, "6"), ({"format": {"decimals": -1}}, "6"), ({"format": {"decimals": True}}, "6"), ({"format": {"decimals": 1.5}}, "6"),
    ({"format": {"scale": "trillion"}}, "billion"), ({"format": {"zzz": 1}}, "поля"), ({"goal": {"value": 5}}, "строк"), ({"goal": {"label": "x"}}, "строк"),
    ({"rules": [{"column": "s", "op": "between", "value": "1", "tone": "bad"}]}, "обязательно"), ({"rules": [{"column": "s", "op": "between", "value": "5", "to": "1", "tone": "bad"}]}, "меньше"),
    ({"rules": [{"column": "s", "op": "gt", "value": "1", "tone": "red"}]}, "good"), ({"rules": [{"column": "s", "op": "gt", "value": "1", "to": "2", "tone": "bad"}]}, "поля"),
    ({"horizontal": "yes"}, "да или нет"), ({"unknown": 1}, "поля"),
])
def test_look_rejects_wrong_values(patch, why):
    assert why in bad({**BAR, "look": patch})


@pytest.mark.parametrize("ctype", ["bar", "stacked", "area", "waterfall", "combo", "histogram"])
def test_axis_bound_that_cuts_zero_is_refused_for_bars_areas_and_waterfalls_but_allowed_for_lines(ctype):
    chart = {"type": ctype, "x": "d", "y": ["v"], "lines": ["w"], "look": {"yMin": "10"}}
    assert "ноль" in bad(chart)
    assert "ноль" in bad({**chart, "look": {"yMax": "-1"}})
    assert look.check_chart({**chart, "look": {"yMin": "0", "yMax": "10"}})["look"]["yMin"] == "0"  # граница в нуле ноль не срезает
    assert look.check_chart({**chart, "look": {"yMin": "-5", "yMax": "10"}})
    for lt in ("line", "scatter"):
        assert look.check_chart({"type": lt, "x": "d", "y": ["v"], "look": {"yMin": "10", "yMax": "20"}})["look"]["yMin"] == "10"


def test_percent_and_own_unit_follow_the_unit_known_from_knowledge():
    cols = lambda unit: [{"name": "s", "unit": unit}]  # noqa: E731
    pct = {**BAR, "look": {"format": {"percent": True}}}
    own = {**BAR, "look": {"format": {"unit": "шт"}}}
    assert look.check_chart(pct, cols(None))  # единица неизвестна
    assert look.check_chart(pct, cols("доля"))  # доля
    assert look.check_chart(pct)  # результата ещё нет: решает показ (settle)
    assert "проценты" in bad(pct, columns=cols("%"))  # уже в процентах: второй раз не умножаем
    assert "проценты" in bad(pct, columns=cols("тг"))
    assert look.check_chart(own, cols(None))
    assert "единицу" in bad(own, columns=cols("тг"))  # известную единицу не заменяем
    # settle: даже если вид попал в файл раньше, чем единица стала известна, лишнее не показывается
    got = look.settle({**pct, "look": {"format": {"percent": True, "unit": "x", "decimals": 1}}}, cols("тг"))
    assert got["look"]["format"] == {"decimals": 1}


def test_sort_has_four_values_and_old_values_read_as_query():
    for v in look.SORTS:
        assert look.check_chart({**BAR, "sort": v})["sort"] == v
    assert "query" in bad({**BAR, "sort": "desc"})
    assert look.read_chart({**BAR, "sort": "desc"})["sort"] == "query" and look.read_chart({**BAR, "sort": "label"})["sort"] == "label"
    assert look.settle({**BAR, "sort": "asc"}, None)["sort"] == "query"


def test_model_charts_keep_working_and_new_kinds_are_not_proposed_by_the_model():
    old = {"type": "line", "x": "d", "y": ["v"], "sort": "desc", "limit": 3}  # старый ответ: sort свободной строкой
    assert look.check_chart(old, from_model=True)["sort"] == "query"
    assert look.check_chart({"type": "bar", "x": "a"}, from_model=True)["y"] == []
    for chart in ({"type": "waterfall", "x": "a", "y": ["v"]}, {"type": "bar", "x": "a", "y": ["v"], "look": {"labels": "all"}}, {"type": "bar", "y": ["v"], "lines": ["w"]}):
        assert "модель" in bad(chart, from_model=True)
    assert "заливка" in bad({"type": "heat", "y": ["v"]}, from_model=True).lower()


def test_new_chart_kinds_need_their_fields():
    assert look.check_chart({"type": "pivot", "rows": ["a"], "cols": ["b"], "y": ["v"]})
    assert look.check_chart({"type": "pivot", "rows": ["a"], "cols": [], "y": ["v"]})
    bad({"type": "pivot", "rows": ["a"], "cols": ["b"], "y": ["v", "w"]})
    bad({"type": "combo", "x": "a", "y": ["v"]})
    assert look.check_chart({"type": "combo", "x": "a", "y": ["v"], "lines": ["w"]})
    bad({"type": "waterfall", "y": ["v"]})
    bad({"type": "histogram", "y": ["v"], "bins": 4})
    assert look.check_chart({"type": "histogram", "y": ["v"], "bins": 20})
    assert look.check_chart({"type": "map", "place": "country", "y": ["v"]}) and look.check_chart({"type": "map", "lat": "la", "lon": "lo", "y": ["v"]})
    bad({"type": "map", "y": ["v"]})
    bad({"type": "map", "place": "c", "lat": "la", "lon": "lo", "y": ["v"]})
    bad({"type": "ring", "y": ["v"]})


# --- через службу и базу -----------------------------------------------------------------------------------------------------------


SQL_BY_STATUS = ("SELECT status, sum(total_amount) AS s, count(*) AS n, avg(total_amount) AS a, count(DISTINCT customer_id) AS u, "
                 "sum(total_amount) / count(*) AS ratio FROM public.orders GROUP BY status ORDER BY status")
SQL_DAYS = "SELECT date_trunc('day', order_date) AS d, count(*) AS n FROM public.orders WHERE order_date >= '2025-12-01' GROUP BY 1 ORDER BY 1"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("view")
    svc = Service(tmp)
    proj = pg_project(svc, tmp)
    a, steps = add_steps(svc, proj, "Вид", [{"title": "По статусам", "sql": SQL_BY_STATUS, "chart": BAR}, {"title": "По дням", "sql": SQL_DAYS},
                                            {"title": "Всего", "sql": "SELECT count(*) AS n FROM public.orders", "chart": {"type": "number", "y": ["n"]}}])
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    yield svc, proj, a, svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]
    svc.close()


def test_result_columns_say_what_is_additive_and_which_date_step_is_proven(env):
    svc, proj, a, steps = env
    cols = {c["name"]: c for c in steps[0]["result"]["columns"]}
    assert cols["s"].get("additive") is True and cols["n"].get("additive") is True  # сумма и число строк складываются
    for name in ("a", "u", "ratio", "status"):
        assert not cols[name].get("additive"), name  # среднее, число разных и отношение не складываются
    days = {c["name"]: c for c in steps[1]["result"]["columns"]}
    assert days["d"]["dateStep"] == "day" and days["n"].get("additive") is True


def test_step_save_checks_the_chart_with_the_known_unit_and_old_charts_still_open(env):
    svc, proj, a, steps = env
    sid = steps[0]["id"]
    save = lambda chart: svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"id": sid, "kind": "sql", "chart": chart}})  # noqa: E731
    with pytest.raises(RpcFailure) as e:
        save({**BAR, "look": {"yMin": "5"}})
    assert e.value.code == "bad_request" and "ноль" in e.value.data["message"]
    with pytest.raises(RpcFailure):
        save({**BAR, "sort": "weird"})
    got = save({**BAR, "sort": "label", "look": {"colors": {"paid": "c2"}, "labels": "all", "format": {"decimals": 2}}})
    assert got["steps"][0]["chart"]["look"]["colors"] == {"paid": "c2"}
    yml = yaml.safe_load((Path(proj["path"]) / "analyses" / a["id"] / "analysis.yaml").read_text(encoding="utf-8"))
    assert yml["steps"][0]["chart"]["look"]["format"] == {"decimals": 2}
    # старый файл: sort произвольной строкой читается как query и не ломает открытие
    path = Path(proj["path"]) / "analyses" / a["id"] / "analysis.yaml"
    old = path.read_text(encoding="utf-8").replace("sort: label", "sort: desc")
    path.write_text(old, encoding="utf-8")
    svc.op("project.trust", {"project": proj["path"]})  # файл правили снаружи: доверие выдаётся заново
    assert svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]["chart"]["sort"] == "query"
    save(BAR)


def test_tile_view_replaces_the_chart_text_tiles_stay_out_of_state_refresh_and_copies(env):
    svc, proj, a, steps = env
    dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Вид плиток"})
    own = {"type": "line", "x": "status", "y": ["s"], "look": {"yMin": "100", "labels": "last"}}
    tiles = [tile(1, steps[0], a["id"], view=own), tile(2, steps[2], a["id"]),
             {"id": "h", "kind": "title", "stepId": "", "analysisId": "", "title": "Раздел", "text": "Продажи", "at": {"x": 0, "y": 8, "w": 12, "h": 1}, "params": {}, "ignores": []},
             {"id": "tx", "kind": "text", "stepId": "", "analysisId": "", "title": "Заметка", "text": "Это **текст человека**.\n\n- пункт", "at": {"x": 0, "y": 9, "w": 12, "h": 2}, "params": {}, "ignores": []}]
    saved = svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": tiles})
    t1, t2, h, tx = saved["tiles"]
    assert t1["view"]["look"]["yMin"] == "100" and t1["chart"]["type"] == "line" and t1["chart"]["look"]["labels"] == "last"
    assert "view" not in t2 and t2["chart"] == {"type": "number", "y": ["n"]}  # без своего вида — как в анализе
    for t, kind in ((h, "title"), (tx, "text")):
        assert t["kind"] == kind and t["stepId"] == "" and t["analysisId"] == "" and t["result"] is None and t["state"] == "clean" and t["stale"] is False and t["preview"] == []
    assert tx["text"].startswith("Это **текст") and "error" not in tx
    assert saved["state"] == "not_checked" or saved["state"] == "clean"
    got = refresh(svc, proj, dash["id"])
    assert got["tiles"][2]["result"] is None and got["tiles"][3]["state"] == "clean"
    assert got["state"] == "clean"  # текст человека состояние дашборда не меняет
    exp = direct_rows("select count(*) from public.orders")[0][0]
    assert got["tiles"][1]["preview"] in ([[exp]], [[str(exp)]])
    # копия и «используется»: текстовые плитки копируются, анализов не называют
    cp = svc.op("dashboard.copy", {"project": proj["path"], "dashboard": dash["id"]})
    assert [t.get("kind", "step") for t in cp["tiles"]] == ["step", "step", "title", "text"] and cp["tiles"][3]["text"] == tx["text"]
    cards = {c["id"]: c for c in svc.call("project.get", {"project": proj["path"]})["analyses"]}
    assert sorted(cards[a["id"]]["dashboards"]) == sorted(["Вид плиток", cp["title"]])
    yml = yaml.safe_load((Path(proj["path"]) / "dashboards" / f"{dash['id']}.yaml").read_text(encoding="utf-8"))
    assert yml["tiles"][2] == {"id": "h", "kind": "title", "title": "Раздел", "text": "Продажи", "at": {"x": 0, "y": 8, "w": 12, "h": 1}}
    # отмена возвращает прежнее
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": tiles[:2]})
    svc.op("edit.undo", {"project": proj["path"]})
    assert [t.get("kind", "step") for t in svc.call("dashboard.get", {"project": proj["path"], "dashboard": dash["id"]})["tiles"]] == ["step", "step", "title", "text"]


@pytest.mark.parametrize("text", ["![x](a.png)", "см. http://example.com", "[x](https://a.b)", "<img src=x>", "<script>1</script>", "[x](javascript:alert(1))", "ftp://h/f", "[x](www.a.b)", "   "])
def test_text_tile_refuses_pictures_external_links_and_empty_text(env, text):
    svc, proj, a, steps = env
    dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Ссылки"})
    with pytest.raises(RpcFailure) as e:
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": [
            {"id": "tx", "kind": "text", "stepId": "", "analysisId": "", "title": "Т", "text": text, "at": {"x": 0, "y": 0, "w": 4, "h": 1}, "params": {}, "ignores": []}]})
    assert e.value.code == "bad_request"


def test_tile_view_with_a_bad_look_is_refused_on_save(env):
    svc, proj, a, steps = env
    dash = svc.op("dashboard.create", {"project": proj["path"], "title": "Плохой вид"})
    for view in ({"type": "bar", "x": "status", "y": ["s"], "look": {"yMin": "3"}}, {"type": "bar", "x": "status", "y": ["s"], "look": {"colors": {"a": "c0"}}}, {"type": "nope", "y": []}):
        with pytest.raises(RpcFailure) as e:
            svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "tiles": [tile(1, steps[0], a["id"], view=view)]})
        assert e.value.code == "bad_request"
