"""Шаг 7: агент в службе на записанных ответах модели. Живых вызовов нет."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest
from pg_support import pg_cfg, pg_info
from svc_client import RpcFailure, Service

SECRET = "sk-ant-TESTKEY-0123456789abcdef"


def write_script(tmp_path: Path, items: list[dict]) -> dict[str, str]:
    path = tmp_path / "script.json"
    path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    return {"PROVENUM_TEST_MODEL_MODULE": "agent_model", "PROVENUM_TEST_SCRIPT": str(path)}


def answer(text: str, **refs) -> str:
    return json.dumps({"blocks": [{"text": text, "refs": refs}], "assumptions": [], "not_done": []}, ensure_ascii=False)


def qcall(sql: str, cid: str = "c1") -> dict:
    return {"id": cid, "name": "query_run", "arguments": {"sql": sql}}


def setup(svc: Service, tmp_path: Path):
    info = pg_info()
    p = svc.op("project.create", {"name": "Агент", "parent": str(tmp_path / "d"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": p["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": p["path"], "title": "Вопросы"})
    return p, a


def finish(svc: Service, turn: dict, timeout: float = 60) -> dict:
    ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == turn["id"] and e["turn"]["status"] not in ("running", "waiting"), timeout)
    return ev["turn"]


@pytest.fixture
def mk(tmp_path):
    made = []

    def make(items):
        svc = Service(tmp_path, write_script(tmp_path, items))
        made.append(svc)
        return svc

    yield make
    for s in made:
        s.close()


def test_model_status_configure_forget_and_the_key_never_comes_back(tmp_path):
    svc = Service(tmp_path)
    try:
        assert svc.call("model.status")["configured"] is False
        cfg = {"provider": "anthropic", "model": "claude-sonnet-5-5", "turnLimit": "0.5", "monthLimit": "20", "key": SECRET}
        st = svc.op("model.configure", cfg)
        assert st["configured"] is True and st["hasKey"] is True and SECRET not in json.dumps(st) and "key" not in st
        bad = svc.raw("model.configure", {**cfg, "turnLimit": "ноль", "opId": "z"})
        assert bad["error"]["data"]["code"] == "bad_request"
        assert svc.call("model.status")["hasKey"] is True
        svc.restart()
        assert svc.call("model.status")["configured"] is True
        assert svc.op("model.forget")["hasKey"] is False
        svc.close()
        found = [str(f) for f in tmp_path.rglob("*") if f.is_file() and SECRET.encode() in f.read_bytes() and "secrets" not in f.parts]
        assert found == []
        assert SECRET not in svc.stderr()
    finally:
        svc.close()


def test_ask_turn_answers_with_checked_numbers_and_a_journal(mk, tmp_path):
    items = [
        {"calls": [{"id": "p1", "name": "plan_update", "arguments": {"steps": [{"text": "Посчитать", "status": "doing"}]}}, qcall("SELECT count(*) AS n FROM public.customers")]},
        {"text": answer("Клиентов {{n1}}.", n1={"result": "{{FIRST}}", "column": "n", "key": {}}), "stop": "end_turn"},
    ]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    turn = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Сколько клиентов?", "mode": "ask", "attach": []})
    assert turn["status"] == "running" and turn["mode"] == "ask"
    done = finish(svc, turn)
    assert done["status"] == "answered", done
    assert done["answer"]["text"].startswith("Клиентов ") and done["answer"]["refs"]["n1"]["state"] in ("clean", "accepted", "not_checked", "warning")
    assert done["plan"][0]["text"] == "Посчитать" and any(x["kind"] == "query" for x in done["activity"])
    assert float(done["usage"]["money"]) > 0 and done["usage"]["steps"] == 2
    got = svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})
    assert got["conversation"][0]["id"] == turn["id"] and got["conversation"][0]["answer"]["refs"]["n1"]["value"] is not None
    assert got["steps"] == []  # «Спросить» ничего не пишет в анализ
    # журнал: SQLite, ход виден списком и «что ушло модели»
    j = svc.call("journal.list", {"project": p["path"], "offset": 0, "limit": 10})
    assert j["total"] == 1 and j["turns"][0]["status"] == "answered" and j["turns"][0]["queries"] == 1
    sent = svc.call("journal.sent", {"project": p["path"], "turn": turn["id"]})
    assert len(sent) == 2 and "Сколько клиентов?" in sent[0]["content"] and all(re.match(r"\d{4}-\d\d-\d\dT.*Z$", s["at"]) for s in sent)
    db = sqlite3.connect(Path(p["path"]) / ".local" / "journal.db")
    kinds = [r[0] for r in db.execute("select kind from records order by n")]
    assert kinds[0] == "service.turn" and "turn.start" in kinds and kinds[-1] == "turn.end"
    db.close()


def test_hidden_column_values_never_reach_the_model(mk, tmp_path):
    items = [{"calls": [qcall("SELECT customer_id, name FROM public.customers ORDER BY customer_id LIMIT 3")]},
             {"calls": [qcall("SELECT count(*) AS n FROM public.customers", "c2")]},
             {"text": answer("Клиентов {{n1}}.", n1={"result": "{{LAST}}", "column": "n", "key": {}}), "stop": "end_turn"}]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    src = svc.call("project.get", {"project": p["path"]})["sources"][0]
    svc.op("source.update", {"project": p["path"], "source": src["id"], "hidden": ["public.customers.name"]})
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Покажи клиентов", "mode": "ask", "attach": []})
    d = finish(svc, t)
    assert d["status"] == "answered", (d["reason"], svc.stderr()[-1500:])
    sent = svc.call("journal.sent", {"project": p["path"], "turn": t["id"]})
    last = sent[1]["content"]  # после результата первого запроса
    from pg_support import direct_rows

    names = [r[0] for r in direct_rows("select name from public.customers order by customer_id limit 3")]
    assert all(n and n not in last for n in names), "значение скрытой колонки ушло модели"


def test_work_mode_writes_a_step_runs_it_and_proposes_changes_to_a_foreign_step(mk, tmp_path):
    items = [
        {"calls": [{"id": "w1", "name": "step_write", "arguments": {"title": "Всего клиентов", "sql": "SELECT count(*) AS n FROM public.customers"}}]},
        {"text": answer("Клиентов {{n1}}.", n1={"result": "{{FIRST}}", "column": "n", "key": {}}), "stop": "end_turn"},
        {"calls": [{"id": "w2", "name": "step_write", "arguments": {"step": "s1", "sql": "SELECT count(*) AS n FROM public.customers WHERE customer_id > 0"}}]},
        {"text": answer("Правка предложена."), "stop": "end_turn"},
    ]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    t1 = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Сделай шаг", "mode": "work", "attach": []})
    done = finish(svc, t1)
    assert done["status"] == "answered", done
    got = svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})
    text_step = next(s for s in got["steps"] if s["kind"] == "text")
    assert text_step["author"] == "agent" and text_step["refs"] and text_step["state"] == done["answer"]["refs"]["n1"]["state"]  # худшее из чисел
    sql_step = next(s for s in got["steps"] if s["kind"] == "sql")
    assert sql_step["author"] == "agent" and sql_step["result"] is not None and sql_step["stale"] is False and sql_step["title"] == "Всего клиентов"
    # человек правит шаг, затем агент пытается его изменить: правка не применяется сразу
    svc.op("step.save", {"project": p["path"], "analysis": a["id"], "step": {"id": sql_step["id"], "kind": "sql", "sql": "SELECT count(*) AS n FROM public.customers"}})
    svc.op("step.save", {"project": p["path"], "analysis": a["id"], "step": {"id": sql_step["id"], "kind": "sql", "title": "Мой шаг"}})
    t2 = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Поправь", "mode": "work", "attach": [{"kind": "step", "id": sql_step["id"]}]})
    done2 = finish(svc, t2)
    edit = done2["edits"][0]
    assert edit["status"] == "proposed" and edit["before"]["sql"] != edit["after"]["sql"]
    same = next(s for s in svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})["steps"] if s["id"] == sql_step["id"])
    assert "customer_id > 0" not in same["sql"]
    acc = svc.op("edit.accept", {"project": p["path"], "analysis": a["id"], "edit": edit["id"]})
    assert "customer_id > 0" in next(s for s in acc["steps"] if s["id"] == sql_step["id"])["sql"]
    with pytest.raises(RpcFailure) as e:
        svc.op("edit.reject", {"project": p["path"], "analysis": a["id"], "edit": edit["id"]})
    assert e.value.code == "conflict"


def test_ask_mode_has_no_step_write_tool(mk, tmp_path):
    items = [{"calls": [{"id": "w1", "name": "step_write", "arguments": {"sql": "SELECT 1"}}]}, {"text": answer("Не смог."), "stop": "end_turn"}]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Запиши", "mode": "ask", "attach": []})
    finish(svc, t)
    assert [s for s in svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})["steps"] if s["kind"] == "sql"] == []


def test_stop_steer_and_answer(mk, tmp_path):
    items = [{"sleep": 30}, {"text": answer("поздно"), "stop": "end_turn"}]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Долго", "mode": "ask", "attach": []})
    assert svc.op("agent.steer", {"project": p["path"], "turn": t["id"], "text": "и ещё"})["id"] == t["id"]
    svc.op("agent.stop", {"project": p["path"], "turn": t["id"]})
    done = finish(svc, t, 20)
    assert done["status"] == "stopped"
    with pytest.raises(RpcFailure) as e:
        svc.op("agent.answer", {"project": p["path"], "turn": t["id"], "option": "0"})
    assert e.value.code == "not_found"
    j = svc.call("journal.list", {"project": p["path"], "offset": 0, "limit": 5})
    assert j["turns"][0]["status"] == "stopped"


def test_question_waits_for_the_human_and_continues(mk, tmp_path):
    items = [
        {"calls": [{"id": "q1", "name": "ask_user", "arguments": {"question": "Какой период?", "options": ["Месяц", "Год"], "affects": "период"}}]},
        {"calls": [qcall("SELECT count(*) AS n FROM public.customers")]},
        {"text": answer("Клиентов {{n1}}.", n1={"result": "{{FIRST}}", "column": "n", "key": {}}), "stop": "end_turn"},
    ]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Выручка?", "mode": "ask", "attach": []})
    ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["status"] == "waiting", 30)
    q = ev["turn"]["question"]
    assert q["text"] == "Какой период?" and [o["label"] for o in q["options"]] == ["Месяц", "Год"]
    svc.op("agent.answer", {"project": p["path"], "turn": t["id"], "option": q["options"][1]["id"]})
    d = finish(svc, t)
    assert d["status"] == "answered", (d["reason"], svc.stderr()[-1500:])


def test_a_service_killed_mid_turn_closes_the_turn_as_stopped(mk, tmp_path):
    svc = mk([{"sleep": 60}, {"text": answer("x"), "stop": "end_turn"}])
    p, a = setup(svc, tmp_path)
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Долго", "mode": "ask", "attach": []})
    svc.wait_event(lambda e: e["type"] == "agent.turn", 10)
    svc.kill()
    svc.restart()
    j = svc.call("journal.list", {"project": p["path"], "offset": 0, "limit": 5})
    assert j["turns"][0]["status"] == "stopped"
    got = svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})
    assert got["conversation"][0]["status"] == "stopped"


def test_model_not_ready_and_month_limit_refuse_to_start(tmp_path):
    svc = Service(tmp_path)
    try:
        p, a = setup(svc, tmp_path)
        with pytest.raises(RpcFailure) as e:
            svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Эй", "mode": "ask", "attach": []})
        assert e.value.code == "model_not_ready"
    finally:
        svc.close()


def test_hidden_column_in_a_condition_needs_a_human_and_the_month_limit_stops_new_turns(mk, tmp_path):
    items = [
        {"calls": [qcall("SELECT count(*) AS n FROM public.customers WHERE name = 'Иван'")]},
        {"calls": [qcall("SELECT count(*) AS n FROM public.customers", "c2")]},
        {"text": answer("Клиентов {{n1}}.", n1={"result": "{{LAST}}", "column": "n", "key": {}}), "stop": "end_turn", "money": "0.02"},
    ]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    src = svc.call("project.get", {"project": p["path"]})["sources"][0]
    svc.op("source.update", {"project": p["path"], "source": src["id"], "hidden": ["public.customers.name"]})
    svc.op("model.configure", {"provider": "anthropic", "model": "claude-sonnet-5-5", "turnLimit": "0.5", "monthLimit": "0.03", "key": SECRET})
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Иванов?", "mode": "ask", "attach": []})
    done = finish(svc, t)
    assert done["status"] == "answered", done["reason"]
    sent = svc.call("journal.sent", {"project": p["path"], "turn": t["id"]})
    assert "needs_human" in sent[1]["content"]  # отказ вернулся модели как ошибка, запрос к базе не ушёл
    ev = [e for e in svc.events if e["type"] == "budget.warning"]
    assert ev and ev[0]["scope"] in ("turn", "month")
    with pytest.raises(RpcFailure) as e:
        svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Ещё", "mode": "ask", "attach": []})
    assert e.value.code == "month_limit"
    assert svc.call("model.status")["monthSpent"] != "0.0000"


def test_dev_script_work_turn_ends_after_step_write_and_the_text_answer(mk, tmp_path):
    items = json.loads((Path(__file__).resolve().parents[2] / "app" / "dev" / "agent-script.json").read_text(encoding="utf-8"))
    svc = mk(items[2:4])
    p, a = setup(svc, tmp_path)
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Добавь шаг", "mode": "work", "attach": []})
    done = finish(svc, t)
    assert done["status"] == "answered", (done["reason"], svc.stderr()[-800:])
    assert done["usage"]["steps"] == 2


def test_finished_turn_closes_its_plan_and_a_steer_survives_restart(mk, tmp_path):
    plan = {"id": "p1", "name": "plan_update", "arguments": {"steps": [{"text": "Посчитать", "status": "doing"}, {"text": "Проверить", "status": "todo"}]}}
    items = [{"sleep": 1.5}, {"calls": [plan, qcall("SELECT count(*) AS n FROM public.customers")]},
             {"text": answer("Клиентов {{n1}}.", n1={"result": "{{FIRST}}", "column": "n", "key": {}}), "stop": "end_turn"}]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Сколько клиентов?", "mode": "ask", "attach": []})
    svc.op("agent.steer", {"project": p["path"], "turn": t["id"], "text": "Считай только активных"})
    done = finish(svc, t)
    assert done["status"] == "answered" and {i["status"] for i in done["plan"]} <= {"done", "removed"} and not [i for i in done["plan"] if i["status"] in ("todo", "doing")]
    assert [i["status"] for i in done["plan"]] == ["done", "removed"]
    assert any(x["title"] == "Дополнение человека" and "активных" in x["detail"] for x in done["activity"])
    svc.kill()
    svc.restart()
    turn = svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})["conversation"][0]
    assert any(x["title"] == "Дополнение человека" for x in turn["activity"])
    import sqlite3

    db = sqlite3.connect(Path(p["path"]) / ".local" / "journal.db")
    assert db.execute("select count(*) from records where kind = 'steer.received'").fetchone()[0] == 1
    db.close()
    # паспорт числа из ответа агента: название и запрос
    ref = done["answer"]["refs"]["n1"]
    pas = svc.call("result.passport", {"project": p["path"], "ref": ref["result"], "column": "n", "key": {}})
    assert pas["title"].startswith("n — Запрос агента: Сколько клиентов") and pas["sql"].startswith("SELECT count(*)") and pas["stepId"] is None


def test_limit_ends_the_turn_with_a_constant_reason_code(mk, tmp_path):
    items = [{"calls": [qcall("SELECT count(*) AS n FROM public.customers")], "money": "0.6"}, {"text": answer("не успел"), "stop": "end_turn"}]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    svc.op("model.configure", {"provider": "anthropic", "model": "claude-sonnet-5-5", "turnLimit": "0.5", "monthLimit": "20", "key": SECRET})
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Дорого", "mode": "ask", "attach": []})
    done = finish(svc, t)
    assert done["status"] == "limit" and done["reasonCode"] == "turn_limit" and not [i for i in done["plan"] if i["status"] in ("todo", "doing")]


def test_month_limit_inside_a_turn_has_its_own_code(mk, tmp_path):
    items = [{"calls": [qcall("SELECT count(*) AS n FROM public.customers")], "money": "0.06"}, {"text": answer("не успел"), "stop": "end_turn"}]
    svc = mk(items)
    p, a = setup(svc, tmp_path)
    svc.op("model.configure", {"provider": "anthropic", "model": "claude-sonnet-5-5", "turnLimit": "0.5", "monthLimit": "0.05", "key": SECRET})
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Месяц", "mode": "ask", "attach": []})
    done = finish(svc, t)
    assert done["status"] == "limit" and done["reasonCode"] == "month_limit"


def test_the_model_key_reaches_the_stub_header_and_nowhere_else(tmp_path):
    """Выдуманный ключ уходит заглушке на 127.0.0.1 в заголовке; в журнале, ответах, stderr и файлах службы его нет."""
    import http.server
    import threading

    seen: list[str] = []

    class Stub(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen.append(self.headers.get("authorization", ""))
            self.rfile.read(int(self.headers.get("content-length", 0)))
            body = json.dumps({"choices": [{"message": {"role": "assistant", "content": "готов"}, "finish_reason": "stop"}],
                               "usage": {"prompt_tokens": 12, "completion_tokens": 2}}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):  # noqa: D401
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    svc = Service(tmp_path)
    try:
        replies = []
        cfg = {"provider": "openai_compat", "model": "stub-model", "baseUrl": f"http://127.0.0.1:{server.server_port}", "turnLimit": "0.5", "monthLimit": "20",
               "price": {"input": "1", "cached": "0.1", "output": "2"}, "key": SECRET}
        replies.append(svc.op("model.configure", cfg))
        replies.append(svc.call("model.test"))
        assert seen == [f"Bearer {SECRET}"]  # ключ дошёл до заглушки
        # ключ убран из хранилища: понятный отказ, а не ошибка про set_key
        svc.op("model.forget")
        replies.append(svc.op("model.configure", {"provider": "anthropic", "model": "claude-sonnet-5-5", "turnLimit": "0.5", "monthLimit": "20"}))
        with pytest.raises(RpcFailure) as e:
            svc.call("model.test")
        assert e.value.code == "model_not_ready" and "set_key" not in json.dumps(e.value.data, ensure_ascii=False)
    finally:
        svc.close()
        server.shutdown()
    blob = json.dumps(replies, ensure_ascii=False) + svc.stderr()
    assert SECRET not in blob
    found = [str(f) for f in tmp_path.rglob("*") if f.is_file() and SECRET.encode() in f.read_bytes() and "secrets" not in f.parts]
    assert found == []
