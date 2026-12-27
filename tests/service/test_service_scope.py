"""0.3.0, раздел 2 в службе: выбранные таблицы ограничивают ход, граница спрашивает человека, источник один, ответ «состав данных» доходит до окна."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest
from svc_client import RpcFailure, Service
from test_service_providers import Stub, configure

pytestmark = pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")

DECLINE = ("ok", json.dumps({"declined": "тест: данных нет"}, ensure_ascii=False), 1000, None)
BONUS_SQL = "SELECT sum(bonus) AS total FROM main.bonus"
CATALOG = ("ok", json.dumps({"catalog_only": True, "blocks": [{"text": "Таблица main.rides: поездки, колонка amount в м3."}], "assumptions": [], "not_done": []}, ensure_ascii=False), 1000, None)


def import_csv(svc, proj, path: Path, name: str) -> None:
    insp = svc.call("file.inspect", {"path": str(path)}, timeout=300)
    spec = {"path": insp["path"], "name": name, "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"],
            "answers": {i["id"]: "thousands" for i in insp["issues"] if i["required"]}}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            spec[k] = insp[k]
    svc.op("file.import", {"project": proj["path"], **spec}, timeout=300)


def make_project(svc, tmp_path):
    proj = svc.op("project.create", {"name": "Выбор", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    rides = tmp_path / "rides.csv"
    rides.write_text("\n".join(["day;station;amount"] + [f"2024-0{1 + i % 6}-{1 + i % 27:02d};{'Север' if i % 2 else 'Юг'};{100 + i % 7}" for i in range(60)]) + "\n", encoding="utf-8")
    bonus = tmp_path / "bonus.csv"
    bonus.write_text("\n".join(["who;bonus"] + [f"p{i};{10 + i % 5}" for i in range(40)]) + "\n", encoding="utf-8")
    import_csv(svc, proj, rides, "rides")
    import_csv(svc, proj, bonus, "bonus")
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Вопросы"})
    return proj, a


def start(svc, proj, a, attach, text="Сколько бонусов?", mode="ask"):
    return svc.op("agent.start", {"project": proj["path"], "analysis": a["id"], "text": text, "mode": mode, "attach": attach})


def finished(svc, turn, timeout=120):
    return svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == turn["id"] and e["turn"]["status"] not in ("running", "waiting"), timeout)["turn"]


def tool_results(root: Path, turn: str) -> list[str]:
    con = sqlite3.connect(str(root / ".local" / "journal.db"))
    try:
        rows = con.execute("select data from records where turn = ? and kind = 'tool.result' order by n", (turn,)).fetchall()
    finally:
        con.close()
    return [json.loads(r[0]).get("content", "") for r in rows]


def rides_ref(source: str = "local") -> dict:
    return {"kind": "table", "id": "main.rides", "source": source}


@pytest.fixture
def env(tmp_path):
    svc = Service(tmp_path)
    stub = Stub("anthropic", [])
    try:
        proj, a = make_project(svc, tmp_path)
        configure(svc, "anthropic", stub.url)
        yield svc, stub, proj, a
    finally:
        stub.close()
        svc.close()


def test_selected_table_is_in_the_task_described_first_and_stored_in_the_turn(env, tmp_path):
    svc, stub, proj, a = env
    stub.plan = [DECLINE]
    turn = start(svc, proj, a, [rides_ref()], text="Что в поездках?")
    assert turn["tables"] == [{"source": "local", "name": "main.rides"}]
    done = finished(svc, turn)
    assert done["tables"] == [{"source": "local", "name": "rides"}]  # имя как в списке выбора
    body = stub.requests[0]["body"]
    assert "[выбранные таблицы]" in body and "station" in body.split("[выбранные таблицы]")[1]  # описание сразу в задании
    conv = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["conversation"]
    assert conv[0]["tables"] == [{"source": "local", "name": "rides"}]  # хранится: разговор показывает выбор


@pytest.mark.parametrize("choice, outcome", [("Только выбранные", "out_of_scope"), ("Разрешить", "ok")])
def test_other_table_asks_the_person_and_refusal_is_a_tool_error(env, choice, outcome):
    svc, stub, proj, a = env
    stub.plan = [("ok", "", 1000, [("query_run", {"sql": BONUS_SQL})]), DECLINE]
    turn = start(svc, proj, a, [rides_ref()])
    waiting = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == turn["id"] and e["turn"]["status"] == "waiting", 60)["turn"]
    q = waiting["question"]
    assert "main.bonus" in q["text"] and [o["label"] for o in q["options"]] == ["Разрешить", "Разрешить любые до конца вопроса", "Только выбранные"]
    svc.op("agent.answer", {"project": proj["path"], "turn": turn["id"], "option": next(o["id"] for o in q["options"] if o["label"] == choice)})
    done = finished(svc, turn)
    assert done["status"] == "declined", done["reason"]
    first = tool_results(Path(proj["path"]), turn["id"])[0]
    assert (('"code":"out_of_scope"' in first.replace(" ", "")) if outcome == "out_of_scope" else first.startswith('{"ok":true')), first[:200]


def test_old_window_table_without_source_is_accepted_when_the_source_is_one(env):
    svc, stub, proj, a = env
    stub.plan = [DECLINE]
    done = finished(svc, start(svc, proj, a, [{"kind": "table", "id": "main.rides"}]))
    assert done["status"] == "declined" and done["tables"][0]["name"] == "rides"


def test_refusals_come_before_any_call_to_the_model(env):
    svc, stub, proj, a = env
    for attach, code in (
        ([{"kind": "table", "id": "main.rides", "source": "nope"}], "bad_request"),  # источника нет
        ([{"kind": "step", "id": "s1", "source": "local"}], "bad_request"),  # source бывает только у таблицы
        ([{"kind": "table", "id": "main.rides", "extra": 1}], "bad_request"),
    ):
        with pytest.raises(RpcFailure) as err:
            start(svc, proj, a, attach)
        assert err.value.code == code
    gone = finished(svc, start(svc, proj, a, [{"kind": "table", "id": "main.nothing", "source": "local"}]))  # такой таблицы нет
    assert gone["status"] == "error" and "main.nothing" in gone["reason"]
    assert stub.requests == []


def test_catalog_answer_reaches_the_window_marked_and_is_not_saved_as_a_step(env):
    svc, stub, proj, a = env
    stub.plan = [("ok", "", 1000, [("source_search", {"query": "rides"})]), CATALOG]
    done = finished(svc, start(svc, proj, a, [], text="Какие данные есть по поездкам?", mode="work"))
    assert done["status"] == "answered", done["reason"]
    assert done["answer"]["catalogOnly"] is True and done["answer"]["refs"] == {} and "main.rides" in done["answer"]["text"]
    assert not [s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"] if s.get("author") == "agent"]
    assert len(stub.requests) == 2


def test_mixed_sources_are_refused_by_the_source_choice():
    from analyst.service import agent_source as src
    from analyst.service.errors import ServiceError

    pdoc = {"sources": [{"id": "pg1", "type": "postgres", "name": "База"}, {"id": "f1", "type": "file", "name": "f", "table": "rides"}]}
    with pytest.raises(ServiceError) as err:
        src.tables_entry(pdoc, [{"kind": "table", "id": "a", "source": "pg1"}, {"kind": "table", "id": "main.rides", "source": "f1"}])
    assert err.value.code == "bad_request"
    with pytest.raises(ServiceError):  # старое окно без источника, а их два
        src.tables_entry(pdoc, [{"kind": "table", "id": "a"}])
    assert src.tables_entry(pdoc, [{"kind": "table", "id": "main.rides", "source": "f1"}, {"kind": "table", "id": "main.x", "source": "local"}])["id"] == "local"
