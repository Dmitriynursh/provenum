"""Цикл на записанных ответах: обычный ход, обрыв, мусор, обрезанный вызов, круг, предел, воспроизведение."""

from __future__ import annotations

import json
from decimal import Decimal

from agent_stubs import GROUPED, PLAIN, call, final, reply
from agent_support import run

from analyst.agent.journal import read_journal
from analyst.contracts import ModelReply, ToolCall, TurnLimits, TurnStatus, Usage
from analyst.models import ModelConnectionError, ModelProtocolError

ANSWER = json.dumps(
    {
        "blocks": [
            {
                "text": "Закупки у {{e1}} составили {{n1}}.",
                "refs": {
                    "e1": {"result": "r-0001", "column": "supplier", "key": {"supplier": "Альфа"}},
                    "n1": {"result": "r-0001", "column": "total", "key": {"supplier": "Альфа"}},
                },
            }
        ],
        "assumptions": ["Период по дате заказа"],
        "not_done": [],
    },
    ensure_ascii=False,
)


def normal_script() -> list:
    return [
        reply(call("source_search", "c1", query="закуп")),
        reply(call("query_run", "c2", sql=GROUPED)),
        final(ANSWER),
    ]


def kinds(path) -> list[str]:
    return [r["kind"] for r in read_journal(path)]


def test_normal_turn(rig):
    r = rig(normal_script())
    result = r.ask()
    assert result.status is TurnStatus.ANSWERED, result.reason
    assert result.usage.steps == 3
    assert result.answer is not None
    (alpha, total) = result.answer.values
    assert alpha.value == "Альфа"
    assert total.value == Decimal("1200.50")
    assert total.passport.result == "r-0001"
    ks = kinds(result.journal)
    assert ks[0] == "turn.start" and ks[-1] == "turn.end"
    assert ks.count("model.sent") == 3 == ks.count("model.response") == ks.count("model.call")
    assert ks.count("tool.call") == 2 == ks.count("tool.result")
    assert "check" in ks and "answer.check" in ks and "versions" in ks


def test_journal_matches_what_was_sent(rig):
    r = rig(normal_script())
    result = r.ask()
    sent = [x for x in read_journal(result.journal) if x["kind"] == "model.sent"]
    assert len(sent) == r.gateway.calls
    # tool.result в журнале побайтно совпадает с тем, что ушло в следующий шаг
    results = [x["content"] for x in read_journal(result.journal) if x["kind"] == "tool.result"]
    last_tools = [m["content"] for m in sent[-1]["messages"] if m["role"] == "tool"]
    assert last_tools == results


def test_history_is_append_only_between_steps(rig):
    r = rig(normal_script())
    result = r.ask()
    sent = [x for x in read_journal(result.journal) if x["kind"] == "model.sent"]
    assert len(sent) == 3
    assert len({s["system"] for s in sent}) == 1
    assert len({json.dumps(s["tools"], ensure_ascii=False) for s in sent}) == 1
    for prev, nxt in zip(sent, sent[1:]):
        n = len(prev["messages"])
        assert nxt["messages"][:n] == prev["messages"]  # прошлое не меняется вообще
        assert len(nxt["messages"]) > n
        assert json.dumps(nxt["messages"][:n], ensure_ascii=False) == json.dumps(prev["messages"], ensure_ascii=False)
    first = sent[0]["messages"][0]["content"]
    assert "Сегодня: 2026-12-25" in first and "Пределы хода" in first
    assert all("Сегодня" not in m["content"] for s in sent for m in s["messages"][1:] if isinstance(m["content"], str))
    tools = [t["name"] for t in sent[0]["tools"]]
    assert tools == ["project_search", "source_search", "table_describe", "column_profile", "query_run", "result_read", "ask_user", "plan_update"]


def test_connection_break_is_retried(rig):
    r = rig([ModelConnectionError(), *normal_script()])
    result = r.ask()
    assert result.status is TurnStatus.ANSWERED
    assert r.sleeps == [0.5]
    ks = kinds(result.journal)
    assert ks.count("error") == 1 and ks.count("model.sent") == 4  # ушло и при неудачной попытке


def test_connection_break_gives_up(rig):
    r = rig([ModelConnectionError()] * 3, model_retries=2)
    result = r.ask()
    assert result.status is TurnStatus.ERROR
    assert "модель недоступна" in result.reason
    assert r.sleeps == [0.5, 1.0]


def test_protocol_error_is_not_retried(rig):
    r = rig([ModelProtocolError("битый ответ"), *normal_script()])
    result = r.ask()
    assert result.status is TurnStatus.ERROR
    assert r.sleeps == []


def test_garbage_then_recovers(rig):
    r = rig([final("ёлки-палки, {не json"), *normal_script()])
    result = r.ask()
    assert result.status is TurnStatus.ANSWERED
    remarks = [x for x in read_journal(result.journal) if x["kind"] == "answer.check"]
    assert remarks[0]["outcome"] == "rejected" and remarks[0]["malformed"] is True


def test_garbage_forever_stops(rig):
    # правила 1 (старые записи): три разобранных мусора подряд — ошибка хода
    r = rig([final("мусор")] * 5, max_invalid_replies=3, rules=1)
    result = r.ask()
    assert result.status is TurnStatus.ERROR
    assert r.gateway.calls == 3


def test_two_rejected_finals_end_in_an_honest_refusal_not_in_burned_turn(rig):
    r = rig([final("мусор")] * 5, max_invalid_replies=3)
    result = r.ask()
    assert result.status is TurnStatus.DECLINED
    assert r.gateway.calls == 2  # второй отказ подряд закрывает ход, а не сжигает пределы
    assert "не в том виде" in result.reason


def test_truncated_call_is_not_executed(rig):
    cut = reply(call("query_run", "c9", sql="SELECT"), stop="max_tokens")
    r = rig([cut, *normal_script()])
    result = r.ask()
    assert result.status is TurnStatus.ANSWERED
    assert len(r.executor.queries) == 1  # только настоящий запрос
    sent = [x for x in read_journal(result.journal) if x["kind"] == "model.sent"]
    assert "оборван по длине" in sent[1]["messages"][-1]["content"]
    # оборванный вызов не оставляет вызов без результата в истории
    assert all("tool_calls" not in m for m in sent[1]["messages"])


def test_truncated_text_answer(rig):
    cut = ModelReply('{"blocks": [', (), "max_tokens", Usage())
    r = rig([cut, *normal_script()])
    result = r.ask()
    assert result.status is TurnStatus.ANSWERED
    sent = [x for x in read_journal(result.journal) if x["kind"] == "model.sent"]
    assert "оборван по длине" in sent[1]["messages"][-1]["content"]


def test_walking_in_circles(rig):
    same = reply(call("source_search", "c1", query="закуп"))
    r = rig([same, same, same, same, same, same])
    result = r.ask()
    assert result.status is TurnStatus.LIMIT
    assert "по кругу" in result.reason
    results = [x for x in read_journal(result.journal) if x["kind"] == "tool.result"]
    assert [x["by"] for x in results[:3]] == ["tool", "tool", "loop"]
    assert json.loads(results[2]["content"])["error"]["code"] == "loop"
    assert r.executor.queries == [] and result.answer is not None and result.answer.values == ()


def test_third_identical_query_does_not_hit_database(rig):
    q = reply(call("query_run", sql=GROUPED))
    r = rig([q, q, q, q])
    result = r.ask(limits=TurnLimits(steps=4))
    assert len(r.executor.queries) == 2
    assert result.status is TurnStatus.LIMIT


def test_step_limit_returns_what_was_done(rig):
    r = rig([reply(call("query_run", sql=GROUPED)), reply(call("source_search", query="a"))])
    result = r.ask(limits=TurnLimits(steps=2))
    assert result.status is TurnStatus.LIMIT
    assert result.answer is not None
    assert any("r-0001" in line for line in result.answer.not_done)
    assert r.gateway.calls == 2
    assert read_journal(result.journal)[-1]["kind"] == "turn.end"


def test_money_token_and_time_limits(rig):
    assert rig([reply(call("source_search", query="a"))]).ask(limits=TurnLimits(money=Decimal("0.01"))).reason.endswith("деньги")
    assert rig([reply(call("source_search", query="a"))]).ask(limits=TurnLimits(tokens=100)).reason.endswith("токены")
    r = rig([reply(call("source_search", query="a"))] * 3)
    r.tick_step = 400.0
    assert r.ask().reason.endswith("время")


def test_low_remaining_is_announced_in_tail(rig):
    r = rig([reply(call("source_search", query=q)) for q in "abcd"] + [final("мусор")])
    result = r.ask(limits=TurnLimits(steps=5))
    sent = [x for x in read_journal(result.journal) if x["kind"] == "model.sent"]
    assert "Пределы на исходе" not in sent[0]["messages"][-1]["content"]
    assert "Пределы на исходе" in sent[-1]["messages"][-1]["content"]


def test_unknown_tool_and_bad_arguments(rig):
    r = rig(
        [
            reply(call("rm_rf", "a", path="/")),
            reply(call("table_describe", "b")),
            reply(call("result_read", "c", ref="r-9", limit=500)),
            reply(call("query_run", "d", sql=GROUPED, extra=1)),
            final("мусор"),
        ]
    )
    result = r.ask(limits=TurnLimits(steps=5))
    codes = [json.loads(x["content"])["error"]["code"] for x in read_journal(result.journal) if x["kind"] == "tool.result"]
    assert codes == ["unknown_tool", "bad_arguments", "bad_arguments", "bad_arguments"]
    assert r.executor.queries == []


def test_plan_update_stays_in_history_only(rig):
    plan = reply(call("plan_update", steps=[{"text": "найти таблицу", "status": "doing"}]))
    r = rig([plan, final("мусор")])
    result = r.ask(limits=TurnLimits(steps=2))
    sent = [x for x in read_journal(result.journal) if x["kind"] == "model.sent"]
    assert sent[1]["messages"][1]["tool_calls"][0]["arguments"]["steps"][0]["text"] == "найти таблицу"
    assert not any("Открытый шаг" in str(m["content"]) for m in sent[1]["messages"])


def test_limit_notice_is_appended_once_and_kept(rig):
    r = rig([reply(call("source_search", query=q)) for q in "abcdefghi"] + [final("мусор")])
    result = r.ask(limits=TurnLimits(steps=10))
    sent = [x for x in read_journal(result.journal) if x["kind"] == "model.sent"]
    counts = [sum("[остаток пределов]" in str(m["content"]) for m in s["messages"]) for s in sent]
    assert counts[0] == 0 and counts[-1] == 2 and counts == sorted(counts)  # 20 % и 10 %, обратно не убираются


def test_thinking_blocks_are_kept_in_history_unchanged(rig):
    raw1 = (
        {"type": "thinking", "thinking": "", "signature": "SIG-1"},
        {"type": "tool_use", "id": "c1", "name": "source_search", "input": {"query": "закуп"}},
    )
    raw2 = (
        {"type": "redacted_thinking", "data": "ENC"},
        {"type": "thinking", "thinking": "", "signature": "SIG-2"},
        {"type": "text", "text": "{}"},
    )
    first = ModelReply("", (ToolCall("c1", "source_search", {"query": "закуп"}),), "tool_use", Usage(input_tokens=10), raw1)
    second = ModelReply("мусор", (), "end_turn", Usage(input_tokens=10), raw2)
    r = rig([first, second, final("мусор")])
    result = r.ask(limits=TurnLimits(steps=3))
    sent = [x for x in read_journal(result.journal) if x["kind"] == "model.sent"]
    assistant1 = sent[1]["messages"][1]
    assert assistant1["raw"] == [dict(b) for b in raw1] and assistant1["tool_calls"][0]["id"] == "c1"
    assistant2 = sent[2]["messages"][3]
    assert assistant2["raw"] == [dict(b) for b in raw2]
    responses = [x for x in read_journal(result.journal) if x["kind"] == "model.response"]
    assert responses[0]["raw"] == [dict(b) for b in raw1]
    report = run(r.agent.replay(result.journal))
    assert report.identical, report.differences


def test_truncated_call_keeps_thinking_and_drops_the_call(rig):
    raw = (
        {"type": "thinking", "thinking": "", "signature": "SIG"},
        {"type": "tool_use", "id": "c9", "name": "query_run", "input": {"sql": "SEL"}},
    )
    cut = ModelReply("", (ToolCall("c9", "query_run", {"sql": "SEL"}),), "max_tokens", Usage(), raw)
    r = rig([cut, *normal_script()])
    result = r.ask()
    assert result.status is TurnStatus.ANSWERED
    sent = [x for x in read_journal(result.journal) if x["kind"] == "model.sent"]
    kept = sent[1]["messages"][1]
    assert kept["raw"] == [{"type": "thinking", "thinking": "", "signature": "SIG"}] and "tool_calls" not in kept


def test_ask_user_goes_through_human(rig):
    from agent_stubs import ScriptedHuman

    human = ScriptedHuman(["по дате заказа"])
    ask = reply(call("ask_user", question="Какая дата?", options=["заказа", "поставки"], affects="период"))
    r = rig([ask, final("мусор")], human=human)
    result = r.ask(limits=TurnLimits(steps=2))
    assert human.questions[0].affects == "период"
    ks = kinds(result.journal)
    assert "question" in ks and "answer" in ks


def test_ask_user_without_answer_degrades(rig):
    from agent_stubs import ScriptedHuman

    ask = reply(call("ask_user", question="Какая дата?", options=["a", "b"], affects="период"))
    r = rig([ask, final("мусор")], human=ScriptedHuman([]))
    result = r.ask(limits=TurnLimits(steps=2))
    res = [x for x in read_journal(result.journal) if x["kind"] == "tool.result"][0]
    assert json.loads(res["content"])["error"]["code"] == "no_answer"


def test_gateway_must_support_journal(tmp_path):
    import pytest

    from analyst.agent import Agent

    class Bare:
        async def complete(self, *a):  # pragma: no cover
            raise AssertionError

    with pytest.raises(TypeError):
        Agent(
            gateway=Bare(), executor=None, knowledge_for=None, checker=None, classifier=None, passports=None,  # type: ignore[arg-type]
            journal_dir=tmp_path,
        )


def test_unexpected_exception_ends_turn_with_record(rig):
    r = rig(normal_script(), knowledge=None)
    r.agent._knowledge_for = lambda s, m: (_ for _ in ()).throw(KeyError("секрет-в-ошибке"))
    result = r.ask()
    assert result.status is TurnStatus.ERROR
    assert "секрет" not in result.reason
    assert read_journal(result.journal)[-1]["kind"] == "turn.end"


# --- воспроизведение -------------------------------------------------------------------------


def test_replay_reproduces_calls_and_contexts(rig):
    r = rig(normal_script())
    result = r.ask()
    report = run(r.agent.replay(result.journal))
    assert report.identical, report.differences
    assert [name for name, _ in report.calls] == ["source_search", "query_run"]
    assert report.status == "answered"


def test_replay_reproduces_failures_garbage_and_limits(rig):
    r = rig([ModelConnectionError(), final("мусор"), reply(call("source_search", query="x")), final("мусор")])
    result = r.ask(limits=TurnLimits(steps=3))
    assert result.status is TurnStatus.LIMIT
    report = run(r.agent.replay(result.journal))
    assert report.identical, report.differences
    assert report.status == "limit"


def test_replay_reproduces_time_limit(rig):
    r = rig([reply(call("source_search", query="a"))] * 3)
    r.tick_step = 400.0
    result = r.ask()
    report = run(r.agent.replay(result.journal))
    assert report.identical, report.differences


def test_replay_detects_changed_context(rig):
    from agent_stubs import PURCHASES, StubKnowledge

    r = rig(normal_script())
    result = r.ask()
    r.knowledge = StubKnowledge([PURCHASES])  # схема изменилась
    report = run(r.agent.replay(result.journal))
    assert not report.identical


def test_replay_detects_tampered_journal(rig, tmp_path):
    r = rig(normal_script())
    result = r.ask()
    lines = result.journal.read_text(encoding="utf-8").splitlines()
    for kind in ('"kind":"tool.call"', '"kind":"model.response"', '"kind":"tool.result"'):
        changed = [ln.replace("закуп", "ЗАКУП").replace("Альфа", "Омега") if kind in ln else ln for ln in lines]
        path = tmp_path / "tampered.jsonl"
        path.write_text("\n".join(changed) + "\n", encoding="utf-8")
        assert changed != lines or kind == '"kind":"tool.result"'
        report = run(r.agent.replay(path))
        if changed != lines:
            assert not report.identical, kind


def test_internal_error_reports_usage_spent_so_far(rig):
    r = rig([reply(call("source_search", query="a")), RuntimeError("шлюз сломан")])
    result = r.ask()
    assert result.status is TurnStatus.ERROR
    assert result.usage.steps == 1 and result.usage.input_tokens == 100 and result.usage.money == Decimal("0.01")
    end = read_journal(result.journal)[-1]
    assert end["kind"] == "turn.end" and end["usage"]["steps"] == 1


def test_retry_after_from_server_is_respected(rig):
    from analyst.models import ModelRateLimitError

    r = rig([ModelRateLimitError("медленнее", retry_after=7.0), *normal_script()])
    assert r.ask().status is TurnStatus.ANSWERED
    assert r.sleeps == [7.0]


def test_turn_time_limit_stops_a_slow_model_call(rig):
    import time

    class Slow:
        def bind(self, sink):
            self.sink = sink

        async def complete(self, system, messages, tools):
            self.sink.append("model.sent", system=system, messages=list(messages), tools=[])
            await asyncio.sleep(5)

    import asyncio

    r = rig([])
    r.agent._gateway = Slow()
    started = time.monotonic()
    result = r.ask(limits=TurnLimits(seconds=0.3))
    assert time.monotonic() - started < 3
    assert result.status is TurnStatus.LIMIT and result.reason.endswith("время")
    assert read_journal(result.journal)[-1]["kind"] == "turn.end"
