"""Агент по файлам проекта (DuckDB): вопросы словами по Excel/CSV, оба поставщика, оба языка, «спросить» и «работа», защита от обхода, выбор источника."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import pytest
from svc_client import Service
from test_service_providers import SEARCH, Stub, ask, configure

pytestmark = pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")

SUM = ("ok", "", 1000, [("query_run", {"sql": "SELECT sum(amount) AS total FROM main.rides"})])


def answer_with(ref: str = "r-0001", text: str = "Всего {{n1}}") -> tuple:
    final = json.dumps({"blocks": [{"text": text, "refs": {"n1": {"result": ref, "column": "total"}}}], "assumptions": [], "not_done": []}, ensure_ascii=False)
    return ("ok", final, 1000, None)


def make_project(svc, tmp_path, name="Файлы", sides=("Север", "Юг")):
    proj = svc.op("project.create", {"name": name, "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    rows = ["day;station;amount"] + [f"2024-0{1 + i % 6}-{1 + i % 27:02d};{sides[0] if i % 2 else sides[1]};{100 + i % 7}" for i in range(120)]
    f = tmp_path / "rides.csv"
    f.write_text("\n".join(rows) + "\n", encoding="utf-8")
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    spec = {"path": insp["path"], "name": "rides", "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"],
            "answers": {i["id"]: "thousands" for i in insp["issues"] if i["required"]}}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            spec[k] = insp[k]
    svc.op("file.import", {"project": proj["path"], **spec}, timeout=300)
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Вопросы"})
    return proj, a


def system_and_tools(request: dict, provider: str) -> tuple[str, str]:
    body = json.loads(request["body"])
    if provider == "anthropic":
        s = body["system"]
        system = s if isinstance(s, str) else "".join(b.get("text", "") for b in s)
    else:
        system = next(m["content"] for m in body["messages"] if m["role"] == "system")
    return system, json.dumps(body.get("tools", []), ensure_ascii=False)


def tool_results(root: Path, turn: str) -> list[str]:
    con = sqlite3.connect(str(root / ".local" / "journal.db"))
    try:
        rows = con.execute("select data from records where turn = ? and kind = 'tool.result' order by n", (turn,)).fetchall()
    finally:
        con.close()
    return [json.loads(r[0]).get("content", "") for r in rows]


@pytest.fixture(params=["anthropic", "openai_compat"])
def provider(request):
    return request.param


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_ask_mode_over_files_answers_with_a_link_and_speaks_duckdb(provider, lang, tmp_path):
    svc = Service(tmp_path)
    stub = Stub(provider, [SUM, answer_with()])
    try:
        svc.op("app.settings", {"language": lang})
        proj, a = make_project(svc, tmp_path)
        configure(svc, provider, stub.url)
        turn, done = ask(svc, proj, a)
        assert done["status"] == "answered", (done["status"], done["reason"])
        system, tools = system_and_tools(stub.requests[0], provider)
        assert ("Dialect: DuckDB" if lang == "en" else "Диалект: DuckDB") in system and "PostgreSQL" not in system and "PostgreSQL" not in tools and "DuckDB" in tools
        assert "main.rides" in system and ("Source: local" if lang == "en" else "Источник: local") in system
        assert done["answer"]["refs"]["n1"]["display"] and done["answer"]["text"]
    finally:
        stub.close()
        svc.close()


def test_work_mode_writes_a_local_step_that_runs(provider, tmp_path):
    svc = Service(tmp_path)
    write = ("ok", "", 1000, [("step_write", {"title": "Сумма по файлу", "sql": "SELECT sum(amount) AS total FROM main.rides"})])
    stub = Stub(provider, [write, answer_with()])
    try:
        proj, a = make_project(svc, tmp_path)
        configure(svc, provider, stub.url)
        params = {"project": proj["path"], "analysis": a["id"], "text": "Посчитай сумму", "mode": "work", "attach": []}
        t = svc.op("agent.start", params)
        svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == t["id"] and e["turn"]["status"] not in ("running", "waiting"), 120)
        steps = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]
        mine = next(s for s in steps if s["title"] == "Сумма по файлу")
        assert mine["source"] == "local" and mine["result"] and mine["result"]["rows"] == 1 and mine["author"] == "agent"
        assert "step_write" in system_and_tools(stub.requests[0], provider)[1]
    finally:
        stub.close()
        svc.close()


ATTACKS = [
    "SELECT * FROM read_csv('C:/Windows/win.ini')",
    "SELECT * FROM read_text('C:/Windows/win.ini')",
    "SELECT * FROM read_parquet('x.parquet')",
    "SELECT * FROM glob('C:/*')",
    "COPY (SELECT 1) TO 'C:/Temp/out.csv'",
    "ATTACH 'x.db' AS x",
    "INSTALL httpfs",
    "LOAD httpfs",
    "PRAGMA database_list",
    "SET enable_external_access = true",
    "SELECT * FROM 'C:/Windows/win.ini'",
    "SELECT * FROM duckdb_settings()",
    "SELECT getenv('PATH')",
    "SELECT * FROM read_json_auto('http://127.0.0.1:1/x.json')",
    "SELECT 1; SELECT 2",
]


def test_the_agent_tool_cannot_reach_files_network_settings_or_extensions(provider, tmp_path):
    svc = Service(tmp_path)
    plan = [SEARCH, *(("ok", "", 1000, [("query_run", {"sql": sql})]) for sql in ATTACKS), ("ok", json.dumps({"declined": "проверка защиты"}, ensure_ascii=False), 1000, None)]
    stub = Stub(provider, plan)
    try:
        proj, a = make_project(svc, tmp_path)
        configure(svc, provider, stub.url, turnLimit="5")
        turn, done = ask(svc, proj, a, timeout=240)
        results = tool_results(Path(proj["path"]), turn["id"])
        attacks = results[1:1 + len(ATTACKS)]
        assert len(attacks) == len(ATTACKS), (done["status"], done["reason"], len(results))
        for sql, res in zip(ATTACKS, attacks, strict=True):
            head = json.loads(res.splitlines()[0])
            assert head["ok"] is False, (sql, res[:300])
        assert not any("win.ini" in r.lower() and "[fonts]" in r.lower() for r in results)  # содержимого файла нет ни в одном ответе
    finally:
        stub.close()
        svc.close()


TOTAL = sum(100 + i % 7 for i in range(120))
CALL_LIST = ("ok", "", 1000, [("query_run", {"sql": "SELECT station, amount FROM main.rides ORDER BY amount DESC LIMIT 5"})])


def file_source(svc, proj) -> str:
    return svc.call("project.get", {"project": proj["path"]})["sources"][0]["id"]


def bodies(stub) -> str:
    return "\n".join(r["body"] for r in stub.requests)


def test_level_one_sends_no_value_total_rows_or_comment_and_the_human_still_sees_the_number(provider, tmp_path):
    svc = Service(tmp_path)
    stub = Stub(provider, [SUM, answer_with()])
    try:
        proj, a = make_project(svc, tmp_path)
        sid = file_source(svc, proj)
        svc.op("source.update", {"project": proj["path"], "source": sid, "level": 1})
        assert svc.call("project.get", {"project": proj["path"]})["sources"][0]["level"] == 1
        configure(svc, provider, stub.url)
        turn, done = ask(svc, proj, a)
        assert done["status"] == "answered", (done["status"], done["reason"])
        wire = bodies(stub)
        assert str(TOTAL) not in wire and "Север" not in wire and "Юг" not in wire and "2024-0" not in wire  # ни итога, ни значений
        system, _ = system_and_tools(stub.requests[0], provider)
        assert "Уровень отправки: 1 (только схема)" in system and "Подтверждённые правила" not in system and "строк около" not in system
        results = tool_results(Path(proj["path"]), turn["id"])
        head = json.loads(results[0].splitlines()[0])
        assert head["ok"] is True and "rows" not in head and "empty" not in head and "preview" not in results[0]
        assert str(TOTAL) in str(done["answer"]["refs"]["n1"]["display"]).replace(" ", "").replace("\u00a0", "")  # человек число видит
        sent = svc.call("journal.sent", {"project": proj["path"], "turn": turn["id"]})
        assert sent and all(x["level"] == 1 for x in sent)
    finally:
        stub.close()
        svc.close()


def test_level_one_hides_database_errors_and_search_texts(provider, tmp_path):
    svc = Service(tmp_path)
    bad = ("ok", "", 1000, [("query_run", {"sql": "SELECT CAST(station AS INTEGER) AS x FROM main.rides"})])  # ошибка преобразования повторила бы значение из данных
    stub = Stub(provider, [bad, SEARCH, ("ok", json.dumps({"declined": "нет"}, ensure_ascii=False), 1000, None)])
    try:
        proj, a = make_project(svc, tmp_path)
        svc.op("source.update", {"project": proj["path"], "source": file_source(svc, proj), "level": 1})
        configure(svc, provider, stub.url)
        turn, _ = ask(svc, proj, a)
        wire = bodies(stub)
        assert "Север" not in wire and "Юг" not in wire
    finally:
        stub.close()
        svc.close()


def test_level_three_shows_up_to_fifty_rows_but_never_a_hidden_column(provider, tmp_path):
    svc = Service(tmp_path)
    stub = Stub(provider, [CALL_LIST, SEARCH, ("ok", json.dumps({"declined": "нет"}, ensure_ascii=False), 1000, None)])
    try:
        proj, a = make_project(svc, tmp_path)
        sid = file_source(svc, proj)
        svc.op("source.update", {"project": proj["path"], "source": sid, "level": 3, "hidden": ["main.rides.station"]})
        configure(svc, provider, stub.url)
        turn, done = ask(svc, proj, a)
        results = tool_results(Path(proj["path"]), turn["id"])
        assert '"preview"' in results[0] or "preview" in results[0]
        wire = bodies(stub)
        assert "Север" not in wire and "Юг" not in wire  # скрытая колонка ушла из строк
        assert "106" in results[0]  # а значения остальных колонок уходят
        system, _ = system_and_tools(stub.requests[0], provider)
        assert "Уровень отправки: 3 (строки, до 50 на результат)" in system
    finally:
        stub.close()
        svc.close()


@pytest.mark.parametrize("level", [1, 2, 3])
def test_preview_text_equals_what_goes_to_the_model_on_every_level(provider, level, tmp_path):
    svc = Service(tmp_path)
    stub = Stub(provider, [SEARCH, ("ok", json.dumps({"declined": "нет"}, ensure_ascii=False), 1000, None)])
    try:
        proj, a = make_project(svc, tmp_path)
        sid = file_source(svc, proj)
        svc.op("source.update", {"project": proj["path"], "source": sid, "level": level})
        prev = svc.call("source.preview", {"project": proj["path"], "source": sid, "level": level})
        configure(svc, provider, stub.url)
        ask(svc, proj, a)
        system, _ = system_and_tools(stub.requests[0], provider)
        assert prev["schema"] in system
        assert (prev["result"] is None) == (level == 1)
        if level == 3:
            assert "preview" in prev["result"]
    finally:
        stub.close()
        svc.close()


from pg_support import pg_cfg  # noqa: E402
from test_service_preview import scratch_db  # noqa: E402,F401 - фикстура: временная база со своими таблицами


def test_with_a_database_and_files_the_agent_asks_which_source_and_works_with_one(provider, scratch_db, tmp_path):
    info, dbname, _direct = scratch_db if isinstance(scratch_db, tuple) and len(scratch_db) == 3 else (*scratch_db, None)
    svc = Service(tmp_path)
    stub = Stub(provider, [SUM, answer_with()])
    try:
        proj, a = make_project(svc, tmp_path)
        svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info, database=dbname), "password": info["reader"]["password"],
                                  "tables": [], "trustExtensions": [], "acceptWarnings": True})
        configure(svc, provider, stub.url)
        params = {"project": proj["path"], "analysis": a["id"], "text": "Сколько всего?", "mode": "ask", "attach": []}
        t = svc.op("agent.start", params)
        try:
            ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == t["id"] and e["turn"]["status"] != "running", 60)
        except TimeoutError:
            pytest.fail("нет события хода: " + svc.stderr()[-1500:] + json.dumps(svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["conversation"], ensure_ascii=False)[:600])
        assert ev["turn"]["status"] == "waiting", (ev["turn"], svc.stderr()[-800:])
        q = ev["turn"]["question"]
        labels = [o["label"] for o in q["options"]]
        assert labels == ["База", "Файлы проекта"] and "источник" in q["text"].lower()
        svc.op("agent.answer", {"project": proj["path"], "turn": t["id"], "option": "1"})
        ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == t["id"] and e["turn"]["status"] not in ("running", "waiting"), 120)
        assert ev["turn"]["status"] == "answered", ev["turn"]["reason"]
        system, _ = system_and_tools(stub.requests[0], provider)
        assert "Диалект: DuckDB" in system and "main.rides" in system and "visits" not in system  # таблицы базы в этом ходе не видны
        first = json.loads(stub.requests[0]["body"])
        assert "только с источником «Файлы проекта»" in json.dumps(first, ensure_ascii=False)  # агенту сказано про один источник
    finally:
        stub.close()
        svc.close()


def test_an_explicitly_attached_source_is_not_asked_about(provider, scratch_db, tmp_path):
    info, dbname = scratch_db[0], scratch_db[1]
    svc = Service(tmp_path)
    stub = Stub(provider, [SEARCH, ("ok", json.dumps({"declined": "нет"}, ensure_ascii=False), 1000, None)])
    try:
        proj, a = make_project(svc, tmp_path)
        src = svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info, database=dbname), "password": info["reader"]["password"],
                                        "tables": [], "trustExtensions": [], "acceptWarnings": True})
        configure(svc, provider, stub.url)
        t = svc.op("agent.start", {"project": proj["path"], "analysis": a["id"], "text": "Что в базе?", "mode": "ask", "attach": [{"kind": "source", "id": src["id"]}]})
        ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == t["id"] and e["turn"]["status"] not in ("running",), 120)
        assert ev["turn"]["status"] != "waiting"
        system, _ = system_and_tools(stub.requests[0], provider)
        assert "Диалект: PostgreSQL" in system and "visits" in system and "rides" not in system
    finally:
        stub.close()
        svc.close()


CYR = __import__("re").compile("[\u0400-\u04ff]")


@pytest.mark.parametrize("mode", ["ask", "work"])
def test_english_program_sends_the_model_no_cyrillic_even_for_guard_refusals_and_errors(provider, mode, tmp_path):
    svc = Service(tmp_path)
    plan = [("ok", "", 1000, [("query_run", {"sql": "SELECT * FROM read_csv('C:/Windows/win.ini')"})]),
            ("ok", "", 1000, [("query_run", {"sql": "SELECT nothing FROM main.rides"})]),
            ("ok", "", 1000, [("table_describe", {"table": "main.nowhere"})]),
            SUM, answer_with(text="Total {{n1}}")]
    stub = Stub(provider, plan)
    try:
        svc.op("app.settings", {"language": "en"})
        proj, a = make_project(svc, tmp_path, "Files", ("North", "South"))
        configure(svc, provider, stub.url)
        t = svc.op("agent.start", {"project": proj["path"], "analysis": a["id"], "text": "What is the total?", "mode": mode, "attach": []})
        ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == t["id"] and e["turn"]["status"] not in ("running", "waiting"), 180)
        assert ev["turn"]["status"] == "answered", ev["turn"]["reason"]
        wire = bodies(stub)
        left = [wire[max(m.start() - 60, 0):m.end() + 40] for m in CYR.finditer(wire)][:3]
        assert not left, left
        assert len(stub.requests) >= 5 and "Dialect: DuckDB" in system_and_tools(stub.requests[0], provider)[0]
    finally:
        stub.close()
        svc.close()
