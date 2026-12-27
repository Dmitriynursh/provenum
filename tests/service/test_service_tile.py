"""0.5.0: плитка собирается прямо на дашборде, страницы дашборда, служебный анализ."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from svc_client import RpcFailure, Service
from test_service_files import spec, write_csv

from analyst.service import tile_svc

ROWS = [["2025-01-05", "Север", "Чай", "100"], ["2025-01-20", "Юг", "Кофе", "250"], ["2025-02-03", "Север", "Кофе", "300"], ["2025-02-11", "Юг", "Чай", "50"],
        ["2025-03-01", "Север", "Чай", "40"], ["2025-03-31", "Восток", "Кофе", "60"]]  # март полный: период по умолчанию его берёт


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


@pytest.fixture
def proj(svc, tmp_path):
    path = svc.op("project.create", {"name": "Плитки", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})["path"]
    f = write_csv(tmp_path / "sales.csv", [";".join(r) for r in ROWS], header="day;region;product;amount")
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=120)
    svc.op("file.import", {"project": path, **spec(insp, "sales")}, timeout=300)
    job = svc.op("dashboard.options", {"project": path, "source": "local", "table": "sales"})["job"]
    assert "error" not in svc.job(job, 300)
    return path


def pick(**over):
    return {"source": "local", "table": "sales", "date": "day", "grain": None, "measures": [{"column": "amount", "agg": "sum"}], "dims": [], **over}


def dash_of(svc, proj):
    return svc.op("dashboard.create", {"project": proj, "title": "Продажи"})["id"]


def tile(svc, proj, did, **p):
    r = svc.op("dashboard.tile", {"project": proj, "dashboard": did, **p}, timeout=120)
    return r, next(t for t in r["dashboard"]["tiles"] if t["id"] == r["tile"])


def calc(svc, proj, did, tid):
    assert "error" not in svc.job(svc.op("dashboard.refresh", {"project": proj, "dashboard": did, "tiles": [tid]})["job"], 300)
    d = svc.call("dashboard.get", {"project": proj, "dashboard": did})
    return next(t for t in d["tiles"] if t["id"] == tid)


def test_tile_is_built_and_changed_without_analysis_and_model(svc, proj):
    did = dash_of(svc, proj)
    r, t = tile(svc, proj, did, pick=pick())
    assert r["type"] == "number" and t["pick"]["measures"] == [{"column": "amount", "agg": "sum"}] and t["ownSql"]
    assert [p["type"] for p in r["dashboard"]["params"]] == ["date_range"] and t["params"] == {"period": "period"}  # период появился сам
    t = calc(svc, proj, did, t["id"])
    assert t["state"] == "clean" and [float(x[0]) for x in t["preview"]] == [800.0]
    # разбивка меняется: вид подбирается заново, об этом сказано
    r, t = tile(svc, proj, did, tile=t["id"], pick=pick(dims=["region"]))
    assert r["type"] == "bar" and r["note"]["from"] == "number" and r["note"]["why"] == "hasSplit"
    t = calc(svc, proj, did, t["id"])
    assert {x[0]: float(x[1]) for x in t["preview"]} == {"Север": 440.0, "Юг": 300.0, "Восток": 60.0} and t["chart"]["other"]
    r, t = tile(svc, proj, did, tile=t["id"], pick=pick(grain="month"))
    assert r["type"] == "line" and "по времени" in t["title"]
    t = calc(svc, proj, did, t["id"])
    assert [float(x[1]) for x in t["preview"]] == [350.0, 350.0, 100.0] and t["state"] == "clean"
    assert len(r["dashboard"]["tiles"]) == 1
    cards = svc.call("project.open", {"path": proj})["analyses"]
    assert len(cards) == 1 and cards[0]["forDashboard"] == did  # один служебный анализ с одним шагом
    assert len(svc.call("analysis.get", {"project": proj, "analysis": cards[0]["id"]})["steps"]) == 1


def test_type_only_change_keeps_number_and_reasons_are_given(svc, proj):
    did = dash_of(svc, proj)
    _, t = tile(svc, proj, did, pick=pick(dims=["region"]))
    calc(svc, proj, did, t["id"])
    r, t = tile(svc, proj, did, tile=t["id"], type="pie")
    assert r["calc"] is False and t["chart"]["type"] == "pie" and t["result"] and not t["stale"]
    assert t["kinds"]["line"] == "needsDate" and t["kinds"]["number"] == "hasSplit" and t["kinds"]["pie"] is None
    with pytest.raises(RpcFailure):
        tile(svc, proj, did, tile=t["id"], type="line")
    r, t = tile(svc, proj, did, tile=t["id"], pick=pick(dims=["region"], measures=[{"column": "amount", "agg": "avg"}]))
    assert t["kinds"]["pie"] == "notAdditive" and r["type"] == "bar" and r["note"] == {"from": "pie", "to": "bar", "why": "notAdditive"}  # среднее в целое не складывается


def test_look_survives_and_title_given_by_person_stays(svc, proj):
    did = dash_of(svc, proj)
    r, t = tile(svc, proj, did, pick=pick(dims=["region"]), title="Моё название")
    calc(svc, proj, did, t["id"])
    view = {**t["chart"], "look": {"colors": {"Юг": "c3"}, "format": {"decimals": 1}, "labels": "all"}}
    keep = {k: t[k] for k in ("id", "stepId", "analysisId", "title", "at", "params", "ignores")}
    svc.op("dashboard.save", {"project": proj, "dashboard": did, "tiles": [{**keep, "view": view}]})
    _, t = tile(svc, proj, did, tile=t["id"], pick=pick(dims=["product"]))
    assert t["title"] == "Моё название" and t["chart"]["look"] == {"format": {"decimals": 1}, "labels": "all"}  # цвета прежнего разреза ушли, формат остался


def test_two_dims_two_measures_distinct_and_bad_choices(svc, proj):
    did = dash_of(svc, proj)
    r, t = tile(svc, proj, did, pick=pick(dims=["region", "product"]))
    assert r["type"] == "pivot" and t["chart"]["rows"] == ["region"] and t["chart"]["cols"] == ["product"]
    r, t = tile(svc, proj, did, tile=t["id"], type="stacked")
    assert t["chart"]["series"] == "product"
    r, t = tile(svc, proj, did, pick=pick(grain="month", dims=["region"]))
    assert r["type"] == "line" and t["chart"]["series"] == "region"
    r, t = tile(svc, proj, did, pick=pick(dims=["region"], measures=[{"column": "amount", "agg": "sum"}, {"column": "product", "agg": "distinct"}]), type="combo")
    t = calc(svc, proj, did, t["id"])
    assert r["type"] == "combo" and {x[0]: int(x[2]) for x in t["preview"]} == {"Север": 2, "Юг": 2, "Восток": 1}
    for bad in (pick(dims=["нет"]), pick(measures=[]), pick(measures=[{"column": "region", "agg": "sum"}]), pick(date=None, grain="month"),
                pick(measures=[{"column": "amount", "agg": "sum"}] * 2), pick(dims=["region", "region"])):
        with pytest.raises(RpcFailure):
            tile(svc, proj, did, pick=bad)


def test_hand_edited_sql_unties_buttons_and_copy_gets_own_step(svc, proj):
    did = dash_of(svc, proj)
    _, t = tile(svc, proj, did, pick=pick(dims=["region"]))
    keep = {k: t[k] for k in ("id", "stepId", "analysisId", "title", "at", "params", "ignores")}
    svc.op("dashboard.save", {"project": proj, "dashboard": did, "tiles": [keep, {**keep, "id": "copy", "at": {"x": 6, "y": 0, "w": 6, "h": 4}}]})
    r, c = tile(svc, proj, did, tile="copy", pick=pick(dims=["product"]))
    first = next(x for x in r["dashboard"]["tiles"] if x["id"] == t["id"])
    assert c["stepId"] != first["stepId"] and first["pick"]["dims"] == ["region"]  # правка копии не меняет оригинал
    r, c = tile(svc, proj, did, tile="copy", sql="SELECT region, count(*) AS n FROM sales GROUP BY 1")
    assert "pick" not in c and "kinds" not in c and c["ownSql"]
    assert calc(svc, proj, did, "copy")["result"]["rows"] == 3
    r, c = tile(svc, proj, did, tile="copy", pick=pick())  # собрать кнопками заново можно
    assert c["pick"]["dims"] == [] and r["type"] == "number"
    r, s = tile(svc, proj, did, sql="SELECT sum(amount) AS total FROM sales WHERE day >= {{period.start}} AND day < {{period.end}}", source="local")
    assert s["params"] == {"period": "period"} and calc(svc, proj, did, s["id"])["result"]["rows"] == 1


def test_tile_from_other_analysis_is_not_rewritten(svc, proj):
    did = dash_of(svc, proj)
    a = svc.op("analysis.create", {"project": proj, "title": "Работа"})["id"]
    a = svc.op("step.save", {"project": proj, "analysis": a, "step": {"kind": "sql", "title": "Итог", "source": "local", "sql": "SELECT count(*) AS n FROM sales"}})
    s = a["steps"][0]
    base = {"id": "t1", "stepId": s["id"], "analysisId": a["id"], "title": "Итог", "at": {"x": 0, "y": 0, "w": 3, "h": 2}, "params": {}, "ignores": []}
    d = svc.op("dashboard.save", {"project": proj, "dashboard": did, "tiles": [base]})
    assert "ownSql" not in d["tiles"][0]
    with pytest.raises(RpcFailure):
        tile(svc, proj, did, tile="t1", sql="SELECT 1 AS n")
    _, t = tile(svc, proj, did, tile="t1", pick=pick())  # собрать на её месте другую можно: чужой шаг цел
    assert t["analysisId"] != a["id"]
    assert svc.call("analysis.get", {"project": proj, "analysis": a["id"]})["steps"][0]["sql"].startswith("SELECT count(*)")


def test_one_undo_and_delete_takes_service_analysis(svc, proj):
    did = dash_of(svc, proj)
    tile(svc, proj, did, pick=pick())
    p = svc.op("edit.undo", {"project": proj})
    assert p["analyses"] == [] and svc.call("dashboard.get", {"project": proj, "dashboard": did})["tiles"] == []
    tile(svc, proj, did, pick=pick())
    p = svc.op("dashboard.delete", {"project": proj, "dashboard": did})
    assert p["analyses"] == [] and p["dashboards"] == []
    p = svc.op("edit.undo", {"project": proj})
    assert len(p["dashboards"]) == 1 and len(p["analyses"]) == 1


def test_pages(svc, proj, tmp_path):
    did = dash_of(svc, proj)
    d = svc.call("dashboard.get", {"project": proj, "dashboard": did})
    assert d["pages"] == [] and d["layout"] == 1  # дашборд без страниц — одна страница
    _, t = tile(svc, proj, did, pick=pick(dims=["region"]))
    assert "page" not in t
    d = svc.op("dashboard.save", {"project": proj, "dashboard": did, "pages": [{"id": "p1", "title": "Обзор"}, {"id": "p2", "title": "Детали"}]})
    assert d["tiles"][0]["page"] == "p1"  # прежние плитки на первой странице
    r, t2 = tile(svc, proj, did, pick=pick(), page="p2")
    assert t2["page"] == "p2" and t2["at"] == {"x": 0, "y": 0, "w": 3, "h": 2}
    keep = [{k: x[k] for k in ("id", "stepId", "analysisId", "title", "at", "params", "ignores")} for x in r["dashboard"]["tiles"]]
    d = svc.op("dashboard.save", {"project": proj, "dashboard": did, "tiles": keep})  # окно без страниц не переносит плитки
    assert [x["page"] for x in d["tiles"]] == ["p1", "p2"]
    d = svc.op("dashboard.save", {"project": proj, "dashboard": did, "pages": [{"id": "p2", "title": "Детали"}, {"id": "p1", "title": "Обзор"}], "layout": 2})
    assert d["layout"] == 2 and [x["title"] for x in d["pages"]] == ["Детали", "Обзор"]
    for x in d["tiles"]:
        calc(svc, proj, did, x["id"])
    out = tmp_path / "out.html"
    svc.op("export.create", {"project": proj, "what": {"dashboard": did}, "format": "html", "path": str(out), "includeHidden": False})
    html = out.read_text(encoding="utf-8")
    assert html.index('class="page">Детали') < html.index('class="page">Обзор')
    svc.op("export.create", {"project": proj, "what": {"dashboard": did}, "format": "xlsx", "path": str(tmp_path / "o.xlsx"), "includeHidden": False})
    for bad in ([{"id": "a", "title": " "}], [{"id": "a", "title": "x"}, {"id": "a", "title": "y"}]):
        with pytest.raises(RpcFailure):
            svc.op("dashboard.save", {"project": proj, "dashboard": did, "pages": bad})
    c = svc.op("dashboard.copy", {"project": proj, "dashboard": did})
    assert [x["title"] for x in c["pages"]] == ["Детали", "Обзор"] and "own" not in yaml.safe_load((Path(proj) / "dashboards" / f"{c['id']}.yaml").read_text(encoding="utf-8"))


def test_kinds_with_units_never_mix_them():
    p = {"grain": None, "dims": [], "unit": "currency", "measures": [{"column": "amount", "agg": "sum"}]}
    k = tile_svc.kinds(p)
    assert k["number"] == "units" and k["pie"] == "units" and k["table"] is None and tile_svc.auto_type(p) == "table"
    k = tile_svc.kinds({**p, "grain": "month", "dims": ["region"]})
    assert [t for t, why in k.items() if why is None] == ["table"]
    for grain in (None, "month"):
        for dims in ([], ["a"], ["a", "b"]):
            for unit in (None, "currency"):
                for n in (1, 2, 3):
                    q = {"grain": grain, "dims": dims, "unit": unit, "measures": [{"column": "x", "agg": "sum"}] * n}
                    ctype = tile_svc.auto_type(q)
                    for t in [t for t, why in tile_svc.kinds(q).items() if why is None]:
                        tile_svc.look.check_chart(tile_svc.chart_for(q, t, ["v1", "v2", "v3"][:n], "Период"))
                    assert tile_svc.kinds(q)[ctype] is None
