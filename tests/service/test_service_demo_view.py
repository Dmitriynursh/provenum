"""Учебный проект «Прокат» для нового вида: числа сверху, разрезы, анализ «Почему просел июнь» с текстом из ссылок на результаты."""

from __future__ import annotations

import json
import os

import pytest
from svc_client import Service

pytestmark = pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    svc = Service(tmp_path_factory.mktemp("demo"))
    first = svc.op("project.demo", timeout=120)
    svc.job(first["job"], 300)
    yield svc, first["path"]
    svc.close()


def analysis(svc, path, title):
    cards = svc.call("project.get", {"project": path})["analyses"]
    return svc.call("analysis.get", {"project": path, "analysis": next(c["id"] for c in cards if c["title"] == title)})


def test_the_old_analysis_and_numbers_for_the_window_checks_are_kept(demo):
    svc, path = demo
    a = analysis(svc, path, "Прокат: первый анализ")
    total = next(s for s in a["steps"] if s["title"] == "Всего за период")
    page = svc.call("result.page", {"project": path, "ref": total["result"]["ref"], "offset": 0, "limit": 1})
    assert [str(x) for x in page["rows"][0]] == ["2490", "240184"] or (page["rows"][0][0] == 2490 and str(page["rows"][0][1]).startswith("240184"))
    assert {"Выручка по станциям", "Поездки без повторов"} <= {s["title"] for s in a["steps"]}


def test_june_text_numbers_are_links_to_results_and_the_text_is_true_for_the_data(demo):
    svc, path = demo
    a = analysis(svc, path, "Почему просел июнь")
    text = a["steps"][0]
    assert text["kind"] == "text" and not any(ch.isdigit() for ch in text["text"].replace("{{", "").replace("}}", ""))  # цифр в тексте нет: только ссылки
    refs = text["refs"]
    assert set(refs) == {"may", "june", "drop", "pct", "station", "change"} and all(r["display"] for r in refs.values())
    digits = lambda s: int("".join(ch for ch in s if ch.isdigit()))  # noqa: E731
    may, june, drop = digits(refs["may"]["display"]), digits(refs["june"]["display"]), digits(refs["drop"]["display"])
    assert june < may and may - june == drop  # «просел» верно: июнь ниже мая, разница сходится
    assert refs["station"]["display"] == "Набережная" and refs["change"]["display"].startswith("-")
    # те же числа, что у шага с разрезом по станциям
    change = next(s for s in a["steps"] if s["title"] == "Июнь к маю по станциям")
    page = svc.call("result.page", {"project": path, "ref": change["result"]["ref"], "offset": 0, "limit": 20})
    assert sum(float(str(r[3])) for r in page["rows"]) == -drop
    assert text["state"] == "warning" and text["stale"] is False  # повторы остаются открытым вопросом: число с оговоркой


def test_answering_the_repeats_question_makes_the_text_and_numbers_visibly_stale_and_the_list_not_clean(demo):
    svc, path = demo
    q = next(q for q in svc.call("knowledge.list", {"project": path})["questions"] if any(o["id"] == "dedupe" for o in q["options"]))
    before = svc.call("project.get", {"project": path})
    assert all(c["headline"] for c in before["analyses"] + before["dashboards"]) and all(c["headline"]["state"] != "clean" for c in before["analyses"])
    svc.op("knowledge.answer", {"project": path, "question": q["id"], "option": "dedupe"})
    after = svc.call("project.get", {"project": path})
    a = analysis(svc, path, "Почему просел июнь")
    assert a["steps"][0]["stale"] is True and a["steps"][0]["staleReason"] == "knowledge"
    assert all(c["stale"] for c in after["analyses"]) and all(c["headline"]["state"] not in ("clean", "accepted") for c in after["analyses"] + after["dashboards"])
    svc.op("knowledge.unanswer", {"project": path, "question": q["id"]})
    assert analysis(svc, path, "Почему просел июнь")["steps"][0]["stale"] is False


def test_demo_columns_have_human_names_in_the_project_language_and_every_fitting_step_has_a_chart(demo):
    svc, path = demo
    a = analysis(svc, path, "Прокат: первый анализ")
    names = {c["name"] for s in a["steps"] if s["kind"] == "sql" for c in s["result"]["columns"]}
    assert {"Месяц", "Выручка", "Станция", "Поездки"} <= names and not names & {"revenue", "rides", "station_name", "month", "per_ride"}
    by = {s["title"]: s for s in a["steps"] if s["kind"] == "sql"}
    assert by["Поездки и выручка по месяцам"]["chart"]["type"] == "line" and by["Выручка по станциям"]["chart"]["type"] == "bar"
    assert all(by[t]["chart"]["type"] == "number" for t in ("Выручка", "Поездки", "Средний чек", "Средняя поездка, мин", "Выручка без повторов"))
    d = svc.call("dashboard.get", {"project": path, "dashboard": "demo"})
    assert "Всего за период" not in [t["title"] for t in d["tiles"]] and len({t["title"] for t in d["tiles"]}) == len(d["tiles"])  # без повторов
    by_title = {t["title"]: t for t in d["tiles"]}
    assert by_title["Средний чек"]["preview"] == [[96.46]] and by_title["Средняя поездка, мин"]["preview"] == [[33.82]]  # округление в запросе до двух знаков


def test_dashboard_has_numbers_on_top_and_the_headline_is_revenue_with_a_weekly_spark(demo):
    svc, path = demo
    d = svc.call("dashboard.get", {"project": path, "dashboard": "demo"})
    top = d["tiles"][:4]
    assert [t["title"] for t in top] == ["Выручка", "Поездки", "Средний чек", "Средняя поездка, мин"] and all(t["chart"]["type"] == "number" for t in top)
    assert all(t["at"]["y"] == 0 for t in top)
    heat = next(t for t in d["tiles"] if t["chart"]["type"] == "heat")
    assert heat["chart"] == {"type": "heat", "x": "Месяц", "series": "Станция", "y": ["Выручка"]}
    h = next(c for c in svc.call("project.get", {"project": path})["dashboards"])["headline"]
    assert h["label"] == "Выручка" and h["display"] == "240 184" and 2 <= len(h["spark"]) <= 24


def test_the_english_demo_has_english_texts_and_the_same_numbers(tmp_path):
    svc = Service(tmp_path)
    try:
        svc.op("app.settings", {"language": "en"})
        first = svc.op("project.demo", timeout=120)
        svc.job(first["job"], 300)
        a = analysis(svc, first["path"], "Why June fell")
        text = a["steps"][0]
        assert text["text"].startswith("In June revenue was {{june}}, and in May {{may}}: lower by {{drop}}") and text["refs"]["station"]["display"] == "Embankment"
        titles = {c["title"] for c in svc.call("project.get", {"project": first["path"]})["analyses"]}
        assert titles == {"Why June fell", "Rentals: first analysis"}
        # английский проект английский целиком: станции, таблицы, колонки, листы
        tables = svc.call("source.tables", {"project": first["path"]})
        assert {t["name"] for t in tables} == {"stations", "rentals", "repairs"} and "Embankment" in json.dumps(svc.call("dashboard.get", {"project": first["path"], "dashboard": "demo"}), ensure_ascii=False)
        d = svc.call("dashboard.get", {"project": first["path"], "dashboard": "demo"})
        assert [c["name"] for t in d["tiles"] if t["result"] for c in t["result"]["columns"]] and all(
            not any("\u0400" <= ch <= "\u04ff" for ch in c["name"]) for t in d["tiles"] if t["result"] for c in t["result"]["columns"])
        assert not any("\u0400" <= ch <= "\u04ff" for t in d["tiles"] for ch in t["title"])
    finally:
        svc.close()


@pytest.mark.parametrize("level", [1, 2, 3])
def test_source_preview_on_the_demo_files_gives_real_text_on_every_level(demo, level):
    svc, path = demo
    sources = svc.call("project.get", {"project": path})["sources"]
    rentals = next(s for s in sources if s["name"] == "Прокат")
    prev = svc.call("source.preview", {"project": path, "source": rentals["id"], "level": level})
    schema = prev["schema"]
    assert schema.startswith("## Источник") and "Диалект: DuckDB" in schema and "main.rentals" in schema and "main.stations" in schema  # таблицы файлов вместе
    assert f"Уровень отправки: {level}" in schema
    if level == 1:
        assert prev["result"] is None and "строк около" not in schema  # ни одного значения: ни итогов, ни числа строк
    else:
        head = json.loads(prev["result"].splitlines()[0])
        assert head["ok"] is True and "Station" not in prev["result"]
        assert ("preview" in prev["result"]) == (level == 3 or head.get("shape") == "aggregate") and prev["result"].count("\n") >= 2
