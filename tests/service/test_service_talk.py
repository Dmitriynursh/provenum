"""0.6.0: черновик ответа, память разговора, исправленный вопрос, имя модели, очередь ответов. Живых вызовов нет."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_service_agent import answer, finish, mk, qcall, setup  # noqa: F401

from analyst.agent.answer import AllowedNumbers
from analyst.service.talk import draft_view, history, note_view

Q = AllowedNumbers.from_question("топ-5 за 2024 год")


@pytest.mark.parametrize("raw, shown", [
    ('{"blocks":[{"text":"Всего {{n1}} штук, доля 37,5 %","refs":{}}]}', "Всего {{}} штук, доля {{}} %"),
    ('{"blocks":[{"text":"Всего {{n', "Всего"),
    ('{"blocks":[{"text":"Всего {{n1}', "Всего"),
    ('{"blocks":[{"text":"Всего 12', "Всего"),
    ('{"blocks":[{"text":"Строка\\u04', "Строка"),
    ('{"blocks":[{"text":"топ-5 за 2024 год"},{"text":"ещё"}', "топ-5 за 2024 год\n\nещё"),
    ('{"blo', ""),
    ('```json\n{"declined":"нет таких данных', "нет таких данных"),
    ("Смотрю таблицы, их 14 штук", "Смотрю таблицы, их {{}} штук"),
    ("Выросло в двадцать раз ", "Выросло в {{}} раз"),
])
def test_draft_never_shows_an_unchecked_number(raw, shown):
    assert draft_view(raw, Q) == shown


def test_note_is_not_the_answer():
    assert note_view(' {"blocks":[{"text":"итог"}]}', Q) == "" and note_view("Смотрю продажи", Q) == "Смотрю продажи"


def turn(folder: Path, n: int, **over) -> None:
    data = {"id": f"t{n}", "text": f"вопрос {n}", "status": "answered", "startedAt": f"2026-01-01T00:00:{n:02d}Z", "_level": 2,
            "answer": {"text": "Лидирует север: {{n1}}", "refs": {"n1": {"column": "total", "display": "125", "unit": "шт"}}},
            "activity": [{"kind": "query", "status": "done", "detail": "SELECT region, sum(x) AS total FROM t"}], **over}
    folder.mkdir(exist_ok=True)
    (folder / f"t{n}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_history_shows_only_what_the_model_may_see_now(tmp_path):
    d = tmp_path / "turns"
    for n in range(1, 9):
        turn(d, n)
    items, questions = history(d, "t8", "", 2, set())
    assert questions == [f"вопрос {n}" for n in range(2, 8)] and items[-1]["answer"] == "Лидирует север: 125 шт"
    assert ["sql" in i for i in items] == [False] * 4 + [True] * 2
    assert all(set(i) == {"question", "status"} for i in history(d, "t8", "", 1, set())[0])  # уровень понизили: значений больше нет
    assert all("answer" not in i for i in history(d, "t8", "", 3, {"region"})[0][-2:])  # колонку скрыли
    turn(d, 7, replaces="t6")
    assert history(d, "t8", "t7", 2, set())[1][-1] == "вопрос 5"  # t7 исправлял t6: из памяти уходят оба
    turn(d, 7, replaces="t6", _level=None)
    items, questions = history(d, "t8", "", 2, set())
    assert questions[-2:] == ["вопрос 5", "вопрос 7"] and "answer" not in items[-1]  # ход старой версии: уровень неизвестен
    turn(d, 7, status="running")
    assert history(d, "t8", "", 2, set())[1][-1] == "вопрос 6"


def ask(svc, p, a, text, **over):
    t = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": text, "mode": "ask", "attach": [], **over})
    return t, finish(svc, t)


ONE = {"calls": [qcall("SELECT count(*) AS n FROM public.customers")], "text": "Считаю, их 77", "stream": ["Считаю", "Считаю, их 77"]}


def test_second_question_remembers_the_first(mk, tmp_path):  # noqa: F811
    end = answer("Всего {{n1}} клиентов", n1={"result": "{{LAST}}", "column": "n"})
    svc = mk([ONE, {"text": end, "stream": [end[:30], end[:60]]}, {**ONE, "stream": []}, {"text": end}, {**ONE, "stream": []}, {"text": end}])
    p, a = setup(svc, tmp_path)
    t1, first = ask(svc, p, a, "Сколько клиентов?")
    assert first["status"] == "answered", first["reason"]
    drafts = [e["text"] for e in svc.events if e["type"] == "agent.text" and e.get("draft")]
    assert "Считаю" in drafts and "Считаю, их" in drafts and not any("77" in d for d in drafts)
    assert next(x for x in first["activity"] if x["kind"] == "think")["note"] == "Считаю, их {{}}"
    t2, second = ask(svc, p, a, "А теперь ещё раз", replaces=t1["id"])
    assert second["replaces"] == t1["id"]
    _, third = ask(svc, p, a, "И снова")
    sent = lambda t: svc.call("journal.sent", {"project": p["path"], "turn": t["id"]})[0]["content"]  # noqa: E731
    assert "[разговор]" not in sent(t1) and "[разговор]" not in sent(t2)  # исправленный вопрос модель прежним ответом не путает
    last = sent(third)
    assert "[разговор]" in last and "А теперь ещё раз" in last and "Сколько клиентов?" not in last and '"answer":"Всего ' in last
    saved = svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})["conversation"]
    assert [x["id"] for x in saved] == [t1["id"], t2["id"], third["id"]] and not any("_level" in x for x in saved)
    bad = svc.raw("agent.start", {"project": p["path"], "analysis": a["id"], "text": "x", "mode": "ask", "attach": [], "replaces": "t-нет", "opId": "r1"})
    assert bad["error"]["data"]["code"] == "conflict"


def test_waiting_for_another_answer_is_visible(mk, tmp_path):  # noqa: F811
    end = answer("Всего {{n1}}", n1={"result": "{{LAST}}", "column": "n"})
    svc = mk([{"sleep": 2}, {**ONE, "stream": []}, {"text": end}, {**ONE, "stream": []}, {"text": end}])
    p, a = setup(svc, tmp_path)
    b = svc.op("analysis.create", {"project": p["path"], "title": "Другой"})
    go = lambda x: svc.op("agent.start", {"project": p["path"], "analysis": x["id"], "text": "Сколько?", "mode": "ask", "attach": []})  # noqa: E731
    t1, t2 = go(a), go(b)
    svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == t2["id"] and any(x["id"] == "queue" for x in e["turn"]["activity"]), 10)
    assert finish(svc, t1)["status"] == "answered"
    done = finish(svc, t2)
    assert done["status"] == "answered" and not any(x["id"] == "queue" for x in done["activity"])


def test_question_to_the_person_does_not_hold_other_answers(mk, tmp_path):  # noqa: F811
    end = answer("Всего {{n1}}", n1={"result": "{{LAST}}", "column": "n"})
    ask_it = {"calls": [{"id": "q1", "name": "ask_user", "arguments": {"question": "Какой период?", "options": ["Месяц", "Год"], "affects": "период"}}]}
    svc = mk([ask_it, {**ONE, "stream": []}, {"text": end}, {**ONE, "stream": []}, {"text": end}])
    p, a = setup(svc, tmp_path)
    b = svc.op("analysis.create", {"project": p["path"], "title": "Другой"})
    t1 = svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Сколько?", "mode": "ask", "attach": []})
    ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == t1["id"] and e["turn"]["status"] == "waiting", 30)
    _, second = ask(svc, p, b, "Сколько?")
    assert second["status"] == "answered"  # первый всё ещё ждёт человека
    svc.op("agent.answer", {"project": p["path"], "turn": t1["id"], "option": ev["turn"]["question"]["options"][0]["id"]})
    done = finish(svc, t1)
    assert done["status"] == "answered" and done["question"] is None and not any(x["id"] == "queue" for x in done["activity"])
    # остановка хода, который ждёт человека, очередь не ломает
    svc2 = mk([ask_it, {**ONE, "stream": []}, {"text": end}])
    p2, a2 = setup(svc2, tmp_path / "two")
    t3 = svc2.op("agent.start", {"project": p2["path"], "analysis": a2["id"], "text": "Сколько?", "mode": "ask", "attach": []})
    svc2.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["status"] == "waiting", 30)
    svc2.op("agent.stop", {"project": p2["path"], "turn": t3["id"]})
    assert finish(svc2, t3)["status"] == "stopped" and ask(svc2, p2, a2, "Ещё раз")[1]["status"] == "answered"


def test_explanation_without_a_calculation(mk, tmp_path):  # noqa: F811
    talk = lambda text: json.dumps({"talk_only": True, "blocks": [{"text": text}], "assumptions": [], "not_done": []}, ensure_ascii=False)  # noqa: E731
    svc = mk([{"text": talk("Взял дату заказа: так записано в правилах проекта.")}, {"text": talk("Клиентов 77.")}, {"text": talk("Клиентов 77.")},
              {**ONE, "stream": []}, {"text": talk("Клиентов стало больше.")}, {"text": answer("Всего {{n1}}", n1={"result": "{{LAST}}", "column": "n"})}])
    p, a = setup(svc, tmp_path)
    done = ask(svc, p, a, "Почему ты взял эту дату?", mode="work")[1]
    assert done["status"] == "answered" and done["answer"]["talkOnly"] is True
    assert not [s for s in svc.call("analysis.get", {"project": p["path"], "analysis": a["id"]})["steps"] if s["kind"] == "text"]
    bad = ask(svc, p, a, "А сколько клиентов?")[1]
    assert "77" not in json.dumps([bad["answer"], bad["reason"]], ensure_ascii=False)  # число без расчёта не показано
    counted = ask(svc, p, a, "Стало больше?")[1]
    assert counted["status"] == "answered" and "talkOnly" not in counted["answer"] and counted["answer"]["refs"]


def test_today_follows_the_project_time_zone(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from analyst.service.build_svc import today_in as build_today
    from analyst.service.presets import today_in

    now = datetime.now(timezone.utc)
    assert today_in("Pacific/Kiritimati") == build_today("Pacific/Kiritimati") == (now + timedelta(hours=14)).date()
    assert today_in("Etc/GMT+12") == (now - timedelta(hours=12)).date()
