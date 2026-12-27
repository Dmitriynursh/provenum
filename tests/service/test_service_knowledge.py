"""Знания: изучение заданием с ходом и остановкой, список, вопросы, ответ, подтверждение, отклонение, правка, скрытые колонки."""

from __future__ import annotations

from pathlib import Path

import pytest
from pg_support import all_tables, pg_cfg, pg_info
from svc_client import RpcFailure, Service


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


@pytest.fixture
def info():
    return pg_info()


def setup(svc, tmp_path, info, db="bench_clear", tables=None, hidden=None):
    proj = svc.op("project.create", {"name": "Знания", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info, database=db), "password": info["reader"]["password"],
                              "tables": tables or [], "trustExtensions": [], "acceptWarnings": False})
    if hidden:
        svc.op("source.update", {"project": proj["path"], "source": "база", "hidden": hidden})
    return proj


def scan(svc, proj):
    job = svc.op("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база")})["job"]
    done = svc.job(job, 180)
    assert "error" not in done, done
    return job


def test_scan_runs_as_a_job_with_progress_and_fills_facts_and_questions(svc, tmp_path, info):
    proj = setup(svc, tmp_path, info)
    job = scan(svc, proj)
    progress = [e for e in svc.events if e["type"] == "job.progress" and e["job"] == job]
    assert progress and progress[-1]["text"].startswith("Изучено таблиц")
    assert any(e["type"] == "knowledge.changed" and e["source"] == "база" for e in svc.events)
    got = svc.call("knowledge.list", {"project": proj["path"]})
    assert got["facts"] and {f["kind"] for f in got["facts"]} >= {"grain", "date"}
    assert all(set(f) == {"id", "source", "table", "kind", "text", "status", "basis", "affectsNumbers"} for f in got["facts"])
    assert 1 <= len(got["questions"]) <= 10 and all(q["options"] and q["text"] for q in got["questions"])
    project = svc.call("project.get", {"project": proj["path"]})
    assert project["questions"] == len(got["questions"]) and project["trusted"] is True
    assert project["sources"][0]["status"] == "ready" and project["sources"][0]["dataUntil"]
    svc.restart()
    assert svc.call("knowledge.list", {"project": proj["path"]})["facts"] == got["facts"]
    assert [f["id"] for f in svc.call("knowledge.list", {"project": proj["path"], "search": "orders"})["facts"]]


def test_scan_can_be_cancelled_and_leaves_no_half_knowledge(svc, tmp_path, info):
    proj = setup(svc, tmp_path, info)
    job = svc.op("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база")})["job"]
    svc.wait_event(lambda e: e["type"] == "job.progress" and e["job"] == job, 30)
    svc.call("job.cancel", {"job": job})
    done = svc.job(job, 60)
    assert done["error"]["code"] == "canceled"
    assert not list((Path(proj["path"]) / "knowledge").glob("auto/*.json"))
    assert svc.call("project.get", {"project": proj["path"]})["sources"][0]["status"] == "ready"
    # и после остановки изучение запускается заново
    scan(svc, proj)


def test_a_second_scan_of_the_same_source_returns_the_running_job(svc, tmp_path, info):
    proj = setup(svc, tmp_path, info)
    first = svc.op("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база")})["job"]
    svc.wait_event(lambda e: e["type"] == "job.progress" and e["job"] == first, 30)
    second = svc.op("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база")})["job"]
    assert second == first  # изучение уже идёт: возвращается номер идущего задания
    assert "error" not in svc.job(first, 180)


def test_answer_confirm_reject_edit_and_questions_leave_the_list(svc, tmp_path, info):
    proj = setup(svc, tmp_path, info)
    scan(svc, proj)
    got = svc.call("knowledge.list", {"project": proj["path"]})
    date_q = next((q for q in got["questions"] if "дат" in q["text"].lower()), got["questions"][0])
    before = len(got["questions"])
    with pytest.raises(RpcFailure) as e:
        svc.op("knowledge.answer", {"project": proj["path"], "question": date_q["id"], "option": "99"})
    assert e.value.code == "bad_request"
    first = date_q["options"][0]["id"]
    after = svc.op("knowledge.answer", {"project": proj["path"], "question": date_q["id"], "option": first})
    assert after["questions"] == before - 1 and after["trusted"] is True and "affected" in after
    # повторный ответ заменяет прежний; ответ можно отменить
    svc.op("knowledge.answer", {"project": proj["path"], "question": date_q["id"], "option": first})
    assert svc.op("knowledge.unanswer", {"project": proj["path"], "question": date_q["id"]})["questions"] == before

    facts = svc.call("knowledge.list", {"project": proj["path"]})["facts"]
    target = next(f for f in facts if f["status"] in ("assumed", "verified"))
    confirmed = svc.op("knowledge.resolve", {"project": proj["path"], "fact": target["id"], "action": "confirm"})
    assert confirmed["status"] == "confirmed"
    other = next(f for f in facts if f["id"] != target["id"] and f["status"] in ("assumed", "verified"))
    assert svc.op("knowledge.resolve", {"project": proj["path"], "fact": other["id"], "action": "reject"})["status"] == "rejected"
    edited = svc.op("knowledge.resolve", {"project": proj["path"], "fact": facts[0]["id"], "action": "edit", "text": "Поправка человека"})
    assert edited["text"] == "Поправка человека" and edited["status"] == "confirmed"
    with pytest.raises(RpcFailure):
        svc.op("knowledge.resolve", {"project": proj["path"], "fact": facts[0]["id"], "action": "edit"})
    with pytest.raises(RpcFailure) as e:
        svc.op("knowledge.resolve", {"project": proj["path"], "fact": "k-нет", "action": "confirm"})
    assert e.value.code == "not_found"
    assert svc.call("project.get", {"project": proj["path"]})["trusted"] is True


def test_the_date_answer_makes_the_chosen_date_the_main_one(svc, tmp_path, info):
    proj = setup(svc, tmp_path, info, tables=["public.orders"])
    scan(svc, proj)
    got = svc.call("knowledge.list", {"project": proj["path"]})
    q = next(q for q in got["questions"] if any(o["id"].startswith("date:") for o in q["options"]))
    pick = next((o["id"] for o in q["options"] if o["id"] == "date:ship_date"), q["options"][0]["id"])
    chosen = pick.split(":", 1)[1]  # имя колонки: подпись варианта теперь с пояснением, а не голое имя
    svc.op("knowledge.answer", {"project": proj["path"], "question": q["id"], "option": pick})
    dates = [f for f in svc.call("knowledge.list", {"project": proj["path"]})["facts"] if f["kind"] == "date"]
    main = [f for f in dates if f["status"] == "confirmed"]
    assert main and any(f["status"] == "confirmed" and chosen in f["text"] for f in dates)


def test_hidden_columns_leave_no_traces_in_the_knowledge_files(svc, tmp_path, info):
    proj = setup(svc, tmp_path, info, tables=["public.customers"], hidden=["public.customers.city", "public.customers.segment"])
    scan(svc, proj)
    root = Path(proj["path"])
    text = "\n".join(p.read_text(encoding="utf-8") for p in (root / "knowledge").rglob("*") if p.is_file())
    for word in ("Алматы", "Астана", "Караганда"):
        assert word not in text
    facts = svc.call("knowledge.list", {"project": proj["path"]})["facts"]
    assert not any("city" in f["text"] or "segment" in f["text"] for f in facts)


def test_untrusted_project_does_not_scan_and_missing_password_is_refused_at_once(svc, tmp_path, info):
    proj = setup(svc, tmp_path, info)
    (tmp_path / "secrets" / "store.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RpcFailure) as e:
        svc.op("knowledge.scan", {"project": proj["path"], "source": "база"})
    assert e.value.code == "needs_password"
    (Path(proj["path"]) / "PROJECT.md").write_text("снаружи\n", encoding="utf-8")
    with pytest.raises(RpcFailure) as e:
        svc.op("knowledge.scan", {"project": proj["path"], "source": "база"})
    assert e.value.code == "not_trusted"
