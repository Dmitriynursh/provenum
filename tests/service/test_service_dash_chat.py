"""0.5.0: разговор на дашборде на записанных ответах модели. Живых вызовов нет."""

from __future__ import annotations

import json
import sqlite3

import pytest
from svc_client import RpcFailure, Service
from test_service_agent import write_script
from test_service_files import spec, write_csv
from test_service_tile import ROWS, pick

OLD = [["2024-01-05", "Север", "Чай", "10"], ["2024-02-05", "Юг", "Кофе", "20"], ["2024-03-05", "Юг", "Кофе", "30"]]
SUM = [{"column": "amount", "agg": "sum"}]


def say(text="Готово.", **over) -> dict:
    return {"text": json.dumps({"blocks": [{"text": text, "refs": {}}], "assumptions": [], "not_done": [], **over}, ensure_ascii=False), "stop": "end_turn"}


def change(*changes, cid="d1") -> dict:
    return {"calls": [{"id": cid, "name": "dashboard_change", "arguments": {"changes": list(changes)}}]}


def add(title="Выручка", **over) -> dict:
    return {"op": "add_tile", "title": title, "table": "sales", "date": "day", "measures": SUM, **over}


@pytest.fixture
def mk(tmp_path):
    made = []

    def make(items):
        svc = Service(tmp_path, write_script(tmp_path, items))
        made.append(svc)
        path = svc.op("project.create", {"name": "Чат", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})["path"]
        f = write_csv(tmp_path / "sales.csv", [";".join(r) for r in [*OLD, *ROWS]], header="day;region;product;amount")
        insp = svc.call("file.inspect", {"path": str(f)}, timeout=120)
        svc.op("file.import", {"project": path, **spec(insp, "sales")}, timeout=300)
        did = svc.op("dashboard.create", {"project": path, "title": "Продажи"})["id"]
        return svc, path, did

    yield make
    for s in made:
        s.close()


def ask(svc, proj, did, text="Сделай дашборд", tile=None):
    return svc.op("agent.start", {"project": proj, "dashboard": did, "text": text, "mode": "work", "attach": [{"kind": "tile", "id": tile}] if tile else []})


def wait(svc, turn, *states, timeout=120):
    return svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == turn["id"] and e["turn"]["status"] in states, timeout)["turn"]


def done(svc, turn):
    return wait(svc, turn, "answered", "declined", "limit", "error", "stopped")


def get(svc, proj, did):
    return svc.call("dashboard.get", {"project": proj, "dashboard": did})


def results(proj, turn) -> list[str]:
    con = sqlite3.connect(f"{proj}/.local/journal.db")
    try:
        return [json.loads(r[0])["content"] for r in con.execute("select data from records where turn = ? and kind = 'tool.result' order by n", (turn["id"],))]
    finally:
        con.close()


BUILD = (add("Выручка", type="number", compare="year"), add("Выручка по месяцам", grain="month"), {"op": "add_page", "title": "Товары"},
         add("Топ товаров", dims=["product"], limit=1, page="Товары", size="wide"))


def test_a_whole_dashboard_is_built_only_after_consent_with_checks_and_one_undo(mk):
    svc, proj, did = mk([change(*BUILD), say("Собрал выручку, помесячно и товары.")])
    turn = ask(svc, proj, did)
    t = wait(svc, turn, "waiting")
    board = t["boards"][0]
    assert board["state"] == "proposed" and [i["op"] for i in board["items"]] == ["add_tile", "add_tile", "add_page", "add_tile"]
    assert [i.get("type") for i in board["items"]] == ["number", "line", None, "bar"] and "прошлым годом" in board["items"][0]["detail"] and "первые 1" in board["items"][3]["detail"]
    assert board["items"][3]["page"] == "Товары" and board["items"][0]["page"] is None
    d = get(svc, proj, did)
    assert d["tiles"] == [] and d["params"] == [] and not d["pages"]  # до согласия на диске ничего нет
    svc.op("agent.decide", {"project": proj, "turn": turn["id"], "accept": True})
    t = done(svc, turn)
    assert t["status"] == "answered" and t["boards"][0]["state"] == "applied" and t["answer"]["text"].startswith("Собрал") and t["dashboard"] == did
    d = get(svc, proj, did)
    assert [p["title"] for p in d["pages"]] == ["Страница 1", "Товары"] and len(d["tiles"]) == 3
    n, m, top = d["tiles"]
    assert n["state"] == "clean" and float(n["preview"][0][0]) == 800.0 and n["compare"] == {"with": "year"} and n["comparison"]
    assert m["chart"]["type"] == "line" and m["result"] and m["pick"]["grain"] == "month"
    assert top["page"] == d["pages"][1]["id"] and top["at"]["w"] == 12 and top["chart"]["limit"] == 1
    assert '"state":"clean"' in results(proj, turn)[0]
    r = svc.op("agent.undo", {"project": proj, "dashboard": did, "turn": turn["id"]})
    assert r["dashboard"]["tiles"] == [] and r["dashboard"]["pages"] == [] and r["dashboard"]["params"] == [] and r["turn"]["boards"][0]["state"] == "undone"
    with pytest.raises(RpcFailure):
        svc.op("agent.undo", {"project": proj, "dashboard": did, "turn": turn["id"]})
    svc.op("edit.undo", {"project": proj})  # отмену ответа тоже можно отменить
    assert len(get(svc, proj, did)["tiles"]) == 3
    svc.op("edit.undo", {"project": proj})
    assert get(svc, proj, did)["tiles"] == []
    assert svc.call("agent.turns", {"project": proj, "dashboard": did})[0]["id"] == turn["id"]
    j = svc.call("journal.list", {"project": proj, "offset": 0, "limit": 10})["turns"][0]
    assert j["dashboardId"] == did and j["analysisId"] == "" and j["usage"]["steps"] == 2


def test_person_unticks_lines_or_refuses_with_a_comment(mk):
    svc, proj, did = mk([change(*BUILD), say(), change(add(), add("По регионам", dims=["region"])), change(add("По регионам", dims=["region"]), cid="d2"), say()])
    turn = ask(svc, proj, did)
    wait(svc, turn, "waiting")
    svc.op("agent.decide", {"project": proj, "turn": turn["id"], "accept": True, "skip": ["c2", "c4"]})
    done(svc, turn)
    d = get(svc, proj, did)
    assert [x["title"] for x in d["tiles"]] == ["Выручка"] and not d["pages"]  # страница без плиток не добавлена
    assert "skipped_by_person" in results(proj, turn)[0]
    turn = ask(svc, proj, did, "Добавь ещё")
    wait(svc, turn, "waiting")
    svc.op("agent.decide", {"project": proj, "turn": turn["id"], "accept": False, "text": "только регионы"})
    t = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == turn["id"] and len(e["turn"].get("boards", [])) == 2 and e["turn"]["status"] == "waiting", 60)["turn"]
    assert [b["state"] for b in t["boards"]] == ["declined", "proposed"]  # после отказа и одно изменение ждёт согласия
    assert "только регионы" in results(proj, turn)[0]
    svc.op("agent.decide", {"project": proj, "turn": turn["id"], "accept": True})
    assert done(svc, turn)["boards"][1]["state"] == "applied" and len(get(svc, proj, did)["tiles"]) == 2


def test_one_change_applies_at_once_and_undo_keeps_what_the_person_did_later(mk):
    svc, proj, did = mk([change({"op": "change_tile", "tile": "t1", "dims": ["region"], "grain": "none"}), say(), change({"op": "change_tile", "tile": "t1", "type": "pie"}), say()])
    for title in ("Выручка", "Ещё"):
        svc.op("dashboard.tile", {"project": proj, "dashboard": did, "pick": pick(), "title": title}, timeout=120)
    before = get(svc, proj, did)["tiles"][0]
    turn = ask(svc, proj, did, "Разбей по регионам", tile="t1")
    t = done(svc, turn)
    assert t["boards"][0]["state"] == "applied" and t["boards"][0]["items"][0]["was"]["type"] == "number"
    d = get(svc, proj, did)
    a, b = d["tiles"]
    assert a["pick"]["dims"] == ["region"] and a["chart"]["type"] == "bar" and a["state"] == "clean" and a["title"] == "Выручка"
    assert b["pick"]["dims"] == [] and b["title"] == "Ещё"
    first = turn
    turn = ask(svc, proj, did, "Сделай кругом", tile="t1")
    done(svc, turn)
    assert get(svc, proj, did)["tiles"][0]["chart"]["type"] == "pie"
    svc.op("agent.undo", {"project": proj, "dashboard": did, "turn": turn["id"]})
    assert get(svc, proj, did)["tiles"][0]["chart"]["type"] == "bar"
    # человек переименовал плитку и убрал соседнюю: отмена первого ответа возвращает данные, а его правки остаются
    d = get(svc, proj, did)
    keep = ("id", "stepId", "analysisId", "title", "at", "params", "ignores", "view")
    svc.op("dashboard.save", {"project": proj, "dashboard": did, "tiles": [{**{k: d["tiles"][0].get(k) for k in keep}, "title": "Моя выручка"}]})
    r = svc.op("agent.undo", {"project": proj, "dashboard": did, "turn": first["id"]})
    (x,) = r["dashboard"]["tiles"]
    assert x["title"] == "Моя выручка" and x["pick"]["dims"] == [] and x["chart"]["type"] == "number" and x["stepId"] == before["stepId"]
    assert "kept" not in r["turn"]["boards"][0]


def test_undo_keeps_a_tile_of_the_reply_that_the_person_changed(mk):
    svc, proj, did = mk([change(add(), add("По регионам", dims=["region"])), say()])
    turn = ask(svc, proj, did)
    wait(svc, turn, "waiting")
    svc.op("agent.decide", {"project": proj, "turn": turn["id"], "accept": True})
    done(svc, turn)
    svc.op("dashboard.tile", {"project": proj, "dashboard": did, "tile": "t2", "type": "pie"}, timeout=60)
    r = svc.op("agent.undo", {"project": proj, "dashboard": did, "turn": turn["id"]})
    assert [t["id"] for t in r["dashboard"]["tiles"]] == ["t2"] and r["turn"]["boards"][0]["kept"] == ["По регионам"]
    assert [p["name"] for p in r["dashboard"]["params"]] == ["period"]  # период нужен оставшейся плитке


def test_wrong_changes_are_refused_whole_with_reasons(mk):
    bad = change(add("Выручка 5000"), add("Сумма регионов", measures=[{"column": "region", "agg": "sum"}]), add("Круг", type="pie"), {"op": "move_tile", "tile": "t9", "page": "Нет"},
                 {"op": "add_page", "title": "Вторая"}, {"op": "change_tile", "tile": "t1", "compare": "year"}, {"op": "change_tile", "tile": "t1", "measures": [{"agg": "count"}]},
                 add("Нет таблицы", table="nope"))
    svc, proj, did = mk([bad, change(add("Хорошая")), say("Всего 5000."), say("Добавил.")])
    svc.op("dashboard.tile", {"project": proj, "dashboard": did, "pick": pick(date=None, dims=["region"]), "title": "Моя"}, timeout=120)
    turn = ask(svc, proj, did, "Добавь плитку")
    t = done(svc, turn)
    first = results(proj, turn)[0]
    assert first.startswith('{"ok":false') and "nope" in first  # таблицы проверяются до остального
    d = get(svc, proj, did)
    assert [x["title"] for x in d["tiles"]] == ["Моя", "Хорошая"] and not d["pages"]
    assert t["status"] == "answered" and t["answer"]["text"] == "Добавил."  # число без ссылки в ответ не прошло


def test_each_reason_is_named(mk):
    bad = change(add("Выручка 5000"), add("Сумма регионов", measures=[{"column": "region", "agg": "sum"}]), add("Круг", type="pie"), {"op": "move_tile", "tile": "t9", "page": "Нет"},
                 {"op": "change_tile", "tile": "t1", "compare": "year"}, {"op": "change_tile", "tile": "t1", "measures": [{"agg": "count"}]}, {"op": "set_period", "start": "2025-02-30", "end": "2025-03-01"},
                 {"op": "add_page", "title": "Вторая"})
    svc, proj, did = mk([bad, say("Не вышло.")])
    svc.op("dashboard.tile", {"project": proj, "dashboard": did, "pick": pick(date=None, dims=["region"]), "title": "Моя"}, timeout=120)
    turn = ask(svc, proj, did, "Добавь плитку")
    done(svc, turn)
    body = json.loads(results(proj, turn)[0].split("\n")[2])
    assert [p["change"] for p in body["problems"]] == [1, 2, 3, 4, 5, 6, 7]
    assert "5000" in body["problems"][0]["message"] and "number" in body["problems"][2]["fix"] and body["tables"]["sales"]["measures"]["amount"]
    d = get(svc, proj, did)
    assert len(d["tiles"]) == 1 and not d["pages"] and d["params"] == []


def test_tile_from_a_checked_query_and_period(mk):
    q = {"calls": [{"id": "q1", "name": "query_run", "arguments": {"sql": "SELECT region, sum(amount) * 1.0 / count(*) AS per_row FROM main.sales WHERE day >= {{period.start}} AND day < {{period.end}} GROUP BY region"}}]}
    svc, proj, did = mk([q, change({"op": "add_tile", "title": "Средний чек", "result": "{{x}}", "type": "bar", "x": "region", "y": ["per_row"]}), say(),
                         change({"op": "set_period", "start": "2024-01-01", "end": "2024-12-31"}), say()])
    script = json.loads((svc.root / "script.json").read_text(encoding="utf-8"))
    script[1]["calls"][0]["arguments"]["changes"][0]["result"] = "r-0001"
    (svc.root / "script.json").write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    assert "error" not in svc.job(svc.op("dashboard.options", {"project": proj, "source": "local", "table": "sales"})["job"], 300)  # изученная таблица: период по её датам
    svc.op("dashboard.tile", {"project": proj, "dashboard": did, "pick": pick(), "title": "Выручка"}, timeout=120)
    turn = ask(svc, proj, did, "Добавь средний чек по регионам")
    t = done(svc, turn)
    x = get(svc, proj, did)["tiles"][1]
    assert t["boards"][0]["state"] == "applied" and x["chart"]["type"] == "bar" and x["ownSql"] and x["params"] == {"period": "period"} and x["result"]["rows"] == 3
    turn = ask(svc, proj, did, "Покажи прошлый год")
    t = done(svc, turn)
    assert t["boards"][0]["items"][0]["period"] == {"start": "2024-01-01", "end": "2024-12-31"}
    d = get(svc, proj, did)
    assert d["params"][0]["value"]["end"] == "2025-01-01" and float(d["tiles"][0]["preview"][0][0]) == 60.0 and not d["tiles"][1]["stale"]


def test_remove_needs_consent_move_makes_a_page_and_stop_discards_the_proposal(mk):
    svc, proj, did = mk([change({"op": "remove_tile", "tile": "t1"}), change({"op": "add_page", "title": "Вторая"}, {"op": "move_tile", "tile": "t2", "page": "Вторая"}), say()])
    for title in ("Первая", "Другая"):
        svc.op("dashboard.tile", {"project": proj, "dashboard": did, "pick": pick(), "title": title}, timeout=120)
    turn = ask(svc, proj, did, "Убери первую")
    wait(svc, turn, "waiting")
    t = svc.op("agent.stop", {"project": proj, "turn": turn["id"]})
    assert t["status"] == "stopped" and t["boards"][0]["state"] == "discarded" and len(get(svc, proj, did)["tiles"]) == 2
    turn = ask(svc, proj, did, "Вынеси на вторую страницу", tile="t2")
    t = done(svc, turn)
    d = get(svc, proj, did)
    assert t["boards"][0]["state"] == "applied" and [x["page"] for x in d["tiles"]] == ["p1", "p2"] and d["tiles"][1]["at"]["y"] == 0
    r = svc.op("agent.undo", {"project": proj, "dashboard": did, "turn": turn["id"]})
    assert r["dashboard"]["pages"] == [] and [x["at"]["x"] for x in r["dashboard"]["tiles"]] == [0, 3]


def test_a_tile_added_while_the_person_was_editing_is_not_erased(mk):
    svc, proj, did = mk([change(add("Новая")), say()])
    svc.op("dashboard.tile", {"project": proj, "dashboard": did, "pick": pick(date=None), "title": "Моя"}, timeout=120)
    old = get(svc, proj, did)["tiles"][0]
    done(svc, ask(svc, proj, did, "Добавь"))
    mine = {k: old.get(k) for k in ("id", "stepId", "analysisId", "at", "params", "ignores", "view")}
    svc.op("dashboard.save", {"project": proj, "dashboard": did, "tiles": [{**mine, "title": "Моя правка"}], "params": [], "known": ["t1"]})
    d = get(svc, proj, did)
    assert [x["title"] for x in d["tiles"]] == ["Моя правка", "Новая"] and d["tiles"][1]["result"] and not d["tiles"][1]["stale"]
    svc.op("dashboard.save", {"project": proj, "dashboard": did, "tiles": [{**mine, "title": "Моя правка"}], "params": [], "known": ["t1", "t2"]})
    assert len(get(svc, proj, did)["tiles"]) == 1  # увиденную плитку человек убрал сам


def test_the_model_sees_the_dashboard_without_values_and_a_question_is_answered_with_references(mk):
    svc, proj, did = mk([{"calls": [{"id": "q1", "name": "query_run", "arguments": {"sql": "SELECT sum(amount) AS total FROM main.sales"}}]},
                         {"text": json.dumps({"blocks": [{"text": "Всего {{n1}}.", "refs": {"n1": {"result": "r-0001", "column": "total"}}}], "assumptions": [], "not_done": []}, ensure_ascii=False)}])
    svc.op("dashboard.tile", {"project": proj, "dashboard": did, "pick": pick(dims=["region"]), "title": "Топ-7 регионов"}, timeout=120)
    turn = ask(svc, proj, did, "Сколько всего?", tile="t1")
    t = done(svc, turn)
    assert t["answer"]["refs"]["n1"]["display"] and "boards" not in t
    sent = svc.call("journal.sent", {"project": proj, "turn": turn["id"]})[0]["content"]
    assert "[дашборд]" in sent and "Топ-7 регионов" in sent and '"selected":true' in sent and "Север" not in sent.split("[дашборд]")[1]
    for bad in ({"dashboard": did, "analysis": "x"}, {}, {"dashboard": did, "attach": [{"kind": "step", "id": "s1"}]}):
        with pytest.raises(RpcFailure):
            svc.op("agent.start", {"project": proj, "text": "?", "mode": "work", "attach": [], **bad})


def test_a_restart_while_waiting_leaves_nothing_applied_and_undo_survives_it(mk):
    svc, proj, did = mk([change(add("Первая")), say(), change(add("А"), add("Б", dims=["region"]))])
    first = ask(svc, proj, did)
    done(svc, first)
    turn = ask(svc, proj, did, "Ещё")
    wait(svc, turn, "waiting")
    svc.kill()
    svc.restart()
    svc.call("project.open", {"path": proj})
    a, b = svc.call("agent.turns", {"project": proj, "dashboard": did})
    assert (a["status"], b["status"]) == ("answered", "stopped") and b["boards"][0]["state"] == "discarded"
    assert [t["title"] for t in get(svc, proj, did)["tiles"]] == ["Первая"]
    r = svc.op("agent.undo", {"project": proj, "dashboard": did, "turn": first["id"]})
    assert r["dashboard"]["tiles"] == [] and "_undo" not in r["turn"]


def test_a_period_can_be_set_on_an_empty_dashboard_before_its_tiles(mk):
    """Модель ставит период первым: прежде это отклонялось, пока нет плитки с датой, и весь список приходилось слать заново."""
    svc, proj, did = mk([change({"op": "set_period", "start": "2024-01-01", "end": "2024-12-31"}, add("Продажи")), say()])
    turn = ask(svc, proj, did, "Собери дашборд за год")
    t = wait(svc, turn, "waiting")
    assert t["boards"][0]["items"][0]["period"] == {"start": "2024-01-01", "end": "2024-12-31"}
    svc.op("agent.decide", {"project": proj, "turn": turn["id"], "accept": True})
    done(svc, turn)
    d = get(svc, proj, did)
    assert [x["title"] for x in d["tiles"]] == ["Продажи"] and [p["name"] for p in d["params"]] == ["period"]
    assert d["params"][0]["value"]["start"] == "2024-01-01" and d["params"][0]["value"]["end"] == "2025-01-01"


def test_the_model_can_name_the_columns_and_a_number_in_a_label_is_refused(mk):
    """Подписи даёт модель словами человека: на графике больше нет технических имён; настоящая колонка остаётся в виде."""
    q = {"calls": [{"id": "q1", "name": "query_run", "arguments": {"sql": "SELECT region, sum(amount) AS amt_sum FROM main.sales GROUP BY region"}}]}
    tile = {"op": "add_tile", "title": "По регионам", "result": "r-0001", "type": "bar", "x": "region", "y": ["amt_sum"]}
    svc, proj, did = mk([q, change({**tile, "names": [{"column": "amt_sum", "label": "Рост на 87 %"}]}), change({**tile, "names": [{"column": "amt_sum", "label": "Выручка"}]}, cid="d2"),
                         change({"op": "change_tile", "tile": "t1", "names": [{"column": "region", "label": "Регион"}]}, cid="d3"), say()])
    turn = ask(svc, proj, did)
    done(svc, turn)
    assert '"error"' in results(proj, turn)[1] and "87" in results(proj, turn)[1]
    [x] = get(svc, proj, did)["tiles"]
    assert x["chart"]["y"] == ["amt_sum"] and x["chart"]["look"]["names"] == {"amt_sum": "Выручка", "region": "Регион"}


def test_a_person_answer_to_the_programs_question_is_saved_to_knowledge(tmp_path):
    """Вопрос программы, заданный в разговоре: слова и варианты её, ответ остаётся в знаниях, и второй раз не спросят."""
    from analyst.knowledge.answers import question_id

    qid = question_id("main_date", "main.plant")
    items = [{"calls": [{"id": "q1", "name": "query_run", "arguments": {"sql": "SELECT sum(volume) AS v FROM main.plant"}}]},
             {"calls": [{"id": "b1", "name": "table_describe", "arguments": {"table": "main.plant"}}]},
             {"calls": [{"id": "a0", "name": "ask_user", "arguments": {"question": "Что это?", "options": ["Да", "Нет"], "affects": "сумма", "about": "нет-такого"}}]},
             {"calls": [{"id": "a1", "name": "ask_user", "arguments": {"question": "Что это?", "options": ["Да", "Нет"], "affects": "сумма", "about": qid}}]}, say()]
    svc = Service(tmp_path, write_script(tmp_path, items))
    try:
        proj = svc.op("project.create", {"name": "Чат", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})["path"]
        rows = [f"{i};2024-{1 + i % 12:02d}-{1 + i % 27:02d};2024-{1 + i % 12:02d}-{2 + i % 27:02d};{(i * 37) % 900}" for i in range(1, 301)]
        f = write_csv(tmp_path / "plant.csv", rows, header="doc;ordered;shipped;volume")
        insp = svc.call("file.inspect", {"path": str(f)}, timeout=120)
        svc.op("file.import", {"project": proj, **spec(insp, "plant")}, timeout=300)
        did = svc.op("dashboard.create", {"project": proj, "title": "Цеха"})["id"]
        turn = ask(svc, proj, did, "Сколько всего?")
        t = wait(svc, turn, "waiting", "answered", "declined", "error", timeout=60)
        assert t["status"] == "waiting", (t["reason"], results(proj, turn), [(q["id"], q["text"]) for q in svc.call("knowledge.list", {"project": proj})["questions"]], qid)
        assert t["question"]["text"] != "Что это?" and len(t["question"]["options"]) >= 2, t["question"]
        pick_ = next(o for o in t["question"]["options"] if "shipped" in o["label"])
        svc.op("agent.answer", {"project": proj, "turn": turn["id"], "option": pick_["id"]})
        done(svc, turn)
        got = results(proj, turn)
        assert "open_questions" in got[1] and qid in got[1]  # модель видит вопрос там же, где читает таблицу
        assert "not_found" in got[2] and '"saved"' in got[3]
        kn = svc.call("knowledge.list", {"project": proj})
        assert next(q for q in kn["questions"] if q["id"] == qid)["answer"]
    finally:
        svc.close()
