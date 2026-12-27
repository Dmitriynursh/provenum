"""Шаг 6: SQLite для opId и журнала проекта, interrupted, пояс проекта, договорённости по времени и страницам."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pg_support import all_tables, pg_cfg, pg_info
from svc_client import RpcFailure, Service

from analyst.service.dbs import JournalDb, OpStore, TurnJournal

Z = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


def test_ops_live_in_sqlite_and_are_not_rewritten(svc, tmp_path):
    p = svc.call("project.create", {"name": "Один", "parent": str(tmp_path / "d"), "timezone": "UTC", "opId": "a1"})
    svc.call("project.rename", {"project": p["path"], "name": "Два", "opId": "a2"})
    svc.close()
    assert (tmp_path / "appdata" / "ops.db").is_file() and not (tmp_path / "appdata" / "ops.json").exists()
    con = sqlite3.connect(tmp_path / "appdata" / "ops.db")
    assert {r[0] for r in con.execute("select op_id from ops")} == {"a1", "a2"}
    con.close()
    svc.restart()
    assert svc.call("project.rename", {"project": p["path"], "name": "Два", "opId": "a2"})["name"] == "Два"


def test_store_prunes_old_ops_by_count(tmp_path, monkeypatch):
    import analyst.service.dbs as dbs

    monkeypatch.setattr(dbs, "OPS_KEEP", 10)
    store = OpStore(tmp_path / "o.db")
    for i in range(600):
        store.put(f"op{i}", "m", {"result": i})
    assert store.get("op599") is not None and store.get("op0") is None


def test_journal_is_append_only_and_deletes_only_whole_turns(tmp_path):
    db = JournalDb(tmp_path / "j.db")
    clock = lambda: datetime(2026, 12, 26, tzinfo=timezone.utc)  # noqa: E731
    j1, j2 = TurnJournal(db, "t1", clock), TurnJournal(db, "t2", clock)
    j1.append("turn.start", task="вопрос")
    j2.append("turn.start", task="другой")
    j1.append("model.sent", system="s", messages=[1])
    j1.append("turn.end", status="answered")
    recs = db.records("t1")
    assert [r["kind"] for r in recs] == ["turn.start", "model.sent", "turn.end"] and recs[0]["task"] == "вопрос" and [r["n"] for r in recs] == [1, 2, 3]
    assert db.unfinished() == ["t2"] and db.turns() == ["t1", "t2"]
    raw = sqlite3.connect(tmp_path / "j.db", isolation_level=None)
    for sql in ("update records set kind = 'x'", "delete from records", "delete from records where turn = 't1'"):
        with pytest.raises(sqlite3.DatabaseError):
            raw.execute(sql)
    assert db.delete_turn("t1") == 3 and db.turns() == ["t2"]
    with pytest.raises(sqlite3.DatabaseError):  # флаг удаления не остался висеть
        raw.execute("delete from records")
    with pytest.raises(ValueError):
        j2.append("x", turn="чужой")


def test_a_job_opid_after_restart_answers_interrupted_not_a_dead_job(svc, tmp_path):
    info = pg_info()
    proj = svc.op("project.create", {"name": "Прерывание", "parent": str(tmp_path / "d"), "timezone": "UTC"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    job = svc.call("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база"), "opId": "scan-1"})["job"]
    assert svc.call("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база"), "opId": "scan-1"})["job"] == job  # в той же службе — тот же номер
    svc.wait_event(lambda e: e["type"] == "job.progress" and e["job"] == job, 90)
    svc.kill()
    svc.restart()
    with pytest.raises(RpcFailure) as e:
        svc.call("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база"), "opId": "scan-1"})
    assert e.value.code == "interrupted"
    fresh = svc.call("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база"), "opId": "scan-2"})["job"]
    assert fresh != job and "error" not in svc.job(fresh, 180)


def test_project_timezone_is_validated_changed_and_makes_steps_stale(svc, tmp_path):
    with pytest.raises(RpcFailure) as e:
        svc.op("project.create", {"name": "X", "parent": str(tmp_path / "d"), "timezone": "Mars/Phobos"})
    assert e.value.code == "bad_request"
    with pytest.raises(RpcFailure) as e:
        svc.call("project.create", {"name": "X", "parent": str(tmp_path / "d"), "opId": "q"})
    assert e.value.code == "bad_request"  # пояс обязателен
    p = svc.op("project.create", {"name": "Пояс", "parent": str(tmp_path / "d"), "timezone": "Asia/Almaty"})
    assert p["timezone"] == "Asia/Almaty"
    q = svc.op("project.timezone", {"project": p["path"], "timezone": "Europe/Moscow"})
    assert q["timezone"] == "Europe/Moscow" and q["canUndo"] is True
    with pytest.raises(RpcFailure) as e:
        svc.op("project.timezone", {"project": p["path"], "timezone": "Не/Пояс"})
    assert e.value.code == "bad_request"
    assert svc.op("edit.undo", {"project": p["path"]})["timezone"] == "Asia/Almaty"


def test_timezone_change_marks_run_steps_stale(svc, tmp_path):
    info = pg_info()
    p = svc.op("project.create", {"name": "Пояс2", "parent": str(tmp_path / "d"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": p["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": p["path"], "title": "А"})
    svc.op("step.save", {"project": p["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Счёт", "sql": "SELECT count(*) AS n FROM public.orders"}})
    job = svc.op("step.run", {"project": p["path"], "analysis": a["id"]})["job"]
    svc.job(job, 60)
    assert svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})["steps"][0]["stale"] is False
    svc.op("project.timezone", {"project": p["path"], "timezone": "UTC"})
    got = svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})["steps"][0]
    assert got["stale"] is True
    # договорённости формата: время в UTC с Z, число строк в источнике, текст состояния без точки
    assert Z.match(got["result"]["executedAt"])
    project = svc.call("project.get", {"project": p["path"]})
    assert project["sources"][0]["statusText"] == "Готов"
    assert Z.match(svc.call("app.info")["projects"][0]["openedAt"])
    assert all(Z.match(c["updatedAt"]) for c in project["analyses"])


def test_test_report_server_has_no_address_or_database(svc):
    info = pg_info()
    r = svc.call("source.test", {"pg": pg_cfg(info), "password": info["reader"]["password"]})
    assert re.fullmatch(r"PostgreSQL \d+\.\d+", r["server"]), r["server"]


def test_page_index_and_passport_by_row_or_key(svc, tmp_path):
    info = pg_info()
    p = svc.op("project.create", {"name": "Страницы", "parent": str(tmp_path / "d"), "timezone": "UTC"})
    svc.op("source.connect", {"project": p["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": p["path"], "title": "А"})
    svc.op("step.save", {"project": p["path"], "analysis": a["id"],
                         "step": {"kind": "sql", "title": "Клиенты", "sql": "SELECT customer_id, name FROM public.customers ORDER BY customer_id"}})
    svc.job(svc.op("step.run", {"project": p["path"], "analysis": a["id"]})["job"], 60)
    step = svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})["steps"][0]
    ref = step["result"]["ref"]
    plain = svc.call("result.page", {"project": p["path"], "ref": ref, "offset": 0, "limit": 5})
    assert plain["index"] == [0, 1, 2, 3, 4]
    desc = svc.call("result.page", {"project": p["path"], "ref": ref, "offset": 0, "limit": 3, "sort": {"column": "customer_id", "desc": True}})
    assert desc["index"][0] == step["result"]["rows"] - 1 and desc["rows"][0][0] == plain["rows"][0][0] + step["result"]["rows"] - 1 or desc["index"][0] > 0
    flt = svc.call("result.page", {"project": p["path"], "ref": ref, "offset": 0, "limit": 5, "filter": plain["rows"][2][1]})
    assert 2 in flt["index"] and len(flt["index"]) == len(flt["rows"])
    by_row = svc.call("result.passport", {"project": p["path"], "ref": ref, "column": "name", "row": 2})
    by_key = svc.call("result.passport", {"project": p["path"], "ref": ref, "column": "name", "key": {"customer_id": plain["rows"][2][0]}})
    assert by_row["value"] == by_key["value"] == plain["rows"][2][1]
    for bad in ({}, {"key": {"customer_id": 1}, "row": 0}):
        with pytest.raises(RpcFailure) as e:
            svc.call("result.passport", {"project": p["path"], "ref": ref, "column": "name", **bad})
        assert e.value.code == "bad_request"
    with pytest.raises(RpcFailure) as e:
        svc.call("result.passport", {"project": p["path"], "ref": ref, "column": "name", "row": 99999})
    assert e.value.code == "not_found"


def test_empty_draft_is_saved_and_the_verdict_names_the_reason(svc, tmp_path):
    info = pg_info()
    p = svc.op("project.create", {"name": "Черновик", "parent": str(tmp_path / "d"), "timezone": "UTC"})
    svc.op("source.connect", {"project": p["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": p["path"], "title": "А"})
    got = svc.op("step.save", {"project": p["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Пусто", "sql": ""}})
    assert got["steps"][0]["sql"].strip() == "" and got["steps"][0]["result"] is None and got["steps"][0]["state"] == "not_checked"
    svc.op("step.save", {"project": p["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Без текста"}})
    svc.op("step.save", {"project": p["path"], "analysis": a["id"], "step": {"id": got["steps"][0]["id"], "kind": "sql", "sql": "SELECT count(*) AS n FROM public.customers"}})
    svc.job(svc.op("step.run", {"project": p["path"], "analysis": a["id"], "step": got["steps"][0]["id"]})["job"], 60)
    step = svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})["steps"][0]
    pas = svc.call("result.passport", {"project": p["path"], "ref": step["result"]["ref"], "column": "n", "row": 0})
    assert not pas["verdict"].endswith(".") and "исправьте запрос" not in pas["verdict"] and "Часть проверок не выполнена" not in pas["verdict"] or step["state"] == "clean"
    assert len(pas["assumptions"]) == len(set(pas["assumptions"]))
    assert all(k["text"] not in pas["assumptions"] for k in pas["knowledge"])
