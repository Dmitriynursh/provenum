"""Шаг 8: дашборд (параметры, плитки, обновление) и выгрузка HTML и Excel."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest
import yaml
from pg_support import all_tables, direct_rows, pg_cfg, pg_info
from svc_client import RpcFailure, Service

PERIOD = {"name": "period", "type": "date_range", "value": {"start": "2024-11-01", "end": "2024-12-01"}}
SQL_COUNT = "SELECT count(*) AS n FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}}"
SQL_PLAIN = "SELECT count(*) AS n FROM public.customers"
SQL_EVIL = "SELECT '=HYPERLINK(\"http://x\")' AS f, '<script>alert(1)</script>' AS h, 5 AS n"


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


@pytest.fixture
def env(svc, tmp_path):
    info = pg_info()
    proj = svc.op("project.create", {"name": "Дашборд", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Анализ"})
    svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [PERIOD]})
    for title, sql in (("Заказы", SQL_COUNT), ("Клиенты", SQL_PLAIN), ("Опасное", SQL_EVIL)):
        svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": title, "sql": sql}})
    got = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})
    return proj, a, got["steps"]


def tiles_of(steps, aid):
    return [{"id": f"t{i}", "stepId": s["id"], "analysisId": aid, "title": s["title"], "at": {"x": (i % 2) * 6, "y": (i // 2) * 4, "w": 6, "h": 4}, "params": {}, "ignores": []}
            for i, s in enumerate(steps, 1)]


def refresh(svc, proj, did):
    job = svc.op("dashboard.refresh", {"project": proj["path"], "dashboard": did})["job"]
    done = svc.job(job, 300)
    assert "error" not in done, done
    return svc.call("dashboard.get", {"project": proj["path"], "dashboard": did})


def test_dashboard_lifecycle_params_ignores_refresh_and_events(svc, env):
    proj, a, steps = env
    d = svc.op("dashboard.create", {"project": proj["path"], "title": "Продажи"})
    assert d["tiles"] == [] and d["state"] == "clean" and d["refreshedAt"] is None
    saved = svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [PERIOD], "tiles": tiles_of(steps[:2], a["id"])})
    t1, t2 = saved["tiles"]
    assert t1["params"] == {"period": "period"} and t1["ignores"] == []  # привязка по имени; период действует
    assert t2["params"] == {} and t2["ignores"] == ["period"]  # у плитки без параметров это написано
    assert t1["result"] is None and t1["stale"] is False and t1["state"] == "not_checked" and t1["preview"] == []
    doc = yaml.safe_load((Path(proj["path"]) / "dashboards" / f"{d['id']}.yaml").read_text(encoding="utf-8"))
    assert doc["format"] == 1 and doc["params"]["period"]["type"] == "date_range" and doc["tiles"][0]["step"] == steps[0]["id"]
    n0 = len(svc.events)
    got = refresh(svc, proj, d["id"])
    changed = [e for e in svc.events[n0:] if e["type"] == "dashboard.changed"]
    assert len(changed) >= 2  # после каждой плитки
    exp = direct_rows("select count(*) from public.orders where order_date >= '2024-11-01' and order_date < '2024-12-01'")[0][0]
    assert got["tiles"][0]["preview"] == [[exp]] or got["tiles"][0]["preview"] == [[str(exp)]]
    assert got["tiles"][0]["stale"] is False and re.match(r"\d{4}-\d\d-\d\dT.*Z$", got["refreshedAt"])
    # смена периода на дашборде не трогает анализ, а плитки с этим параметром становятся устаревшими
    other = {**PERIOD, "value": {"start": "2024-10-01", "end": "2024-11-01"}}
    after = svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [other]})
    assert after["tiles"][0]["stale"] is True and after["tiles"][1]["stale"] is False
    again = refresh(svc, proj, d["id"])
    exp2 = direct_rows("select count(*) from public.orders where order_date >= '2024-10-01' and order_date < '2024-11-01'")[0][0]
    assert again["tiles"][0]["preview"] in ([[exp2]], [[str(exp2)]]) and again["tiles"][0]["stale"] is False
    an_step = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]
    assert an_step["result"] is None  # результат шага в анализе не менялся: плитка считается отдельно
    # паспорт числа плитки
    ref = again["tiles"][0]["result"]["ref"]
    assert svc.call("result.passport", {"project": proj["path"], "ref": ref, "column": "n", "row": 0})["sql"]
    card = svc.call("project.get", {"project": proj["path"]})["dashboards"]
    assert card[0]["id"] == d["id"] and card[0]["refreshedAt"]
    # правила сохранения
    for bad_tiles in ([{**tiles_of(steps[:1], a["id"])[0], "at": {"x": 0, "y": 0, "w": 0, "h": 1}}],
                      [{**tiles_of(steps[:1], a["id"])[0], "params": {"period": "нет"}}],
                      tiles_of(steps[:1], a["id"]) * 2):
        with pytest.raises(RpcFailure) as e:
            svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "tiles": bad_tiles})
        assert e.value.code in ("bad_request", "bad_param")
    left = svc.op("dashboard.delete", {"project": proj["path"], "dashboard": d["id"]})
    assert left["dashboards"] == []
    with pytest.raises(RpcFailure) as e:
        svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})
    assert e.value.code == "not_found"


def test_one_failing_tile_does_not_hide_the_others(svc, env):
    proj, a, steps = env
    bad = svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Битый", "sql": "SELECT * FROM public.no_such_table"}})
    steps = bad["steps"]
    d = svc.op("dashboard.create", {"project": proj["path"], "title": "Смесь"})
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "tiles": tiles_of([steps[1], steps[-1]], a["id"])})
    got = refresh(svc, proj, d["id"])
    ok, broken = got["tiles"]
    assert ok["result"] is not None and ok["state"] != "blocked"
    assert broken["state"] == "blocked" and broken["error"]["code"] and broken["result"] is None
    assert got["state"] == "blocked"


def test_export_preview_html_and_excel_with_hidden_columns_and_formula_safety(svc, env, tmp_path):
    proj, a, steps = env
    d = svc.op("dashboard.create", {"project": proj["path"], "title": "Отчёт"})
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [PERIOD], "tiles": tiles_of(steps, a["id"])})
    refresh(svc, proj, d["id"])
    src = svc.call("project.get", {"project": proj["path"]})["sources"][0]
    svc.op("source.update", {"project": proj["path"], "source": src["id"], "hidden": ["public.customers.name"]})
    # скрытая колонка есть в чистом запросе клиентов
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"id": steps[1]["id"], "kind": "sql", "sql": "SELECT customer_id, name FROM public.customers ORDER BY customer_id LIMIT 5"}})
    refresh(svc, proj, d["id"])
    what = {"dashboard": d["id"]}
    pv = svc.call("export.preview", {"project": proj["path"], "what": what, "format": "html"})
    assert pv["files"][0].endswith(".html") and len(pv["tables"]) == 3 and any("name" in h for h in pv["hiddenColumns"])
    assert all("name" not in t["columns"] for t in pv["tables"] if t["title"] == "Клиенты")
    states = [w for w in pv["warnings"] if w.startswith("«Заказы»")]
    assert states and all(len(w.split(": ", 1)[1]) > 25 for w in states), pv["warnings"]  # причина, а не слово состояния
    # HTML
    names = direct_rows("select name from public.customers order by customer_id limit 5")
    out = tmp_path / "out" / "r.html"
    out.parent.mkdir()
    r = svc.op("export.create", {"project": proj["path"], "what": what, "format": "html", "path": str(out), "includeHidden": False})
    assert r["path"] == str(out)
    text = out.read_text(encoding="utf-8")
    assert "<script" not in text.lower().replace("&lt;script", "") and "&lt;script&gt;alert(1)" in text
    assert "http://" not in re.sub(r"http://x", "", text.replace("http://www.w3.org/2000/svg", "")).replace("&quot;http", "")
    assert re.search(r"<b>(Не проверено|Предупреждение|Верить нельзя)\.</b> [^<]{20,}", text)
    assert all(n[0] not in text for n in names) and "Откуда числа" in text and "Данные в базе до" in text
    # включение скрытых — отдельное согласие
    out2 = tmp_path / "out" / "r2.html"
    svc.op("export.create", {"project": proj["path"], "what": what, "format": "html", "path": str(out2), "includeHidden": True})
    assert names[0][0] in out2.read_text(encoding="utf-8")
    # Excel
    from openpyxl import load_workbook

    xl = tmp_path / "out" / "r.xlsx"
    svc.op("export.create", {"project": proj["path"], "what": what, "format": "xlsx", "path": str(xl), "includeHidden": False})
    wb = load_workbook(io.BytesIO(xl.read_bytes()))
    assert "Откуда числа" in wb.sheetnames and len(wb.sheetnames) == 4
    evil = next(wb[n] for n in wb.sheetnames if n.startswith("Опасное"))
    f, h, n = (c.value for c in evil[2][:3])
    assert f.startswith("=HYPERLINK") and evil["A2"].data_type == "s"  # текст, а не формула
    assert n == 5 and isinstance(n, int)
    assert h == "<script>alert(1)</script>"
    orders = next(wb[n] for n in wb.sheetnames if n.startswith("Заказы"))
    assert len(str(orders.cell(row=2, column=3).value)) > 25 and orders.cell(row=1, column=3).value == "Состояние"
    cust = next(wb[n] for n in wb.sheetnames if n.startswith("Клиенты"))
    assert [c.value for c in cust[1]][:1] == ["customer_id"] and "name" not in [c.value for c in cust[1]]
    # плохие пути
    for bad in (str(tmp_path / "out" / "r.txt"), str(tmp_path / "нет" / "r.html")):
        with pytest.raises(RpcFailure) as e:
            svc.op("export.create", {"project": proj["path"], "what": what, "format": "html", "path": bad, "includeHidden": False})
        assert e.value.code == "bad_path"


def test_export_an_analysis_and_warn_about_unrun_steps(svc, env, tmp_path):
    proj, a, steps = env
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"], "step": steps[1]["id"]})["job"], 120)
    pv = svc.call("export.preview", {"project": proj["path"], "what": {"analysis": a["id"]}, "format": "xlsx"})
    assert len(pv["tables"]) == 1 and any("не запускали" in w for w in pv["warnings"]) and pv["files"][0].endswith(".xlsx")
    with pytest.raises(RpcFailure) as e:
        svc.call("export.preview", {"project": proj["path"], "what": {}, "format": "html"})
    assert e.value.code == "bad_request"


A_SQL = "SELECT count(*) AS n FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}}"
B_SQL = "SELECT n * 2 AS twice FROM orders WHERE {{period.start}} < {{period.end}}"


def chain_env(svc, tmp_path):
    info = pg_info()
    proj = svc.op("project.create", {"name": "Цепочка", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Цепочка"})
    svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [PERIOD]})
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Orders", "source": "база", "sql": A_SQL}})
    got = svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Doubled", "source": "local", "sql": B_SQL}})
    d = svc.op("dashboard.create", {"project": proj["path"], "title": "Цепочка"})
    return proj, a, got["steps"], d


def count_between(start, end):
    return direct_rows(f"select count(*) from public.orders where order_date >= '{start}' and order_date < '{end}'")[0][0]


def test_tile_chain_uses_dashboard_params_for_every_step_and_is_stale_on_any_change(svc, tmp_path):
    proj, a, steps, d = chain_env(svc, tmp_path)
    tile = [{"id": "t1", "stepId": steps[1]["id"], "analysisId": a["id"], "title": "Удвоено", "at": {"x": 0, "y": 0, "w": 6, "h": 4}, "params": {}, "ignores": []},
            {"id": "t2", "stepId": steps[0]["id"], "analysisId": a["id"], "title": "Заказы", "at": {"x": 6, "y": 0, "w": 6, "h": 4}, "params": {}, "ignores": []}]
    saved = svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [PERIOD], "tiles": tile})
    assert saved["tiles"][0]["params"] == {"period": "period"} and saved["tiles"][0]["ignores"] == []
    got = refresh(svc, proj, d["id"])
    assert [int(float(str(got["tiles"][0]["preview"][0][0]))), int(float(str(got["tiles"][1]["preview"][0][0])))] == [2 * count_between("2024-11-01", "2024-12-01"), count_between("2024-11-01", "2024-12-01")]
    # период сменили: плитки устарели, после обновления обе цепочки считаются с новым периодом
    other = {**PERIOD, "value": {"start": "2024-10-01", "end": "2024-11-01"}}
    after = svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [other]})
    assert after["tiles"][0]["stale"] is True and after["tiles"][1]["stale"] is True
    again = refresh(svc, proj, d["id"])
    oct_ = count_between("2024-10-01", "2024-11-01")
    assert int(float(str(again["tiles"][0]["preview"][0][0]))) == 2 * oct_ and int(float(str(again["tiles"][1]["preview"][0][0]))) == oct_
    assert again["tiles"][0]["stale"] is False
    an_steps = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]
    assert all(s["result"] is None for s in an_steps)  # шаги анализа не тронуты
    # правка шага А делает плитку Б устаревшей
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"id": steps[0]["id"], "kind": "sql", "sql": A_SQL + " AND 1 = 1"}})
    assert svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})["tiles"][0]["stale"] is True
    # неисправный А: плитка Б «запрет» с причиной, плитка А тоже
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"id": steps[0]["id"], "kind": "sql", "sql": "SELECT * FROM public.no_such_table WHERE {{period.start}} < {{period.end}}"}})
    broken = refresh(svc, proj, d["id"])
    assert broken["tiles"][0]["state"] == "blocked" and broken["tiles"][0]["error"]["code"] and broken["state"] == "blocked"
    pv = svc.call("export.preview", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "html"})
    assert any(w.startswith("«Удвоено»") and "Orders" in w for w in pv["warnings"]), pv["warnings"]


def test_a_blocked_or_stale_step_is_visible_on_the_step_that_reads_it(svc, tmp_path):
    proj, a, steps, d = chain_env(svc, tmp_path)
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"], "step": steps[1]["id"]})["job"], 240)
    ok = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]
    assert ok[1]["stale"] is False and ok[1]["findings"][0]["id"] != "dep"
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"id": steps[0]["id"], "kind": "sql", "sql": "SELECT * FROM public.no_such_table WHERE {{period.start}} < {{period.end}}"}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"], "step": steps[0]["id"]})["job"], 120)
    got = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]
    assert got[0]["state"] == "blocked" and got[1]["stale"] is True and got[1]["state"] == "blocked"
    assert got[1]["findings"][0]["id"] == "dep" and "Orders" in got[1]["findings"][0]["message"]


def test_one_number_has_one_state_and_reason_everywhere(svc, tmp_path):
    proj, a, steps, d = chain_env(svc, tmp_path)
    tile = {"id": "t1", "stepId": steps[1]["id"], "analysisId": a["id"], "title": "Удвоено", "at": {"x": 0, "y": 0, "w": 6, "h": 4}, "params": {}, "ignores": []}
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [PERIOD], "tiles": [tile]})
    dash = refresh(svc, proj, d["id"])
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"], "step": steps[1]["id"]})["job"], 300)
    step_b = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][1]
    t = dash["tiles"][0]
    p_tile = svc.call("result.passport", {"project": proj["path"], "ref": t["result"]["ref"], "column": "twice", "row": 0})
    p_step = svc.call("result.passport", {"project": proj["path"], "ref": step_b["result"]["ref"], "column": "twice", "row": 0})
    assert t["state"] == p_tile["state"] == p_step["state"] == step_b["state"]
    assert p_tile["verdict"] == p_step["verdict"]
    if t["state"] != "clean":
        assert p_tile["verdict"].startswith("Шаг «Orders»") or "Orders" in p_tile["verdict"]
        pv = svc.call("export.preview", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "html"})
        assert any(p_tile["verdict"] in w for w in pv["warnings"]), (p_tile["verdict"], pv["warnings"])
        pa = svc.call("export.preview", {"project": proj["path"], "what": {"analysis": a["id"]}, "format": "html"})
        assert any(p_step["verdict"] in w for w in pa["warnings"]), (p_step["verdict"], pa["warnings"])
    # шаг А «принят человеком»: у плитки, паспорта и шага одно и то же
    finds = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]["findings"]
    warn = [f for f in finds if f["result"] == "warning"]
    if warn:
        svc.op("check.accept", {"project": proj["path"], "analysis": a["id"], "step": steps[0]["id"], "check": warn[0]["id"], "reason": "так и надо"})
        dash2 = svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})["tiles"][0]
        p2 = svc.call("result.passport", {"project": proj["path"], "ref": dash2["result"]["ref"], "column": "twice", "row": 0})
        assert dash2["state"] == p2["state"]


def _force_blocked(root: Path, aid: str, name: str | None = None, sid: str | None = None, key: str | None = None) -> None:
    """Подмена находки в записанном результате: запрет «сложены разные валюты»."""
    import json

    runs = root / ".local" / "runs" / aid
    for f in runs.glob("*.json"):
        if f.name == "index.json" or (sid and f.stem != sid) or (key and f.stem != key):
            continue
        run = json.loads(f.read_text(encoding="utf-8"))
        if run.get("findings"):
            run["findings"][0] = {**run["findings"][0], "result": "blocked", "message": "Сложены суммы в трёх валютах (KZT, USD, EUR) без пересчёта. Остальное.", "fix": "Отберите одну валюту"}
            f.write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")


def test_a_ban_survives_staleness_and_is_the_same_in_every_place(svc, tmp_path):
    import json

    from openpyxl import load_workbook

    proj, a, steps, d = chain_env(svc, tmp_path)
    root = Path(proj["path"])
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [PERIOD], "tiles": [
        {"id": "t1", "stepId": steps[1]["id"], "analysisId": a["id"], "title": "Удвоено", "at": {"x": 0, "y": 0, "w": 6, "h": 4}, "params": {}, "ignores": []}]})
    refresh(svc, proj, d["id"])
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"], "step": steps[1]["id"]})["job"], 300)
    # запрет у шага А (в плитке и в анализе)
    for f in (root / ".local" / "runs" / "_dash").glob("c_*.json"):
        run = json.loads(f.read_text(encoding="utf-8"))
        if "chain" not in run and run.get("sql", "").startswith("SELECT count"):
            run["findings"][0] = {**run["findings"][0], "result": "blocked", "message": "Сложены суммы в трёх валютах (KZT, USD, EUR) без пересчёта. Остальное.", "fix": "x"}
            f.write_text(json.dumps(run, ensure_ascii=False), encoding="utf-8")
    _force_blocked(root, a["id"], sid=steps[0]["id"])
    # период и пояс сменились, пересчёта нет
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [{**PERIOD, "value": {"start": "2024-10-01", "end": "2024-11-01"}}]})
    svc.op("project.timezone", {"project": proj["path"], "timezone": "Europe/Moscow"})
    tile = svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})["tiles"][0]
    step_b = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][1]
    assert tile["stale"] is True and step_b["stale"] is True
    assert tile["state"] == "blocked" and step_b["state"] == "blocked"
    p_tile = svc.call("result.passport", {"project": proj["path"], "ref": tile["result"]["ref"], "column": "twice", "row": 0})
    p_step = svc.call("result.passport", {"project": proj["path"], "ref": step_b["result"]["ref"], "column": "twice", "row": 0})
    assert p_tile["state"] == p_step["state"] == "blocked" and "валютах" in p_tile["verdict"] and p_tile["verdict"] == p_step["verdict"]
    out = tmp_path / "o"
    out.mkdir()
    for what, tag in (({"dashboard": d["id"]}, "d"), ({"analysis": a["id"]}, "a")):
        svc.op("export.create", {"project": proj["path"], "what": what, "format": "html", "path": str(out / f"{tag}.html"), "includeHidden": False})
        html = (out / f"{tag}.html").read_text(encoding="utf-8")
        assert "Верить нельзя" in html and "валютах" in html
        svc.op("export.create", {"project": proj["path"], "what": what, "format": "xlsx", "path": str(out / f"{tag}.xlsx"), "includeHidden": False})
        wb = load_workbook(out / f"{tag}.xlsx")
        src = wb["Откуда числа"]
        rows = [[c.value for c in r] for r in src.iter_rows(min_row=2)]
        assert any(r[2] == "Верить нельзя" and "валютах" in str(r[3]) for r in rows if r[1] in ("Удвоено", "Doubled")), rows


GOOD = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" role="img"><title>График</title><g fill="none" stroke="#4a7bd0" stroke-width="2">'
        '<polyline points="0,40 50,10 100,30"/></g><text x="2" y="48" font-size="8" style="fill:#333">Янв</text>'
        '<defs><linearGradient id="g1"><stop offset="0" stop-color="#fff"/></linearGradient></defs><rect width="10" height="10" fill="url(#g1)"/></svg>')
EVIL = {
    "script": '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
    "foreign": '<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div>x</div></foreignObject></svg>',
    "onload": '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect width="1" height="1"/></svg>',
    "onclick": '<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1" onclick="x()"/></svg>',
    "href": '<svg xmlns="http://www.w3.org/2000/svg"><a href="http://evil"><rect width="1" height="1"/></a></svg>',
    "xlink": '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><use xlink:href="http://e/x.svg#a"/></svg>',
    "image": '<svg xmlns="http://www.w3.org/2000/svg"><image href="data:image/png;base64,AAAA"/></svg>',
    "styleurl": '<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1" style="fill:url(http://evil/x)"/></svg>',
    "styleimport": '<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1" style="background:url(#a)"/></svg>',
    "fillurl": '<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1" fill="url(http://evil/p)"/></svg>',
    "styletag": '<svg xmlns="http://www.w3.org/2000/svg"><style>@import url(http://evil/x.css);</style></svg>',
    "entity": '<!DOCTYPE svg [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]><svg xmlns="http://www.w3.org/2000/svg"><text>&b;</text></svg>',
    "external": '<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///c:/windows/win.ini">]><svg xmlns="http://www.w3.org/2000/svg"><text>&x;</text></svg>',
    "namespace": '<svg xmlns="http://www.w3.org/2000/svg"><x:script xmlns:x="http://www.w3.org/1999/xhtml">1</x:script></svg>',
    "notsvg": "<html><body>x</body></html>",
    "broken": "<svg><rect",
    "huge": '<svg xmlns="http://www.w3.org/2000/svg"><text>' + "a" * (2 * 1024 * 1024 + 10) + "</text></svg>",
}


def test_svg_sanitizer_accepts_a_plain_chart_and_rejects_every_dangerous_form():
    from analyst.service import svgsafe

    out = svgsafe.sanitize(GOOD)
    assert "<polyline" in out and "script" not in out and "href" not in out
    for name, svg in EVIL.items():
        with pytest.raises(svgsafe.Rejected):
            svgsafe.sanitize(svg)
        assert name


def test_export_embeds_only_safe_charts_and_logs_the_rest(svc, env, tmp_path):
    proj, a, steps = env
    d = svc.op("dashboard.create", {"project": proj["path"], "title": "Графики"})
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [PERIOD], "tiles": tiles_of(steps[:2], a["id"])})
    refresh(svc, proj, d["id"])
    out = tmp_path / "g"
    out.mkdir()
    charts = [{"id": "t1", "svg": GOOD}, {"id": "t2", "svg": EVIL["script"]}, {"id": "нет", "svg": GOOD}]
    svc.op("export.create", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "html", "path": str(out / "r.html"), "includeHidden": False, "charts": charts})
    html = (out / "r.html").read_text(encoding="utf-8")
    assert html.count("<polyline") == 1 and "alert(1)" not in html and "<script" not in html.lower()
    assert "<table>" in html.split("Клиенты")[1]  # у плитки без графика — таблица
    err = svc.stderr()
    assert "export chart 't2' rejected" in err and "export chart 'нет' rejected" in err and "alert" not in err
    for bad_name, bad in EVIL.items():
        svc.op("export.create", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "html", "path": str(out / f"{bad_name}.html"),
                                 "includeHidden": False, "charts": [{"id": "t1", "svg": bad}]})
        text = (out / f"{bad_name}.html").read_text(encoding="utf-8")
        assert "<script" not in text.lower() and "foreignObject" not in text and "onload" not in text and "evil" not in text and "win.ini" not in text, bad_name
        assert "<table>" in text


def test_html_for_a_person_local_dates_titles_period_source_and_print_rules(svc, tmp_path):
    import re as _re

    proj, a, steps, d = chain_env(svc, tmp_path)
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [PERIOD], "tiles": [
        {"id": "t1", "stepId": steps[1]["id"], "analysisId": a["id"], "title": "Удвоено", "at": {"x": 0, "y": 0, "w": 6, "h": 4}, "params": {}, "ignores": []}]})
    refresh(svc, proj, d["id"])
    out = tmp_path / "h.html"
    svc.op("export.create", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "html", "path": str(out), "includeHidden": False})
    html = out.read_text(encoding="utf-8")
    assert _re.search(r"Выгружено: \d\d\.\d\d\.\d{4} \d\d:\d\d \(Asia/Almaty\)", html)
    assert "Период: с 01.11.2024 по 30.11.2024" in html and "конец не входит" not in html  # человек видит последний день включительно
    assert "Файлы и расчёты проекта" in html and ">local<" not in html and "Посчитано" in html
    assert not _re.search(r"20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z", html)
    assert "period.start = 01.11.2024" in html and "period.end = 01.12.2024 (следующий день после периода)" in html  # настоящее значение и пометка
    assert "@media print" in html and "details::details-content" in html
    assert "orders" not in _re.sub(r"<pre>.*?</pre>", "", html, flags=_re.S) or "«Orders»" in html  # в причинах название шага, а не имя таблицы
    assert (Path(__import__("analyst.service.exports", fromlist=["x"]).__file__).parent / "templates" / "report.html").is_file()


def test_python_copy_failure_is_one_clear_sentence_without_internals(svc, tmp_path, monkeypatch):
    import asyncio

    from analyst.contracts import AnalystError, ErrorCode
    from analyst.service import analyses as an
    from analyst.service.errors import ServiceError

    class Bad:
        async def start(self):
            err = AnalystError(ErrorCode.CONNECTION, "Command ['python', '-m', 'venv', 'C:\\\\Users\\\\x\\\\runtime'] TimeoutExpired", "")
            err.detail = "runtime_build"
            raise err

    with pytest.raises(ServiceError) as e:
        asyncio.run(an.start_local(Bad()))
    msg = e.value.message + (e.value.hint or "")
    assert e.value.code == "local_unavailable" and "TimeoutExpired" not in msg and "Users" not in msg and "Command" not in msg and msg.endswith(".")
    assert e.value.hint


def test_sum_over_a_count_step_is_clean_with_step_knowledge(svc, tmp_path):
    info = pg_info()
    proj = svc.op("project.create", {"name": "Шаги", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Шаги"})
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Заказы по статусам", "source": "база",
                                                                              "sql": "SELECT status, count(*) AS n FROM public.orders GROUP BY status"}})
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Всего", "source": "local", "sql": "SELECT sum(n) AS total FROM zakazy_po_statusam"}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"], "step": "s2"})["job"], 300)
    got = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][1]
    by_id = {f["id"]: f for f in got["findings"]}
    assert by_id["Ч-09"]["result"] == "clean" and by_id["Ч-10"]["result"] == "clean", {k: v["result"] for k, v in by_id.items()}
    pas = svc.call("result.passport", {"project": proj["path"], "ref": got["result"]["ref"], "column": "total", "row": 0})
    assert "zakazy_po_statusam" in pas["sql"]  # в тексте запроса техническое имя на месте
    assert "zakazy_po_statusam" not in json.dumps({k: v for k, v in pas.items() if k not in ("sql", "tables")}, ensure_ascii=False)  # в словах для человека его нет
    assert pas["state"] == "clean"  # таблица шага-источника изучилась при запуске, поэтому проверен и он


def test_column_props_use_the_checks_function_only():
    from analyst.service.analyses import column_props

    assert column_props(None, "SELECT 1") == {}  # знаний нет, догадок нет
    got = column_props(type("K", (), {"tables": lambda self: (), "facts": lambda self, t=None: (), "search": lambda self, *a: ()})(),
                       "SELECT date_trunc('month', d) AS m, count(*) AS n FROM public.t GROUP BY 1")
    assert got.get("m", {}).get("dateStep") == "month" and "dateStep" not in got.get("n", {})


def test_param_name_is_latin_label_is_for_people(svc, tmp_path):
    proj, a, steps, d = chain_env(svc, tmp_path)
    for bad in ("период", "1p", "p-1", "a b"):
        with pytest.raises(RpcFailure) as e:
            svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [{**PERIOD, "name": bad}]})
        assert e.value.code == "bad_param" and "подпись" in (e.value.data.get("hint") or "") and "латинские" in e.value.data["message"]
    got = svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [{**PERIOD, "label": "Период отчёта"}]})
    assert got["params"][0]["label"] == "Период отчёта" and got["params"][0]["name"] == "period"
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [{**PERIOD, "label": "Период отчёта"}], "tiles": [
        {"id": "t1", "stepId": steps[0]["id"], "analysisId": a["id"], "title": "Заказы", "at": {"x": 0, "y": 0, "w": 6, "h": 4}, "params": {}, "ignores": []}]})
    assert svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})["params"][0]["label"] == "Период отчёта"
    refresh(svc, proj, d["id"])
    out = tmp_path / "l.html"
    svc.op("export.create", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "html", "path": str(out), "includeHidden": False})
    assert "Период: Период отчёта: с 01.11.2024 по 30.11.2024" in out.read_text(encoding="utf-8")


TIME_QUERIES = {
    "now": "SELECT now() AS t",
    "trunc": "SELECT date_trunc('month', now()) AS t",
    "infinity": "SELECT 'infinity'::timestamptz AS t, 1 AS n",
    "fixed": "SELECT '2025-01-01 00:00:00+00'::timestamptz AS t, 'x' AS s",
}


def test_timestamptz_opens_in_the_run_timezone_page_search_html_excel(svc, tmp_path):
    from openpyxl import load_workbook

    info = pg_info()
    proj = svc.op("project.create", {"name": "Время", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Время"})
    for title, sql in TIME_QUERIES.items():
        svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": title, "sql": sql}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    steps = {s["title"]: s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]}
    assert all(s["result"] for s in steps.values()), {k: v.get("error") for k, v in steps.items()}

    def page(title, **kw):
        return svc.call("result.page", {"project": proj["path"], "ref": steps[title]["result"]["ref"], "offset": 0, "limit": 5, **kw})

    assert page("fixed")["rows"][0][0] == "2025-01-01T05:00:00+05:00"  # Алматы UTC+5, со смещением
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+05:00", page("now")["rows"][0][0])
    assert page("trunc")["rows"][0][0].endswith("+05:00")
    assert page("infinity")["rows"][0][0] == "infinity"
    # поиск идёт по тому, что видит человек (местное время), а не по UTC
    assert page("fixed", filter="05:00")["total"] == 1 and page("fixed", filter="T05")["total"] == 0 or page("fixed", filter="01.01.2025 05:00")["total"] == 1
    assert page("fixed", filter="01.01.2025 05:00")["total"] == 1 and page("fixed", filter="00:00:00+00")["total"] == 0
    assert page("fixed", sort={"column": "t", "desc": True})["total"] == 1
    # смена пояса проекта не переписывает посчитанное: пояс берётся из записи запуска
    svc.op("project.timezone", {"project": proj["path"], "timezone": "Europe/Moscow"})
    assert page("fixed")["rows"][0][0] == "2025-01-01T05:00:00+05:00"
    pas = svc.call("result.passport", {"project": proj["path"], "ref": steps["fixed"]["result"]["ref"], "column": "t", "row": 0})
    assert pas["value"] == "2025-01-01T05:00:00+05:00"
    out = tmp_path / "t"
    out.mkdir()
    what = {"analysis": a["id"]}
    svc.op("export.create", {"project": proj["path"], "what": what, "format": "html", "path": str(out / "t.html"), "includeHidden": False})
    html = (out / "t.html").read_text(encoding="utf-8")
    assert "01.01.2025 05:00" in html and "infinity" in html
    svc.op("export.create", {"project": proj["path"], "what": what, "format": "xlsx", "path": str(out / "t.xlsx"), "includeHidden": False})
    wb = load_workbook(out / "t.xlsx")
    from datetime import datetime as _dt

    sheet = next(wb[n] for n in wb.sheetnames if n.startswith("fixed"))
    assert sheet["A2"].value == _dt(2025, 1, 1, 5, 0)  # местное время, не UTC
    src = wb["Откуда числа"]
    head = [c.value for c in src[1]]
    assert "Пояс времени в таблице" in head and any(r[head.index("Пояс времени в таблице")] == "Asia/Almaty" for r in src.iter_rows(min_row=2, values_only=True))


KIND_QUERIES = {
    "interval": "SELECT interval '32 days' AS v",
    "intarr": "SELECT ARRAY[1,2,NULL]::int[] AS v",
    "money": "SELECT 5.5::money AS v",
    "nan": "SELECT 'NaN'::float8 AS v",
    "inf": "SELECT 'Infinity'::float8 AS v",
    "nan_numeric": "SELECT 'NaN'::numeric AS v",
    "d9999": "SELECT '9999-12-31'::date AS v",
    "day": "SELECT '2024-01-01'::date AS v",
    "bc": "SELECT '0044-03-15 BC'::date AS v",
    "old": "SELECT '1850-05-01'::date AS v",
    "stamp": "SELECT '2025-01-01 00:00:00+00'::timestamptz AS v",
    "formula": "SELECT '=1+1' AS v",
    "big": "SELECT 12345678901234567::bigint AS v",
    "sixteen": "SELECT 1234567890123456::bigint AS v",
    "longnum": "SELECT 123456789012345678.123456::numeric AS v",
    "plain": "SELECT 42::int AS v",
}


def test_column_kinds_page_html_and_excel(svc, tmp_path):
    from openpyxl import load_workbook

    info = pg_info()
    proj = svc.op("project.create", {"name": "Виды", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Виды"})
    for title, sql in KIND_QUERIES.items():
        svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": title, "sql": sql}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    steps = {s["title"]: s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]}

    def cell(title):
        r = steps[title]["result"]
        pg = svc.call("result.page", {"project": proj["path"], "ref": r["ref"], "offset": 0, "limit": 1})
        return r["columns"][0]["type"], pg["rows"][0][0]

    assert cell("interval") == ("other", "32 дн.")
    assert cell("intarr") == ("other", "[1, 2, пусто]")
    assert cell("money") == ("other", "$5.50")  # деньги числом не считаются: «$» остаётся в значении
    assert cell("nan") == ("other", "не число") and cell("inf") == ("other", "бесконечность") and cell("nan_numeric") == ("other", "не число")
    assert cell("d9999") == ("date", "9999-12-31")  # настоящая дата остаётся датой, а не словом
    assert steps["bc"]["result"] is None and steps["bc"]["error"]["code"] == "bad_sql" and "ValueError" not in json.dumps(steps["bc"]["error"], ensure_ascii=False)
    out = tmp_path / "k"
    out.mkdir()
    try:
        svc.op("export.create", {"project": proj["path"], "what": {"analysis": a["id"]}, "format": "html", "path": str(out / "k.html"), "includeHidden": False})
    except RpcFailure as exc:
        pytest.fail(f"{exc}: {svc.stderr()[-600:]}")
    html = (out / "k.html").read_text(encoding="utf-8")
    assert "01.01.2024" in html and "2024-01-01" not in html.split("<table>")[1] and "не число" in html and "32 дн." in html
    svc.op("export.create", {"project": proj["path"], "what": {"analysis": a["id"]}, "format": "xlsx", "path": str(out / "k.xlsx"), "includeHidden": False})
    wb = load_workbook(out / "k.xlsx")

    def book(title):
        c = wb[next(n for n in wb.sheetnames if n.startswith(title))]["A2"]
        return c.value, c.data_type

    from datetime import datetime as _dt

    # каждое значение в книге совпадает с окном (текст — ровно как в окне, число — тем же числом, время — местным)
    d = book("d9999")[0]
    assert d.date().isoformat() == cell("d9999")[1] == "9999-12-31"  # настоящая дата остаётся датой в книге
    for title in ("nan", "inf", "nan_numeric", "interval", "intarr", "money", "old", "formula", "big", "longnum"):
        shown = cell(title)[1]
        value, kind = book(title)
        assert str(value) == str(shown), (title, value, shown)
        if title in ("nan", "inf", "nan_numeric", "interval", "intarr", "money", "old", "formula", "big", "longnum"):
            assert kind == "s", (title, kind)  # текст, а не число и не формула
    assert book("sixteen") == ("1234567890123456", "s") and cell("sixteen")[1] == 1234567890123456  # 16 цифр Excel хранит с потерей: текстом
    assert book("plain") == (42, "n") and cell("plain")[1] == 42
    assert book("stamp")[0] == _dt(2025, 1, 1, 5, 0) and cell("stamp")[1] == "2025-01-01T05:00:00+05:00"  # то же мгновение, местное время
    assert not any(c.value is None for n in ("nan", "inf", "nan_numeric") for c in wb[next(x for x in wb.sheetnames if x.startswith(n))]["A"][1:2])


def test_thirty_steps_stay_fast(svc, tmp_path):
    import time

    proj, a, steps, d = chain_env(svc, tmp_path)
    for i in range(30):
        svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": f"Шаг {i}", "source": "база", "sql": f"SELECT count(*) AS n FROM public.orders WHERE order_id > {i}"}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 600)
    t = time.perf_counter()
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"id": "s5", "kind": "sql", "sql": "SELECT count(*) AS n FROM public.orders WHERE order_id > 999"}})
    saved = time.perf_counter() - t
    t = time.perf_counter()
    svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})
    got = time.perf_counter() - t
    assert saved < 1.5 and got < 1.0, (saved, got)  # цель 0,3 с; запас на нагруженную машину


def test_passport_has_reading_and_a_foreign_offset_literal_is_warned(svc, tmp_path):
    import asyncio
    import uuid

    import asyncpg

    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    name = "prv_tz_" + uuid.uuid4().hex[:8]
    adm = info["admin"]

    async def setup_db():
        root = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database="postgres")
        try:
            await root.execute(f'create database "{name}"')
        finally:
            await root.close()
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database=name)
        try:
            await c.execute("create table events (event_id int primary key, happened_at timestamptz not null)")
            await c.execute("insert into events select g, timestamptz '2026-03-01 00:00:00+05' + g * interval '7 hours' from generate_series(1, 20) g")
            await c.execute(f'grant select on all tables in schema public to "{info["reader"]["user"]}"')
        finally:
            await c.close()

    async def drop_db():
        root = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database="postgres")
        try:
            await root.execute(f'drop database if exists "{name}" with (force)')
        finally:
            await root.close()

    asyncio.run(setup_db())
    try:
        proj = svc.op("project.create", {"name": "Смещение", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
        svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info, database=name), "password": info["reader"]["password"],
                                  "tables": [], "trustExtensions": [], "acceptWarnings": True})
        svc.job(svc.op("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база")})["job"], 300)
        a = svc.op("analysis.create", {"project": proj["path"], "title": "Смещение"})
        sql = "SELECT count(*) AS n FROM public.events WHERE happened_at >= '2026-03-01 00:00:00{off}'"
        for title, off in (("чужое", "+03"), ("своё", "+05")):
            svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": title, "sql": sql.format(off=off)}})
        svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
        st = {s["title"]: s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]}
        f15 = {k: next(f for f in v["findings"] if f["id"] == "Ч-15")["result"] for k, v in st.items()}
        assert f15["чужое"] == "warning" and f15["своё"] != "warning", f15
        pas = svc.call("result.passport", {"project": proj["path"], "ref": st["своё"]["result"]["ref"], "column": "n", "row": 0})
        assert "reading" in pas and (pas["reading"] is None or isinstance(pas["reading"], str))
    finally:
        asyncio.run(drop_db())


def test_language_switch_changes_words_without_recalculation(svc, tmp_path):
    info = pg_info()
    proj = svc.op("project.create", {"name": "Язык", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Язык"})
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "bc", "sql": "SELECT '0044-03-15 BC'::date AS v"}})
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "interval", "sql": "SELECT interval '1 month 2 days' AS v, 'NaN'::float8 AS f"}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)

    def view():
        return {s["title"]: s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]}

    ru = view()
    assert ru["bc"]["error"]["code"] == "bad_sql" and "не умеет читать" in ru["bc"]["error"]["message"]
    page = svc.call("result.page", {"project": proj["path"], "ref": ru["interval"]["result"]["ref"], "offset": 0, "limit": 1})
    assert page["rows"][0] == ["1 мес. 2 дн.", "не число"]  # месяц не превращается в 30 дней
    svc.op("app.settings", {"language": "en"})
    en = view()
    assert en["bc"]["error"]["code"] == "bad_sql" and "cannot read" in en["bc"]["error"]["message"] and "не умеет" not in json.dumps(en["bc"]["error"], ensure_ascii=False)
    page = svc.call("result.page", {"project": proj["path"], "ref": en["interval"]["result"]["ref"], "offset": 0, "limit": 1})
    assert page["rows"][0] == ["1 mo 2 d", "not a number"]
    with pytest.raises(RpcFailure) as e:
        svc.call("analysis.get", {"project": proj["path"], "analysis": "no-such"})
    assert e.value.data["message"] == "There is no such analysis."
    out = tmp_path / "en.html"
    svc.op("export.create", {"project": proj["path"], "what": {"analysis": a["id"]}, "format": "html", "path": str(out), "includeHidden": False})
    html = out.read_text(encoding="utf-8")
    assert "Exported:" in html and "Where the numbers come from" in html and "Выгружено" not in html
    svc.op("app.settings", {"language": "ru"})
    with pytest.raises(RpcFailure) as e:
        svc.call("analysis.get", {"project": proj["path"], "analysis": "no-such"})
    assert e.value.data["message"] == "Такого анализа нет."


def test_twenty_concurrent_pages_of_two_timestamptz_results_do_not_mix(svc, tmp_path):
    info = pg_info()
    proj = svc.op("project.create", {"name": "Параллель", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Параллель"})
    for title, year in (("первый", 2021), ("второй", 2023)):
        svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {
            "kind": "sql", "title": title,
            "sql": f"SELECT timestamptz '{year}-01-01 00:00:00+00' + g * interval '1 hour' AS t, g AS n FROM generate_series(1, 200) g"}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    st = {s["title"]: s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]}
    ids = []
    for i in range(20):
        title = "первый" if i % 2 == 0 else "второй"
        ids.append((title, svc.send("result.page", {"project": proj["path"], "ref": st[title]["result"]["ref"], "offset": (i % 5) * 10, "limit": 10})))
    for title, mid in ids:
        msg = svc.wait(mid, 60)
        assert "error" not in msg, msg
        rows = msg["result"]["rows"]
        from datetime import datetime as _dt, timedelta, timezone as _tz

        year = 2021 if title == "первый" else 2023
        for stamp, n in rows:  # у каждого результата свои значения: час n от начала года, пояс Алматы в то время (+06:00)
            want = (_dt(year, 1, 1, tzinfo=_tz.utc) + timedelta(hours=int(n))).astimezone(_tz(timedelta(hours=6)))
            assert stamp == want.isoformat(), (title, stamp, want.isoformat())


def test_period_for_people_is_inclusive_and_a_one_day_period_is_allowed(svc, tmp_path):
    proj, a, steps, d = chain_env(svc, tmp_path)
    one = {**PERIOD, "value": {"start": "2024-11-05", "end": "2024-11-06"}}
    got = svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [one]})
    assert got["params"][0]["value"] == {"start": "2024-11-05", "end": "2024-11-06"}  # граница в договоре прежняя: конец не входит
    for bad in ({"start": "2024-11-05", "end": "2024-11-05"}, {"start": "2024-11-05", "end": "2024-11-01"}):
        with pytest.raises(RpcFailure) as e:
            svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [{**PERIOD, "value": bad}]})
        assert e.value.code == "bad_param" and "последний день раньше начала" in e.value.data["message"] and "конец" not in e.value.data["message"]
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [one], "tiles": [
        {"id": "t1", "stepId": steps[0]["id"], "analysisId": a["id"], "title": "Заказы", "at": {"x": 0, "y": 0, "w": 6, "h": 4}, "params": {}, "ignores": []}]})
    refresh(svc, proj, d["id"])
    out = tmp_path / "one.html"
    svc.op("export.create", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "html", "path": str(out), "includeHidden": False})
    assert "с 05.11.2024 по 05.11.2024" in out.read_text(encoding="utf-8")
