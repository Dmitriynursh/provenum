"""Изучение по требованию: подключение данных не читает; таблица изучается, когда впервые понадобилась запросу, плитке или агенту."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path

import asyncpg
import pytest
from pg_support import pg_cfg, pg_info
from svc_client import RpcFailure, Service
from test_service_agent import answer, finish, qcall, write_script

SCHEMA = """
create table clients (client_id int primary key, client_name text, city varchar(50));
insert into clients select g, 'Клиент ' || g, (array['A','B','C'])[1 + g % 3] from generate_series(1, 500) g;
create table sales (sale_id int primary key, client_id int, sale_date date, amount numeric(12,2));
insert into sales select g, 1 + g * 7 % 500, date '2024-01-01' + g % 300, 10 + g % 97 from generate_series(1, 4000) g;
create table visits (visit_id int, visit_day date, shop text, qty int);
insert into visits select g, date '2024-03-01' + g % 30, 'S' || g % 5, g % 7 from generate_series(1, 400) g;
insert into visits select * from visits where visit_id <= 50;
create type mood as enum ('a', 'b');
create table every_type (c1 bigint, c2 smallint, c3 numeric(12,2), c4 real, c5 double precision, c6 character varying(50), c7 character(3), c8 text,
  c9 timestamp, c10 timestamptz, c11 date, c12 time, c13 interval, c14 boolean, c15 uuid, c16 json, c17 jsonb, c18 bytea, c19 int[], c20 inet, c21 money, c22 mood,
  c23 numeric);
insert into every_type (c1) values (1);
"""
TYPES = {"text", "integer", "decimal", "float", "date", "datetime", "boolean", "other"}


@pytest.fixture(scope="module")
def db():
    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    name = "prv_learn_" + uuid.uuid4().hex[:8]
    adm = info["admin"]

    async def go(database: str, *sql: str):
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database=database)
        try:
            for q in sql[:-1]:
                await c.execute(q)
            return await c.fetch(sql[-1])
        finally:
            await c.close()

    run = lambda *sql, database=name: asyncio.run(go(database, *sql))  # noqa: E731
    run(f'create database "{name}"', database="postgres")
    run(SCHEMA, f'grant select on all tables in schema public to "{info["reader"]["user"]}"', "analyze")
    yield info, name, run
    run(f'drop database if exists "{name}" with (force)', database="postgres")


def reads(run) -> dict[str, int]:
    time.sleep(1.2)  # счётчики сервера обновляются с задержкой
    return {r["relname"]: r["n"] for r in run("select relname, coalesce(seq_scan, 0) + coalesce(idx_scan, 0) as n from pg_stat_user_tables")}


def connect(svc, tmp_path, info, name, title="Дело"):
    proj = svc.op("project.create", {"name": title, "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    src = svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info, database=name), "password": info["reader"]["password"],
                                    "tables": [], "trustExtensions": [], "acceptWarnings": True})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Вопросы"})
    return proj["path"], src["id"], a["id"]


@pytest.fixture
def env(db, tmp_path):
    info, name, run = db
    svc = Service(tmp_path)
    yield (svc, run, *connect(svc, tmp_path, info, name))
    svc.close()


def learned(svc, root) -> dict[str, str]:
    return {t["name"]: t["learned"] for t in svc.call("source.tables", {"project": root})}


def add(svc, root, aid, title, sql, source="база"):
    svc.op("step.save", {"project": root, "analysis": aid, "step": {"kind": "sql", "title": title, "sql": sql, "source": source}})
    return next(s["id"] for s in steps(svc, root, aid).values() if s["title"] == title)


def steps(svc, root, aid) -> dict[str, dict]:
    return {s["title"]: s for s in svc.call("analysis.get", {"project": root, "analysis": aid})["steps"]}


def run_step(svc, root, aid, sid):
    done = svc.job(svc.op("step.run", {"project": root, "analysis": aid, "step": sid})["job"], 120)
    assert "error" not in done, done


def relations(root) -> set[tuple[str, str]]:
    out = set()
    for p in (Path(root) / "knowledge" / "auto").glob("*.json"):
        d = json.loads(p.read_text(encoding="utf-8"))
        out |= {(d["table"], f["data"]["to"]) for f in d["facts"] if f["kind"] == "relation"}
    return out


def test_connecting_reads_no_data_and_every_column_type_is_one_the_window_knows(env):
    svc, run, root, _, _ = env
    before = reads(run)
    tables = svc.call("source.tables", {"project": root})
    assert {t["learned"] for t in tables} == {"no"} and len(tables) == 4
    cols = next(t for t in tables if t["name"] == "public.every_type")["columns"]
    assert len(cols) == 23 and {c["type"] for c in cols} <= TYPES
    by = {c["name"]: (c["type"], c["typeName"]) for c in cols}
    assert by["c1"] == ("integer", "bigint") and by["c3"] == ("decimal", "numeric(12,2)") and by["c6"][0] == "text" and by["c9"][0] == "datetime" and by["c17"][0] == "other"
    svc.call("knowledge.list", {"project": root})
    assert reads(run) == before
    assert not (Path(root) / "knowledge" / "auto").exists()


def test_a_step_learns_only_its_own_tables_and_earlier_results_stay_fresh(env):
    svc, run, root, _, aid = env
    before = reads(run)
    one = add(svc, root, aid, "Сумма", "SELECT sum(amount) AS total FROM public.sales")
    pending = svc.call("query.check", {"project": root, "source": "база", "sql": "SELECT count(*) AS n FROM public.sales", "params": []})["findings"]
    assert [f["result"] for f in pending if f["id"] == "learning"] == ["not_checked"] and reads(run) == before  # предупредили, но не читали
    run_step(svc, root, aid, one)
    assert learned(svc, root) == {"public.sales": "yes", "public.clients": "no", "public.visits": "no", "public.every_type": "no"}
    after = reads(run)
    assert after["sales"] > before["sales"] and all(after[t] == before[t] for t in ("clients", "visits", "every_type"))
    assert any("public.sales" in e["text"] for e in svc.events if e["type"] == "job.progress")
    st = steps(svc, root, aid)["Сумма"]
    assert not st["stale"] and "learning" not in {f["id"] for f in st["findings"]}
    facts1 = json.loads((Path(root) / "knowledge" / "auto" / "public.sales.json").read_text(encoding="utf-8"))["facts"]
    # вторая таблица в запросе: изучается она и связь с первой; прежний результат по первой таблице не устаревает
    two = add(svc, root, aid, "Города", "SELECT c.city, sum(s.amount) AS total FROM public.sales s JOIN public.clients c ON c.client_id = s.client_id GROUP BY c.city")
    run_step(svc, root, aid, two)
    assert ("public.sales", "public.clients") in relations(root)
    now_ = steps(svc, root, aid)
    assert not now_["Сумма"]["stale"] and not now_["Города"]["stale"], (now_["Сумма"].get("staleReason"), now_["Города"].get("staleReason"))
    facts2 = json.loads((Path(root) / "knowledge" / "auto" / "public.sales.json").read_text(encoding="utf-8"))["facts"]
    assert [f for f in facts2 if f["kind"] != "relation"] == [f for f in facts1 if f["kind"] != "relation"]
    # третий запрос по тем же таблицам ничего не изучает, и после перезапуска службы тоже
    svc.restart()
    svc.events.clear()
    run_step(svc, root, aid, two)
    assert not any("public." in str(e.get("text")) for e in svc.events if e["type"] == "job.progress")


def test_a_repeated_rows_table_is_caught_on_the_very_first_run(env):
    svc, _, root, _, aid = env
    run_step(svc, root, aid, add(svc, root, aid, "Посещения", "SELECT sum(qty) AS q FROM public.visits"))
    st = steps(svc, root, aid)["Посещения"]
    assert any(f["result"] == "warning" for f in st["findings"]), st["findings"]  # повторы строк известны уже первому результату


def test_a_failing_query_learns_nothing_and_an_unparsed_name_is_not_an_error(env):
    svc, run, root, _, aid = env
    before = reads(run)
    run_step(svc, root, aid, add(svc, root, aid, "Ошибка", "SELECT nope FROM public.clients"))
    assert steps(svc, root, aid)["Ошибка"].get("error") and reads(run)["clients"] == before["clients"]
    assert set(learned(svc, root).values()) == {"no"}


def test_an_incomplete_table_is_shown_on_the_result_and_can_be_repeated_by_hand(env):
    svc, _, root, src, aid = env
    sid = add(svc, root, aid, "Клиенты", "SELECT count(*) AS n FROM public.clients")
    run_step(svc, root, aid, sid)
    path = Path(root) / ".local" / "learned.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["tables"]["public.clients"].update(state="partial", skipped=[{"step": "связи", "code": "timeout"}])
    path.write_text(json.dumps(data), encoding="utf-8")
    t = next(t for t in svc.call("source.tables", {"project": root}) if t["name"] == "public.clients")
    assert t["learned"] == "partial" and t["skipped"] == ["Поиск связей: не уложились в отведённое время"]
    assert steps(svc, root, aid)["Клиенты"]["stale"]  # полнота знаний изменилась
    run_step(svc, root, aid, sid)
    st = steps(svc, root, aid)["Клиенты"]
    gap = next(f for f in st["findings"] if f["id"] == "learning")
    assert gap["result"] == "not_checked" and "public.clients" in gap["message"] and st["state"] in ("not_checked", "warning")
    assert "error" not in svc.job(svc.op("knowledge.scan", {"project": root, "source": src, "tables": ["public.clients"]})["job"], 120)
    assert learned(svc, root)["public.clients"] == "yes" and learned(svc, root)["public.sales"] == "no"
    run_step(svc, root, aid, sid)
    assert "learning" not in {f["id"] for f in steps(svc, root, aid)["Клиенты"]["findings"]}


def test_a_table_left_incomplete_by_missing_rights_is_learned_again_by_itself(env):
    """Права выдали позже: повторная попытка при первом обращении, а не вечное «изучена не полностью»."""
    svc, _, root, _, aid = env
    sid = add(svc, root, aid, "Клиенты", "SELECT count(*) AS n FROM public.clients")
    run_step(svc, root, aid, sid)
    svc.close()
    path = Path(root) / ".local" / "learned.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["tables"]["public.clients"].update(state="partial", skipped=[{"step": "профиль", "code": "permission"}])
    path.write_text(json.dumps(data), encoding="utf-8")
    svc.start()
    run_step(svc, root, aid, sid)
    assert learned(svc, root)["public.clients"] == "yes"
    assert "learning" not in {f["id"] for f in steps(svc, root, aid)["Клиенты"]["findings"]}


def test_without_names_only_learned_tables_are_read_again(env):
    svc, run, root, src, aid = env
    before = reads(run)
    assert "error" not in svc.job(svc.op("knowledge.scan", {"project": root, "source": src})["job"], 60)
    assert reads(run) == before and set(learned(svc, root).values()) == {"no"}


def test_a_project_of_an_earlier_version_with_a_broken_scan_is_learned_again_when_used(env):
    svc, _, root, src, aid = env
    names = ["public.clients", "public.sales"]
    assert "error" not in svc.job(svc.op("knowledge.scan", {"project": root, "source": src, "tables": names})["job"], 120)
    svc.close()
    (Path(root) / ".local" / "learned.json").unlink()  # прежняя версия состояния не вела
    svc.start()
    assert {learned(svc, root)[n] for n in names} == {"yes"}
    report = Path(root) / "knowledge" / "report.json"
    data = json.loads(report.read_text(encoding="utf-8"))
    data["skipped"] = [{"where": "public.sales", "step": "связи", "code": "timeout", "message": ""}]
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    svc.op("project.trust", {"project": root})
    assert learned(svc, root)["public.sales"] == "no" and learned(svc, root)["public.clients"] == "yes"
    run_step(svc, root, aid, add(svc, root, aid, "Сумма", "SELECT sum(amount) AS total FROM public.sales"))
    assert learned(svc, root)["public.sales"] == "yes"


def test_stopping_the_run_leaves_no_half_learned_table(db, tmp_path):
    info, name, _ = db
    svc = Service(tmp_path)
    try:
        root, _, aid = connect(svc, tmp_path, info, name)
        sid = add(svc, root, aid, "Сумма", "SELECT sum(amount) AS total FROM public.sales")
        job = svc.op("step.run", {"project": root, "analysis": aid, "step": sid})["job"]
        svc.wait_event(lambda e: e["type"] == "job.progress" and e["job"] == job and "public.sales" in str(e["text"]), 60)
        svc.call("job.cancel", {"job": job})
        done = svc.job(job, 60)
        state = learned(svc, root)["public.sales"]
        canceled = (done.get("error") or {}).get("code") == "canceled"
        assert state == ("no" if canceled else "yes")  # успело закончиться — значит изучена целиком
        assert svc.call("project.get", {"project": root})["sources"][0]["status"] == "ready"
    finally:
        svc.close()


def test_the_agent_sees_all_tables_and_learns_the_ones_it_touches(db, tmp_path):
    info, name, _ = db
    items = [
        {"calls": [{"id": "d1", "name": "table_describe", "arguments": {"table": "public.sales", "detail": "full"}}]},
        {"calls": [{"id": "d2", "name": "table_describe", "arguments": {"table": "public.clients", "detail": "full"}}]},
        {"calls": [qcall("SELECT count(*) AS n FROM public.sales s JOIN public.clients c ON c.client_id = s.client_id", "c3")]},
        {"text": answer("Продаж {{n1}}.", n1={"result": "{{FIRST}}", "column": "n", "key": {}}), "stop": "end_turn"},
    ]
    svc = Service(tmp_path, write_script(tmp_path, items))
    try:
        root, _, aid = connect(svc, tmp_path, info, name)
        turn = svc.op("agent.start", {"project": root, "analysis": aid, "text": "Сколько продаж?", "mode": "ask", "attach": []})
        done = finish(svc, turn, 120)
        assert done["status"] == "answered", done
        state = learned(svc, root)
        assert state["public.sales"] == state["public.clients"] == "yes" and state["public.visits"] == "no"
        assert ("public.sales", "public.clients") in relations(root)
        assert any("public.sales" in a["title"] and a["status"] == "done" for a in done["activity"])
        sent = json.dumps(svc.call("journal.sent", {"project": root, "turn": turn["id"]}), ensure_ascii=False)
        assert "public.visits" in sent and "grain" in sent  # видны все таблицы, а у описанной — и найденный ключ
    finally:
        svc.close()


def test_selected_tables_limit_what_is_learned(db, tmp_path):
    info, name, _ = db
    svc = Service(tmp_path)
    try:
        proj = svc.op("project.create", {"name": "Часть", "parent": str(tmp_path / "docs"), "timezone": "UTC"})["path"]
        svc.op("source.connect", {"project": proj, "name": "База", "pg": pg_cfg(info, database=name), "password": info["reader"]["password"],
                                  "tables": ["public.sales"], "trustExtensions": [], "acceptWarnings": True})
        aid = svc.op("analysis.create", {"project": proj, "title": "А"})["id"]
        run_step(svc, proj, aid, add(svc, proj, aid, "К", "SELECT count(*) AS n FROM public.clients"))
        assert set(learned(svc, proj).values()) == {"no"}
        with pytest.raises(RpcFailure):
            svc.op("knowledge.scan", {"project": proj, "source": "нет такого"})
    finally:
        svc.close()


def test_two_tables_learned_by_hand_at_once_get_their_own_jobs(env):
    svc, _, root, src, _ = env
    jobs = [svc.op("knowledge.scan", {"project": root, "source": src, "tables": [t]})["job"] for t in ("public.sales", "public.visits")]
    assert jobs[0] != jobs[1]
    assert all("error" not in svc.job(j, 120) for j in jobs)
    state = learned(svc, root)
    assert state["public.sales"] == state["public.visits"] == "yes" and state["public.clients"] == "no"


def test_hidden_column_leaves_knowledge_at_once_and_reopened_one_is_learned_again(env):
    svc, _, root, src, _ = env
    assert "error" not in svc.job(svc.op("knowledge.scan", {"project": root, "source": src, "tables": ["public.sales"]})["job"], 120)
    auto = Path(root) / "knowledge" / "auto" / "public.sales.json"

    def columns():
        out = set()
        for f in json.loads(auto.read_text(encoding="utf-8"))["facts"]:
            d = f.get("data") or {}
            out |= {d.get("column"), *(d.get("columns") or [])}
        return out - {None}

    col = sorted(columns())[0]
    svc.op("source.update", {"project": root, "source": src, "hidden": [f"public.sales.{col}"]})
    assert col not in columns() and learned(svc, root)["public.sales"] == "yes"
    svc.op("source.update", {"project": root, "source": src, "hidden": []})
    assert learned(svc, root)["public.sales"] == "no"  # о ней ничего не известно: изучится при следующем запросе


def test_prepare_learns_the_tables_of_a_query_so_the_window_knows_the_last_day_of_data(env):
    svc, run, root, src, _ = env
    until = lambda: next(s for s in svc.call("project.get", {"project": root})["sources"] if s["id"] == src)["dataUntil"]  # noqa: E731
    assert until() is None
    sql = "SELECT sum(amount) AS total FROM public.sales WHERE sale_date >= {{period.start}} AND sale_date < {{period.end}}"
    assert "error" not in svc.job(svc.op("knowledge.prepare", {"project": root, "source": src, "sql": sql})["job"], 120)
    assert until() is not None and learned(svc, root) == {"public.sales": "yes", "public.clients": "no", "public.visits": "no", "public.every_type": "no"}
    before = reads(run)
    assert "error" not in svc.job(svc.op("knowledge.prepare", {"project": root, "source": src, "sql": sql})["job"], 120)
    assert reads(run) == before  # второй раз не читает
    assert "error" not in svc.job(svc.op("knowledge.prepare", {"project": root, "source": src, "sql": "SELECT FROM ("})["job"], 60)  # неразобранный запрос скажет о себе при запуске
