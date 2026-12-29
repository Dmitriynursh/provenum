"""Данные для нового вида окна: textSize, главное число списков, образец значения файла, предпросмотр отправки модели."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
import yaml
from svc_client import RpcFailure, Service

pytestmark = pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


def import_rides(svc, tmp_path, proj):
    rows = ["day;station;amount"] + [f"2024-{1 + i % 6:02d}-{1 + i % 27:02d};{'Север' if i % 2 else 'Юг'};{100 + i % 7}" for i in range(120)]
    f = tmp_path / "rides.csv"
    f.write_text("\n".join(rows) + "\n", encoding="utf-8")
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    answers = {i["id"]: "thousands" for i in insp["issues"] if i["required"]}
    spec = {"path": insp["path"], "name": "rides", "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"], "answers": answers}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            spec[k] = insp[k]
    return svc.op("file.import", {"project": proj["path"], **spec}, timeout=300)


def build(svc, tmp_path):
    proj = svc.op("project.create", {"name": "Вид", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    src = import_rides(svc, tmp_path, proj)
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Прокат"})
    pp = proj["path"]
    intro = svc.op("step.save", {"project": pp, "analysis": a["id"], "step": {"kind": "text", "title": "Итог", "text": "Всего {{n1}}."}})
    month = svc.op("step.save", {"project": pp, "analysis": a["id"], "step": {
        "kind": "sql", "title": "По месяцам", "source": "local", "chart": {"type": "line", "x": "month", "y": ["revenue"]},
        "sql": "SELECT CAST(date_trunc('month', day) AS DATE) AS month, sum(amount) AS revenue FROM rides GROUP BY 1 ORDER BY 1"}})
    total = svc.op("step.save", {"project": pp, "analysis": a["id"], "step": {
        "kind": "sql", "title": "Всего", "source": "local", "chart": {"type": "number", "y": ["revenue"]}, "sql": "SELECT sum(amount) AS revenue FROM rides"}})
    svc.job(svc.op("step.run", {"project": pp, "analysis": a["id"]})["job"], 300)
    return proj, src, a


def steps_of(svc, proj, a):
    return {s["title"]: s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]}


def put_refs(svc, proj, a, ref):
    """Ссылку в текст кладёт агент; в тесте то же самое делает правка файла анализа, после неё проект снова доверенный."""
    f = Path(proj["path"]) / "analyses" / a["id"] / "analysis.yaml"
    doc = yaml.safe_load(f.read_text(encoding="utf-8"))
    for s in doc["steps"]:
        if s["kind"] == "text":
            s["refs"] = {"n1": {"result": ref, "column": "revenue", "key": {}}}
    f.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
    svc.op("project.trust", {"project": proj["path"]})


def test_text_size_is_stored_validated_and_old_settings_still_read(svc, tmp_path):
    assert svc.call("app.info")["settings"]["textSize"] == "normal"
    assert svc.op("app.settings", {"textSize": "larger"})["textSize"] == "larger"
    assert svc.call("app.info")["settings"]["textSize"] == "larger"
    with pytest.raises(RpcFailure) as e:
        svc.op("app.settings", {"textSize": "huge"})
    assert e.value.code == "bad_request"
    svc.op("app.settings", {"language": "en"})
    assert svc.call("app.info")["settings"] == {"language": "en", "theme": "system", "textSize": "larger", "style": "signal", "followDark": True, "zoom": 100}
    settings = tmp_path / "appdata" / "settings.json"
    path = next(p for p in tmp_path.rglob("settings.json"))
    path.write_text(json.dumps({"language": "ru", "theme": "dark"}), encoding="utf-8")  # настройки прежней версии без поля
    assert svc.call("app.info")["settings"] == {"language": "ru", "theme": "dark", "textSize": "normal", "style": "night", "followDark": False, "zoom": 100}
    del settings


def test_analysis_headline_from_first_text_reference_with_spark_and_the_passport_display(svc, tmp_path):
    proj, _, a = build(svc, tmp_path)
    steps = steps_of(svc, proj, a)
    assert svc.call("project.get", {"project": proj["path"]})["analyses"][0]["headline"]["label"] == "Всего"  # без ссылок: число первого шага вида number
    put_refs(svc, proj, a, steps["Всего"]["result"]["ref"])
    h = svc.call("project.get", {"project": proj["path"]})["analyses"][0]["headline"]
    pas = svc.call("result.passport", {"project": proj["path"], "ref": steps["Всего"]["result"]["ref"], "column": "revenue", "row": 0})
    assert h["display"] == pas["display"] and h["state"] == "clean" and h["label"] == "Всего"
    month = svc.call("result.page", {"project": proj["path"], "ref": steps["По месяцам"]["result"]["ref"], "offset": 0, "limit": 50})
    # та же величина по месяцам, по порядку времени; данные кончаются 27.06, поэтому неполного июня в ряду нет
    assert h["spark"] == [float(r[1]) for r in month["rows"]][:-1] and 2 <= len(h["spark"]) <= 24
    # запрос изменился: число устарело и «чисто» быть не может
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"id": steps["Всего"]["id"], "kind": "sql", "sql": "SELECT sum(amount) AS revenue FROM rides WHERE amount > 0"}})
    stale = svc.call("project.get", {"project": proj["path"]})["analyses"][0]
    assert stale["stale"] is True and stale["headline"]["state"] not in ("clean", "accepted")


def test_headline_is_absent_without_a_number_and_spark_needs_the_same_quantity(svc, tmp_path):
    proj, _, a = build(svc, tmp_path)
    pp = proj["path"]
    steps = steps_of(svc, proj, a)
    # единица или имя другие: ряд не показывается, число остаётся
    svc.op("step.save", {"project": pp, "analysis": a["id"], "step": {"id": steps["По месяцам"]["id"], "kind": "sql", "sql":
          "SELECT CAST(date_trunc('month', day) AS DATE) AS month, count(*) AS rides FROM rides GROUP BY 1 ORDER BY 1"}})
    svc.job(svc.op("step.run", {"project": pp, "analysis": a["id"]})["job"], 300)
    h = svc.call("project.get", {"project": pp})["analyses"][0]["headline"]
    assert h is not None and "spark" not in h
    b = svc.op("analysis.create", {"project": pp, "title": "Без числа"})
    svc.op("step.save", {"project": pp, "analysis": b["id"], "step": {"kind": "sql", "title": "Таблица", "source": "local", "sql": "SELECT station FROM rides"}})
    cards = {c["title"]: c for c in svc.call("project.get", {"project": pp})["analyses"]}
    assert cards["Без числа"]["headline"] is None


def test_dashboard_headline_is_the_first_number_tile_and_list_stays_fast_with_fifty_analyses(svc, tmp_path):
    proj, _, a = build(svc, tmp_path)
    pp = proj["path"]
    steps = steps_of(svc, proj, a)
    d = svc.op("dashboard.create", {"project": pp, "title": "Панель"})
    assert svc.call("project.get", {"project": pp})["dashboards"][0]["headline"] is None
    tiles = [{"id": f"t{i}", "stepId": steps[t]["id"], "analysisId": a["id"], "title": t, "at": {"x": 0, "y": i * 4, "w": 6, "h": 4}, "params": {}, "ignores": []}
             for i, t in enumerate(("По месяцам", "Всего"), 1)]
    svc.op("dashboard.save", {"project": pp, "dashboard": d["id"], "params": [], "tiles": tiles})
    svc.job(svc.op("dashboard.refresh", {"project": pp, "dashboard": d["id"]})["job"], 300)
    h = svc.call("project.get", {"project": pp})["dashboards"][0]["headline"]
    pas = svc.call("result.passport", {"project": pp, "ref": steps["Всего"]["result"]["ref"], "column": "revenue", "row": 0})
    assert h["label"] == "Всего" and h["display"] == pas["display"] and h["state"] == "clean" and len(h["spark"]) >= 2
    for i in range(49):  # 50 анализов: список остаётся быстрым
        x = svc.op("analysis.create", {"project": pp, "title": f"Анализ {i}"})
        svc.op("step.save", {"project": pp, "analysis": x["id"], "step": {"kind": "sql", "title": "Число", "source": "local", "chart": {"type": "number", "y": ["n"]}, "sql": "SELECT count(*) AS n FROM rides"}})
        svc.job(svc.op("step.run", {"project": pp, "analysis": x["id"]})["job"], 300)
    t0 = time.monotonic()
    cards = svc.call("project.get", {"project": pp}, timeout=60)["analyses"]
    spent = time.monotonic() - t0
    assert len(cards) == 50 and all(c["headline"] and c["headline"]["display"] == "120" for c in cards if c["title"].startswith("Анализ"))
    print(f"project.get на 50 анализах: {spent:.2f} с")
    assert spent < 3.0, spent


def test_file_columns_carry_a_short_sample_and_nothing_about_it_is_stored(svc, tmp_path):
    proj = svc.op("project.create", {"name": "Образец", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    long_value = "Очень длинное значение " * 6
    f = tmp_path / "s.csv"
    f.write_text(f"name;note;n\n;{long_value};1\nМарк;;2\n", encoding="utf-8")
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    spec = {"path": insp["path"], "name": "s", "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"],
            "answers": {i["id"]: "thousands" for i in insp["issues"] if i["required"]}}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            spec[k] = insp[k]
    svc.op("file.import", {"project": proj["path"], **spec}, timeout=300)
    cols = {c["name"]: c for c in svc.call("source.tables", {"project": proj["path"]})[0]["columns"]}
    assert cols["name"]["sample"] == "Марк" and cols["n"]["sample"] == "1"  # первое непустое значение
    assert cols["note"]["sample"].endswith("…") and 20 < len(cols["note"]["sample"]) <= 40
    root = Path(proj["path"])
    for p in list((root / "knowledge").rglob("*")) + list((root / "sources").rglob("*")) + [root / "project.yaml"]:
        if p.is_file():
            assert "Очень длинное" not in p.read_text(encoding="utf-8", errors="ignore"), p
    assert "Очень длинное" not in svc.stderr()
    # образец читает один путь (source.tables); ни модель, ни журнал, ни знания его кода не вызывают
    src = Path(__file__).resolve().parents[2] / "src" / "analyst"
    users = [str(p.relative_to(src)) for p in src.rglob("*.py") if "first_values" in p.read_text(encoding="utf-8")]
    assert sorted(users) == [str(Path("service/file_svc.py"))], users
    assert not list(Path(proj["path"]).rglob("journal.db")) or b"\xd0\x9e\xd1\x87\xd0\xb5\xd0\xbd\xd1\x8c" not in next(Path(proj["path"]).rglob("journal.db")).read_bytes()


def test_heat_chart_needs_x_series_and_exactly_one_y_and_exports_as_a_table(svc, tmp_path):
    proj, _, a = build(svc, tmp_path)
    pp = proj["path"]
    sql = "SELECT station, CAST(date_trunc('month', day) AS DATE) AS month, count(*) AS n FROM rides GROUP BY 1, 2"
    for bad in ({"type": "heat", "y": ["n"]}, {"type": "heat", "x": "month", "y": ["n"]}, {"type": "heat", "x": "month", "series": "station", "y": ["n", "n"]}, {"type": "heat", "x": "month", "series": "station", "y": []}):
        with pytest.raises(RpcFailure) as e:
            svc.op("step.save", {"project": pp, "analysis": a["id"], "step": {"kind": "sql", "title": "Тепло", "source": "local", "sql": sql, "chart": bad}})
        assert e.value.code == "bad_request", bad
    ok = {"type": "heat", "x": "month", "series": "station", "y": ["n"]}
    svc.op("step.save", {"project": pp, "analysis": a["id"], "step": {"kind": "sql", "title": "Тепло", "source": "local", "sql": sql, "chart": ok}})
    svc.job(svc.op("step.run", {"project": pp, "analysis": a["id"]})["job"], 300)
    step = steps_of(svc, proj, a)["Тепло"]
    assert step["chart"] == ok
    out = tmp_path / "out"
    out.mkdir()
    svc.op("export.create", {"project": pp, "what": {"analysis": a["id"]}, "format": "html", "path": str(out / "h.html"), "includeHidden": False})
    html = (out / "h.html").read_text(encoding="utf-8")
    assert "Тепло" in html and "<table" in html  # без проверенного рисунка от окна — таблица
    svc.op("export.create", {"project": pp, "what": {"analysis": a["id"]}, "format": "xlsx", "path": str(out / "h.xlsx"), "includeHidden": False})
    from openpyxl import load_workbook

    wb = load_workbook(out / "h.xlsx")
    assert any("Тепло" in name for name in wb.sheetnames)


@pytest.mark.parametrize("state", ["clean", "accepted", "not_checked", "warning", "blocked"])
@pytest.mark.parametrize("stale", [False, True])
@pytest.mark.parametrize("why", ["knowledge", "changed"])
def test_passport_verdict_never_says_checks_passed_next_to_a_stale_or_unchecked_number(state, stale, why):
    from analyst.service import analyses as an
    from analyst.service.i18n import T

    reason = {"clean": "", "accepted": "Принято человеком: …", "not_checked": "Часть проверок не выполнена", "warning": "Есть предупреждение", "blocked": "Запрещено"}[state]
    text = an.passport_verdict(state, stale, why if stale else None, reason)
    assert text
    if stale and state in ("clean", "accepted"):
        assert text in (str(T("s_verdict_stale_knowledge")), str(T("s_verdict_stale_changed"))) and "устарело" in text
        assert (text == str(T("s_verdict_stale_knowledge"))) == (why == "knowledge")
    if state == "clean" and not stale:
        assert text == str(T("s_analyses_027"))  # «Все проверки пройдены» только у свежего чистого числа
    if state in ("not_checked", "warning", "blocked"):
        assert str(T("s_analyses_027")) not in text
    assert (str(T("s_analyses_027")) in text) == (state == "clean" and not stale)


def test_passport_of_a_changed_step_says_so_and_a_fresh_one_says_checks_passed(svc, tmp_path):
    proj, _, a = build(svc, tmp_path)
    pp = proj["path"]
    step = steps_of(svc, proj, a)["Всего"]
    ref = step["result"]["ref"]
    fresh = svc.call("result.passport", {"project": pp, "ref": ref, "column": "revenue", "row": 0})
    assert fresh["state"] == "clean" and fresh["verdict"] == "Все проверки пройдены" and fresh["stale"] is False
    svc.op("step.save", {"project": pp, "analysis": a["id"], "step": {"id": step["id"], "kind": "sql", "sql": "SELECT sum(amount) AS revenue FROM rides WHERE amount > 0"}})
    old = svc.call("result.passport", {"project": pp, "ref": ref, "column": "revenue", "row": 0})
    assert old["stale"] is True and "устарело" in old["verdict"] and "Все проверки пройдены" not in old["verdict"]


def test_spark_drops_only_incomplete_trailing_periods(tmp_path, monkeypatch):
    from datetime import date

    from analyst.service import headline as hl

    weeks = [(date(2024, 7, 15), 1), (date(2024, 7, 22), 2), (date(2024, 7, 29), 3)]
    week, months = {"dateStep": "week"}, [(date(2024, 1, 1), 1), (date(2024, 2, 1), 2)]
    cut = lambda pts, col, until, params=None: (monkeypatch.setattr(hl.ks, "data_until", lambda root: until), hl._complete(tmp_path, pts, col, params or {}))[1]  # noqa: E731, SLF001
    assert cut(weeks, week, "2024-07-29") == weeks[:2]
    assert cut(weeks, week, "2024-08-03") == weeks[:2]  # суббота: воскресенья ещё нет
    assert cut(weeks, week, "2024-08-04") == weeks
    assert cut(weeks, {}, "2024-07-29") == weeks and cut(weeks, week, None) == weeks  # шаг или граница неизвестны: ничего не угадываем
    period = {"period": {"type": "date_range", "value": {"start": "2024-07-01", "end": "2024-08-01"}}}
    assert cut(weeks, week, None, period) == weeks[:2]  # период кончается посреди недели
    assert cut(months, {"dateStep": "month"}, "2024-02-28") == months[:1] and cut(months, {"dateStep": "month"}, "2024-02-29") == months
    assert cut([(date(2023, 12, 1), 1)], {"dateStep": "month"}, "2023-12-31") and not cut([(date(2023, 10, 1), 1)], {"dateStep": "quarter"}, "2023-12-30")


def test_a_year_or_an_identifier_is_not_a_main_number():
    from analyst.service import headline as hl

    assert not any(hl._speaks(c) for c in ("year", "yr", "station_sk", "pad_sk", "id", "god"))  # noqa: SLF001
    assert all(hl._speaks(c) for c in ("amount", "oil_t", "revenue", "yearly_total", "risk", "tasks"))  # noqa: SLF001
