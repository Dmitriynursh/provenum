"""Ответы на вопросы о данных (KnowledgeStore.answer): устаревание шагов и плиток, отмена, заметки, изучение файлов."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from svc_client import RpcFailure, Service

pytestmark = pytest.mark.skipif(os.name != "nt", reason="чтение файлов: Windows")


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


@pytest.fixture
def demo(svc):
    first = svc.op("project.demo", timeout=300)
    assert "error" not in svc.job(first["job"], 600)
    return svc.call("project.get", {"project": first["path"]})


def questions(svc, proj):
    return {q["id"]: q for q in svc.call("knowledge.list", {"project": proj["path"]})["questions"]}


def date_question(svc, proj):
    return next(q for q in questions(svc, proj).values() if any(o["id"] == "date:ride_date" for o in q["options"]))


def steps(svc, proj):
    a = svc.call("analysis.get", {"project": proj["path"], "analysis": proj["analyses"][0]["id"]})
    return {s["title"]: s for s in a["steps"]}


def test_demo_steps_get_real_states_from_learned_knowledge(svc, demo):
    st = steps(svc, demo)
    kinds = {s["state"] for s in st.values() if s["kind"] == "sql"}
    assert kinds != {"not_checked"}, kinds  # знания об учебных таблицах дали настоящие состояния проверок
    assert demo["questions"] >= 1 and demo["notice"] is None
    k = svc.call("knowledge.list", {"project": demo["path"]})
    assert k["facts"] and all(q["options"] and all(o["id"] for o in q["options"]) for q in k["questions"])
    assert any(o.get("freeText") for q in k["questions"] for o in q["options"])


def test_an_answer_makes_steps_and_tiles_stale_until_recalculated_and_can_be_undone(svc, demo):
    proj = demo
    # плитка со своим периодом: другой месяц, посчитан на дашборде
    dash = svc.call("dashboard.get", {"project": proj["path"], "dashboard": proj["dashboards"][0]["id"]})
    other = [{**p, "value": {"start": "2024-05-01", "end": "2024-06-01"}} if p["type"] == "date_range" else p for p in dash["params"]]
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": dash["id"], "params": other})
    svc.job(svc.op("dashboard.refresh", {"project": proj["path"], "dashboard": dash["id"]})["job"], 300)
    before = steps(svc, proj)
    assert all(not s["stale"] for s in before.values()) and not svc.call("project.get", {"project": proj["path"]})["dashboards"][0]["stale"]
    q = date_question(svc, proj)
    done = svc.op("knowledge.answer", {"project": proj["path"], "question": q["id"], "option": "date:ride_date"})
    assert done["affected"] >= 2 and "path" in done  # и шаги, и плитки; ничего не пересчитано
    after = steps(svc, proj)
    stale = [s for s in after.values() if s["kind"] == "sql" and s["stale"]]
    assert stale and all(s["staleReason"] == "knowledge" for s in stale)
    assert svc.call("project.get", {"project": proj["path"]})["dashboards"][0]["stale"] is True
    tile = svc.call("dashboard.get", {"project": proj["path"], "dashboard": dash["id"]})["tiles"][0]
    assert tile["stale"] is True and tile["staleReason"] == "knowledge"
    # паспорт числа показывает то же, что шаг
    first = next(s for s in after.values() if s["kind"] == "sql" and s["stale"] and s["result"])
    pas = svc.call("result.passport", {"project": proj["path"], "ref": first["result"]["ref"], "column": first["result"]["columns"][-1]["name"], "row": 0})
    assert pas["stale"] is True and pas["staleReason"] == "knowledge"
    # вопрос теперь отвечен: виден с ответом и перечнем изменений
    listed = questions(svc, proj)[q["id"]]
    assert listed["answer"]["option"] == "date:ride_date" and listed["answer"]["changed"] and listed["answer"]["at"]
    # HTML и Excel называют ту же причину
    out = Path(proj["path"]).parent / "o"
    out.mkdir(exist_ok=True)
    svc.op("export.create", {"project": proj["path"], "what": {"dashboard": dash["id"]}, "format": "html", "path": str(out / "d.html"), "includeHidden": False})
    assert "изменилось знание" in (out / "d.html").read_text(encoding="utf-8")
    # пересчёт снимает оба признака
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": proj["analyses"][0]["id"]})["job"], 600)
    svc.job(svc.op("dashboard.refresh", {"project": proj["path"], "dashboard": dash["id"]})["job"], 300)
    assert all(not s["stale"] for s in steps(svc, proj).values())
    assert not svc.call("project.get", {"project": proj["path"]})["dashboards"][0]["stale"]
    # отмена ответа: вопрос снова открыт, результаты снова устарели
    undone = svc.op("knowledge.unanswer", {"project": proj["path"], "question": q["id"]})
    assert undone["affected"] >= 2
    again = questions(svc, proj)[q["id"]]
    assert not again.get("answer") and again["previous"] == listed["answer"]["label"]  # отменённый ответ виден как previous
    with pytest.raises(RpcFailure) as e:
        svc.op("knowledge.unanswer", {"project": proj["path"], "question": q["id"]})
    assert e.value.code == "not_found"


def test_other_option_needs_a_note_and_the_note_is_data_for_the_agent(svc, demo):
    q = next(q for q in questions(svc, demo).values() if any(o.get("freeText") for o in q["options"]))
    other = next(o["id"] for o in q["options"] if o.get("freeText"))
    with pytest.raises(RpcFailure) as e:
        svc.op("knowledge.answer", {"project": demo["path"], "question": q["id"], "option": other})
    assert e.value.code == "bad_request"
    with pytest.raises(RpcFailure) as e:
        svc.op("knowledge.answer", {"project": demo["path"], "question": q["id"], "option": "нет-такого"})
    assert e.value.code == "bad_request"
    svc.op("knowledge.answer", {"project": demo["path"], "question": q["id"], "option": other, "note": "Повторы — выгрузка за май делалась дважды"})
    got = questions(svc, demo)[q["id"]]["answer"]
    assert got["option"] == other and got["note"].startswith("Повторы")
    from analyst.knowledge import KnowledgeStore
    from analyst.contracts import KnowledgeMode

    notes = KnowledgeStore(Path(demo["path"]), KnowledgeMode.CONFIRMED).notes()
    assert notes and notes[0]["text"].startswith("Повторы")
    assert not Path(demo["path"], "knowledge", "answers.yaml").exists()  # старый файл ответов больше не пишется


def test_hidden_columns_leave_no_trace_in_file_knowledge(svc, tmp_path):
    f = tmp_path / "people.csv"
    f.write_text("id;city;secret_code\n" + "\n".join(f"{i};{'север' if i % 2 else 'юг'};СЕКРЕТНЫЙКОД{i % 3}" for i in range(1, 40)) + "\n", encoding="utf-8")
    proj = svc.op("project.create", {"name": "Скрытые", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    spec = {"path": insp["path"], "name": "Люди", "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"], "answers": {}}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            spec[k] = insp[k]
    try:
        src = svc.op("file.import", {"project": proj["path"], **spec}, timeout=300)
    except RpcFailure as exc:
        pytest.fail(f"{exc}: {svc.stderr()[-500:]}")
    knowledge = Path(proj["path"]) / "knowledge"
    scan = {"project": proj["path"], "source": src["id"], "tables": ["main.lyudi"]}
    disk = lambda: "".join(p.read_text(encoding="utf-8") for p in knowledge.rglob("*.json"))  # noqa: E731
    assert "error" not in svc.job(svc.op("knowledge.scan", scan)["job"], 120)
    assert "СЕКРЕТНЫЙКОД" in disk()  # иначе проверка ниже ничего не доказывает
    svc.op("source.update", {"project": proj["path"], "source": src["id"], "hidden": ["main.lyudi.secret_code"]})
    assert "СЕКРЕТНЫЙКОД" not in disk()  # уходит сразу, а не после нового изучения
    svc.op("file.replace", {"project": proj["path"], "source": src["id"], "path": str(f)}, timeout=300)
    assert "error" not in svc.job(svc.op("knowledge.scan", scan)["job"], 120)  # и новое изучение их не возвращает
    text = disk()
    assert "СЕКРЕТНЫЙКОД" not in text and "secret_code" not in json.dumps([x for x in svc.call("knowledge.list", {"project": proj["path"]})["facts"]], ensure_ascii=False)


def test_data_until_is_the_exact_last_day_from_the_core_and_stays_out_of_knowledge_files(svc, demo):
    root = Path(demo["path"])
    q = date_question(svc, demo)
    svc.op("knowledge.answer", {"project": demo["path"], "question": q["id"], "option": "date:ride_date"})
    du = json.loads((root / ".local" / "data_until.json").read_text(encoding="utf-8"))["tables"]
    exact = max(d for cols in du.values() for c, d in cols.items() if c == "ride_date")
    assert len(exact) == 10 and exact[4] == "-"  # «ГГГГ-ММ-ДД», не «2024» и не «2024-07»
    got = svc.call("project.get", {"project": demo["path"]})
    sources = {s["name"]: s for s in got["sources"]}
    assert sources["Прокат"]["dataUntil"] == exact and sources["Станции"]["dataUntil"] is None
    assert (root / ".gitignore").read_text(encoding="utf-8").splitlines()[0] == ".local/"  # в git проекта точная дата не попадает
    assert not (root / "knowledge" / "data_until.json").exists() and not list((root / "knowledge").rglob("data_until*"))  # файл с точной датой только в .local
    dash = svc.call("dashboard.get", {"project": demo["path"], "dashboard": got["dashboards"][0]["id"]})
    assert dash["dataUntil"] == exact
    a = svc.call("analysis.get", {"project": demo["path"], "analysis": got["analyses"][0]["id"]})
    step = next(s for s in a["steps"] if s["kind"] == "sql")
    pas = svc.call("result.passport", {"project": demo["path"], "ref": step["result"]["ref"], "column": step["result"]["columns"][0]["name"], "row": 0})
    assert pas["dataUntil"] == exact


def test_every_open_question_of_the_core_goes_through_answer_and_unanswer(svc, demo):
    """Любой вопрос изучения (в том числе relation_target и mixed_units, когда они есть) проходит list, answer и unanswer без особой обработки."""
    qs = list(questions(svc, demo).values())
    assert qs
    for q in qs:
        plain = next(o for o in q["options"] if not o.get("freeText"))
        done = svc.op("knowledge.answer", {"project": demo["path"], "question": q["id"], "option": plain["id"]})
        assert "affected" in done
        assert questions(svc, demo)[q["id"]]["answer"]["option"] == plain["id"]
        svc.op("knowledge.unanswer", {"project": demo["path"], "question": q["id"]})
        assert questions(svc, demo)[q["id"]].get("previous") == plain["label"] and not questions(svc, demo)[q["id"]].get("answer")
