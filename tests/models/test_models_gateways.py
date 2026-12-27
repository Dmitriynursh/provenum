"""Шлюзы Anthropic и OpenAI-совместимый на подставном транспорте httpx. Живых вызовов нет."""

from __future__ import annotations

import asyncio
import json
import sys
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from analyst.contracts import ModelReply, ToolSpec
from analyst.models import (
    AnthropicGateway,
    ModelAuthError,
    ModelConfigError,
    ModelConnectionError,
    ModelError,
    ModelProtocolError,
    ModelRateLimitError,
    OpenAICompatGateway,
    PriceTable,
    Secret,
)
from analyst.models.anthropic import convert_messages
from analyst.models.pricing import DEFAULT_PRICES

KEY = "sk-ant-SECRETKEY-1234567890"
TOOLS = (ToolSpec("query_run", "Выполняет запрос", {"type": "object", "properties": {"sql": {"type": "string"}}}),)
MSGS = [{"role": "user", "content": "Вопрос"}, {"role": "user", "content": "[хвост]"}]


class Sink:
    def __init__(self) -> None:
        self.records: list[tuple[str, dict]] = []

    def append(self, kind: str, **data) -> int:
        self.records.append((kind, data))
        return len(self.records)

    def dump(self) -> str:
        return json.dumps(self.records, ensure_ascii=False, default=str)


class Server:
    """Подставной сервер: очередь ответов, запросы запоминаются."""

    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))

    def body(self, i: int = -1) -> dict:
        return json.loads(self.requests[i].content)


def ok(data: dict, **headers) -> httpx.Response:
    return httpx.Response(200, json=data, headers=headers)


def a_msg(content: list, stop: str = "end_turn", usage: dict | None = None) -> dict:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": content,
        "stop_reason": stop,
        "usage": usage or {"input_tokens": 100, "output_tokens": 50},
    }


def anth(server: Server, **kw) -> tuple[AnthropicGateway, Sink]:
    gw = AnthropicGateway("claude-sonnet-5-5", key=lambda: Secret(KEY), client=server.client(), **kw)
    sink = Sink()
    gw.bind(sink)
    return gw, sink


def call(gw, messages=MSGS, system="система", tools=TOOLS) -> ModelReply:
    return asyncio.run(gw.complete(system, messages, tools))


# --- Anthropic ------------------------------------------------------------------------------


def test_anthropic_plain_answer_request_shape_and_cost():
    server = Server(
        ok(
            a_msg(
                [{"type": "text", "text": "Привет"}],
                usage={"input_tokens": 100, "cache_read_input_tokens": 1800, "cache_creation_input_tokens": 200, "output_tokens": 50},
            ),
            **{"request-id": "req_1"},
        )
    )
    gw, sink = anth(server)
    reply = call(gw)
    assert reply.text == "Привет" and reply.calls == () and reply.stop_reason == "end_turn"
    # (100*2 + 1800*0.10 + 200*2.50 + 50*10) / 1e6
    assert reply.usage.money == Decimal("0.00138")
    assert (reply.usage.input_tokens, reply.usage.cached_tokens, reply.usage.output_tokens) == (2100, 1800, 50)
    req = server.requests[0]
    assert str(req.url) == "https://api.anthropic.com/v1/messages"
    assert req.headers["x-api-key"] == KEY and req.headers["anthropic-version"] and req.headers["content-type"] == "application/json"
    body = server.body()
    assert body["model"] == "claude-sonnet-5-5" and body["max_tokens"] == 16000
    assert body["tools"] == [{"name": "query_run", "description": "Выполняет запрос", "input_schema": dict(TOOLS[0].schema)}]
    assert body["system"] == [{"type": "text", "text": "система", "cache_control": {"type": "ephemeral"}}]
    kinds = [k for k, _ in sink.records]
    assert kinds == ["model.sent", "model.http"]
    assert sink.records[0][1]["messages"] == MSGS and sink.records[0][1]["system"] == "система"
    assert sink.records[1][1]["request_id"] == "req_1"


def test_anthropic_tool_call_and_parallel_calls():
    server = Server(
        ok(
            a_msg(
                [
                    {"type": "text", "text": "Сначала поищу"},
                    {"type": "tool_use", "id": "toolu_1", "name": "query_run", "input": {"sql": "SELECT 1"}},
                    {"type": "tool_use", "id": "toolu_2", "name": "query_run", "input": {"sql": "SELECT 2"}},
                ],
                stop="tool_use",
            )
        )
    )
    gw, _ = anth(server)
    reply = call(gw)
    assert reply.stop_reason == "tool_use" and reply.text == "Сначала поищу"
    assert [(c.id, c.arguments["sql"]) for c in reply.calls] == [("toolu_1", "SELECT 1"), ("toolu_2", "SELECT 2")]


@pytest.mark.parametrize("stop", ["max_tokens", "model_context_window_exceeded", "server_timeout", "schema_enforcement_failed"])
def test_anthropic_truncated_is_max_tokens(stop):
    server = Server(ok(a_msg([{"type": "tool_use", "id": "t", "name": "query_run", "input": {"sql": "SEL"}}], stop=stop)))
    gw, _ = anth(server)
    assert call(gw).stop_reason == "max_tokens"


def test_anthropic_refusal_is_error():
    gw, _ = anth(Server(ok(a_msg([], stop="refusal"))))
    with pytest.raises(ModelError) as e:
        call(gw)
    assert e.value.code == "refusal" and not e.value.retryable


def test_anthropic_tool_results_are_merged_and_marked():
    history = [
        {"role": "user", "content": "Вопрос"},
        {"role": "assistant", "content": "ищу", "tool_calls": [{"id": "c1", "name": "a", "arguments": {"q": 1}}, {"id": "c2", "name": "b", "arguments": {}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "a", "content": '{"ok":true}'},
        {"role": "tool", "tool_call_id": "c2", "name": "b", "content": '{"ok":false,"error":{}}'},
        {"role": "user", "content": "Замечание"},
    ]
    out = convert_messages(history)
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert [b["type"] for b in out[1]["content"]] == ["text", "tool_use", "tool_use"]
    blocks = out[2]["content"]
    assert [b["type"] for b in blocks] == ["tool_result", "tool_result", "text"]
    assert blocks[1]["is_error"] is True and "is_error" not in blocks[0]
    marked = [b for m in out for b in m["content"] if "cache_control" in b]
    assert marked == [blocks[2]]  # одна точка: последний блок; плюс система


def test_anthropic_thinking_blocks_go_back_exactly_as_received():
    raw = [
        {"type": "thinking", "thinking": "", "signature": "EqMB-1"},
        {"type": "redacted_thinking", "data": "ENCRYPTED"},
        {"type": "thinking", "thinking": "", "signature": "EqMB-2"},
        {"type": "text", "text": "Поищу"},
        {"type": "tool_use", "id": "toolu_1", "name": "a", "input": {"q": 1}},
    ]
    history = [
        {"role": "user", "content": "Вопрос"},
        {"role": "assistant", "content": "Поищу", "raw": raw, "tool_calls": [{"id": "toolu_1", "name": "a", "arguments": {"q": 1}}]},
        {"role": "tool", "tool_call_id": "toolu_1", "name": "a", "content": "{}"},
    ]
    out = convert_messages(history)
    assert out[1]["content"] == raw  # порядок, пустой текст и подписи не тронуты
    assert not any("cache_control" in b for b in out[1]["content"])  # на размышлениях метка дала бы 400


def test_anthropic_reply_keeps_raw_blocks_in_order():
    content = [
        {"type": "thinking", "thinking": "", "signature": "S"},
        {"type": "text", "text": "Привет"},
        {"type": "tool_use", "id": "t", "name": "query_run", "input": {"sql": "x"}},
    ]
    gw, _ = anth(Server(ok(a_msg(content, "tool_use"))))
    reply = call(gw)
    assert [dict(b) for b in reply.raw] == content and reply.text == "Привет" and len(reply.calls) == 1


def test_effort_and_max_tokens_are_settings():
    server = Server(ok(a_msg([{"type": "text", "text": "x"}])))
    gw, _ = anth(server, effort="low", max_tokens=8000)
    call(gw)
    body = server.body()
    assert body["output_config"] == {"effort": "low"} and body["max_tokens"] == 8000
    assert "temperature" not in body and "top_p" not in body and "top_k" not in body and "thinking" not in body
    server2 = Server(ok(a_msg([{"type": "text", "text": "x"}])))
    gw, _ = anth(server2)
    call(gw)
    assert "output_config" not in server2.body()


@pytest.mark.parametrize(
    ("response", "exc", "retryable", "code"),
    [
        (httpx.Response(429, json={"error": {"type": "rate_limit_error", "message": "slow"}}, headers={"retry-after": "7"}), ModelRateLimitError, True, "rate_limit"),
        (httpx.Response(429, json={"error": {"type": "rate_limit_error", "message": "cap", "details": {"error_code": "enforced_spend_limit_reached"}}}), ModelError, False, "spend_limit"),
        (httpx.Response(500, json={"error": {"type": "api_error", "message": "x"}}), ModelConnectionError, True, "connection"),
        (httpx.Response(529, json={"error": {"type": "overloaded_error", "message": "x"}}), ModelConnectionError, True, "connection"),
        (httpx.Response(504, text="gateway"), ModelConnectionError, True, "connection"),
        (httpx.Response(500, json={"error": {"message": "x"}}, headers={"x-should-retry": "false"}), ModelError, False, "server"),
        (httpx.Response(401, json={"error": {"type": "authentication_error", "message": "bad key"}}), ModelAuthError, False, "auth"),
        (httpx.Response(403, json={"error": {"message": "no"}}), ModelAuthError, False, "auth"),
        (httpx.Response(400, json={"error": {"type": "invalid_request_error", "message": "bad"}}), ModelError, False, "request"),
    ],
)
def test_anthropic_http_errors(response, exc, retryable, code):
    gw, _ = anth(Server(response))
    with pytest.raises(exc) as e:
        call(gw)
    assert e.value.retryable is retryable and e.value.code == code


def test_retry_after_is_passed_on():
    gw, _ = anth(Server(httpx.Response(429, json={}, headers={"retry-after": "7"})))
    with pytest.raises(ModelRateLimitError) as e:
        call(gw)
    assert e.value.retry_after == 7.0
    gw, _ = anth(Server(httpx.Response(429, json={}, headers={"retry-after": "99999"})))
    with pytest.raises(ModelRateLimitError) as e:
        call(gw)
    assert e.value.retry_after == 120.0


def test_timeout_and_transport_errors_are_retryable():
    for exc in (httpx.ReadTimeout("t"), httpx.ConnectError("c")):
        gw, _ = anth(Server(exc))
        with pytest.raises(ModelConnectionError) as e:
            call(gw)
        assert e.value.retryable


def test_garbage_instead_of_json():
    for response in (httpx.Response(200, text="<html>ой</html>"), httpx.Response(200, json=[1, 2]), httpx.Response(200, json={"content": []})):
        gw, _ = anth(Server(response))
        with pytest.raises(ModelProtocolError) as e:
            call(gw)
        assert not e.value.retryable


def test_key_never_leaks():
    echo = httpx.Response(401, json={"error": {"message": f"invalid key {KEY}"}})
    server = Server(echo)
    gw, sink = anth(server)
    with pytest.raises(ModelAuthError) as e:
        call(gw)
    assert KEY not in str(e.value) and KEY not in e.value.message and "***" in e.value.message
    assert KEY not in repr(gw) and KEY not in sink.dump()
    assert KEY not in repr(Secret(KEY)) and KEY not in str(Secret(KEY))


def test_missing_price_is_a_config_error_not_zero():
    with pytest.raises(ModelConfigError, match="нет цены"):
        AnthropicGateway("claude-unknown-9", key=lambda: Secret(KEY))
    with pytest.raises(ModelConfigError):
        OpenAICompatGateway("my-model", base_url="http://127.0.0.1:8000/v1")


def test_missing_key_stops_before_sending():
    from analyst.models.keys import get_key  # noqa: F401

    def no_key():
        raise ModelConfigError("ключ «x» не задан")

    server = Server()
    gw = AnthropicGateway("claude-sonnet-5-5", key=no_key, client=server.client())
    gw.bind(Sink())
    with pytest.raises(ModelConfigError):
        call(gw)
    assert server.requests == []


def test_unbound_gateway_does_not_send():
    server = Server()
    gw = AnthropicGateway("claude-sonnet-5-5", key=lambda: Secret(KEY), client=server.client())
    with pytest.raises(ModelProtocolError):
        call(gw)
    assert server.requests == []


# --- цены -----------------------------------------------------------------------------------------


def test_prices_file_has_sources_and_all_fields(tmp_path):
    table = PriceTable.load(DEFAULT_PRICES)
    price = table.price_for("anthropic", "claude-sonnet-5-5")
    assert price.source.startswith("https://") and price.as_of == "2026-12-25"
    assert price.cost(uncached=1_000_000, cache_read=0, cache_write=0, output=0) == Decimal(2)
    bad = tmp_path / "p.toml"
    bad.write_text('[models."openai_compat/m"]\ninput = "1"\noutput = "1"\n', encoding="utf-8")
    with pytest.raises(ModelConfigError, match="нет полей"):
        PriceTable.load(bad)
    zero = tmp_path / "z.toml"
    zero.write_text('[models."openai_compat/m"]\ninput="0"\ncache_read="0"\ncache_write="0"\noutput="0"\n', encoding="utf-8")
    assert PriceTable.load(zero).price_for("openai_compat", "m").cost(uncached=5, cache_read=5, cache_write=5, output=5) == 0


# --- кеш и начало запроса между шагами ----------------------------------------------------------------


def strip_marks(value):
    if isinstance(value, dict):
        return {k: strip_marks(v) for k, v in value.items() if k != "cache_control"}
    if isinstance(value, list):
        return [strip_marks(v) for v in value]
    return value


def test_each_request_starts_exactly_with_the_previous_one(tmp_path):
    """Условие, которое проверяет сервер: system, tools и прошлые сообщения не меняются (кроме cache_control)."""
    sys.path.insert(0, str(Path(__file__).parents[1] / "agent"))
    from agent_stubs import (
        GROUPED,
        PURCHASES,
        ScriptedHuman,
        StubChecker,
        StubClassifier,
        StubExecutor,
        StubKnowledge,
        StubPassports,
    )

    from analyst.agent import Agent
    from analyst.contracts import KnowledgeMode, SendLevel, TurnLimits

    answer = json.dumps({"blocks": [{"text": "Итого {{n}}.", "refs": {"n": {"result": "r-0001", "column": "total"}}}]}, ensure_ascii=False)
    think = lambda sig: {"type": "thinking", "thinking": "", "signature": sig}  # noqa: E731
    server = Server(
        ok(a_msg([think("S1"), {"type": "tool_use", "id": "t1", "name": "source_search", "input": {"query": "закуп"}}], "tool_use")),
        ok(a_msg([think("S2"), {"type": "tool_use", "id": "t2", "name": "query_run", "input": {"sql": GROUPED}}], "tool_use")),
        ok(a_msg([think("S3"), {"type": "text", "text": "не ответ"}])),
        ok(a_msg([think("S4"), {"type": "text", "text": answer}])),
    )
    gw = AnthropicGateway("claude-sonnet-5-5", key=lambda: Secret(KEY), client=server.client())
    executor = StubExecutor({GROUPED: (["total"], [{"total": 7}])})
    agent = Agent(
        gateway=gw, executor=executor, knowledge_for=lambda s, m: StubKnowledge([PURCHASES]), checker=StubChecker(),
        classifier=StubClassifier(), passports=StubPassports(), journal_dir=tmp_path,
    )
    result = asyncio.run(agent.run("Сколько?", source="d", knowledge=KnowledgeMode.AUTO, level=SendLevel.AGGREGATES, human=ScriptedHuman(), limits=TurnLimits()))
    assert result.status.value == "answered", result.reason
    bodies = [json.loads(r.content) for r in server.requests]
    raws = [r.content.decode("utf-8") for r in server.requests]
    assert len(bodies) == 4
    assert len({raw.split('"messages":')[0] for raw in raws}) == 1  # tools и system до messages побайтно одинаковы
    flat = lambda body: [(m["role"], b) for m in strip_marks(body["messages"]) for b in m["content"]]  # noqa: E731
    for prev, nxt in zip(bodies, bodies[1:]):
        before = flat(prev)
        assert flat(nxt)[: len(before)] == before  # каждый запрос начинается ровно с предыдущего
        assert len(flat(nxt)) > len(before)
        assert strip_marks(prev["system"]) == strip_marks(nxt["system"]) and prev["tools"] == nxt["tools"]
    # размышления вернулись как пришли, в исходном порядке
    last = bodies[-1]["messages"]
    sigs = [b["signature"] for m in last if m["role"] == "assistant" for b in m["content"] if b["type"] == "thinking"]
    assert sigs == ["S1", "S2", "S3"]
    # метки: система и последний блок; больше нигде, на размышлениях никогда
    for body in bodies:
        marked = [(i, j) for i, m in enumerate(body["messages"]) for j, b in enumerate(m["content"]) if "cache_control" in b]
        assert marked == [(len(body["messages"]) - 1, len(body["messages"][-1]["content"]) - 1)]
        assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
        assert body["messages"][-1]["role"] == "user"
    assert result.usage.money == Decimal("0.0028")  # четыре шага по 0.0007


# --- OpenAI-совместимый ----------------------------------------------------------------------------------


def o_msg(message: dict, finish: str = "stop", usage="default") -> dict:
    data = {"id": "x", "object": "chat.completion", "model": "m", "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish}]}
    if usage == "default":
        usage = {"prompt_tokens": 1000, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 600}}
    if usage is not None:
        data["usage"] = usage
    return data


def oai(server: Server, tmp_path, key=True, **kw) -> tuple[OpenAICompatGateway, Sink]:
    prices = tmp_path / "p.toml"
    prices.write_text('[models."openai_compat/m"]\ninput="1"\ncache_read="0.5"\ncache_write="1"\noutput="2"\n', encoding="utf-8")
    gw = OpenAICompatGateway(
        "m", base_url="http://127.0.0.1:8000/v1", key=(lambda: Secret("sk-local-ABCDEF")) if key else None,
        prices=PriceTable.load(prices), client=server.client(), **kw,
    )
    sink = Sink()
    gw.bind(sink)
    return gw, sink


def test_openai_answer_cost_and_request(tmp_path):
    server = Server(ok(o_msg({"content": "Привет"})))
    gw, _ = oai(server, tmp_path)
    reply = call(gw)
    assert reply.text == "Привет" and reply.stop_reason == "end_turn"
    # (400*1 + 600*0.5 + 20*2) / 1e6
    assert reply.usage.money == Decimal("0.00074") and reply.usage.cached_tokens == 600 and reply.usage.input_tokens == 1000
    req = server.requests[0]
    assert str(req.url) == "http://127.0.0.1:8000/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-local-ABCDEF"
    body = server.body()
    assert body["messages"][0] == {"role": "system", "content": "система"}
    assert body["messages"][1] == {"role": "user", "content": "Вопрос\n\n[хвост]"}
    assert body["tools"][0]["type"] == "function" and body["tools"][0]["function"]["parameters"] == dict(TOOLS[0].schema)
    assert body["max_tokens"] == 16000


def test_openai_without_key_has_no_auth_header(tmp_path):
    server = Server(ok(o_msg({"content": "x"})))
    gw, _ = oai(server, tmp_path, key=False, max_tokens_field="max_completion_tokens")
    call(gw)
    assert "authorization" not in server.requests[0].headers
    assert "max_completion_tokens" in server.body() and "max_tokens" not in server.body()


def test_openai_tool_calls_parallel_and_history_roundtrip(tmp_path):
    calls = [
        {"id": "c1", "type": "function", "function": {"name": "query_run", "arguments": '{"sql":"SELECT 1"}'}},
        {"id": "c2", "type": "function", "function": {"name": "query_run", "arguments": '{"sql":"SELECT 2"}'}},
    ]
    server = Server(ok(o_msg({"content": None, "tool_calls": calls}, finish="tool_calls")), ok(o_msg({"content": "ок"})))
    gw, _ = oai(server, tmp_path)
    reply = call(gw)
    assert reply.stop_reason == "tool_use" and [c.arguments["sql"] for c in reply.calls] == ["SELECT 1", "SELECT 2"]
    history = [
        {"role": "user", "content": "Вопрос"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "query_run", "arguments": {"sql": "SELECT 1"}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "query_run", "content": "{}"},
        {"role": "user", "content": "[хвост]"},
    ]
    call(gw, messages=history)
    sent = server.body()["messages"]
    assert sent[2]["tool_calls"][0]["function"] == {"name": "query_run", "arguments": '{"sql":"SELECT 1"}'}
    assert sent[2]["content"] is None and sent[3] == {"role": "tool", "tool_call_id": "c1", "content": "{}"}


def test_openai_truncated_and_broken_arguments(tmp_path):
    broken = [{"id": "c1", "type": "function", "function": {"name": "query_run", "arguments": '{"sql":"SEL'}}]
    gw, _ = oai(Server(ok(o_msg({"content": None, "tool_calls": broken}, finish="length"))), tmp_path)
    assert call(gw).stop_reason == "max_tokens"
    gw, _ = oai(Server(ok(o_msg({"content": None, "tool_calls": broken}, finish="tool_calls"))), tmp_path)
    assert call(gw).stop_reason == "max_tokens"  # битые аргументы не выполняются
    gw, _ = oai(Server(ok(o_msg({"content": "обрыв"}, finish="length"))), tmp_path)
    assert call(gw).stop_reason == "max_tokens"


def test_openai_without_usage_is_an_error_not_free(tmp_path):
    gw, _ = oai(Server(ok(o_msg({"content": "x"}, usage=None))), tmp_path)
    with pytest.raises(ModelProtocolError, match="расход"):
        call(gw)


def test_openai_errors(tmp_path):
    for response, exc, retry in [
        (httpx.Response(429, json={"error": {"message": "slow"}}, headers={"retry-after": "3"}), ModelRateLimitError, True),
        (httpx.Response(503, text="x"), ModelConnectionError, True),
        (httpx.Response(401, json={"error": {"message": "Incorrect key sk-local-ABCDEF"}}), ModelAuthError, False),
        (httpx.Response(200, text="не json"), ModelProtocolError, False),
        (httpx.Response(200, json={"choices": []}), ModelProtocolError, False),
    ]:
        gw, sink = oai(Server(response), tmp_path)
        with pytest.raises(exc) as e:
            call(gw)
        assert e.value.retryable is retry
        assert "sk-local-ABCDEF" not in e.value.message and "sk-local-ABCDEF" not in sink.dump()


def test_openai_content_filter_is_refusal(tmp_path):
    gw, _ = oai(Server(ok(o_msg({"content": None}, finish="content_filter"))), tmp_path)
    with pytest.raises(ModelError) as e:
        call(gw)
    assert e.value.code == "refusal"


def test_empty_base_url_is_config_error():
    with pytest.raises(ModelConfigError):
        OpenAICompatGateway("m", base_url="")


def test_openai_reasoning_goes_to_raw_and_is_not_sent_back(tmp_path):
    msg = o_msg({"content": "Ответ", "reasoning": "думаю про закупки"})
    gw, _ = oai(Server(ok(msg)), tmp_path)
    reply = call(gw)
    assert reply.raw == ({"type": "reasoning", "field": "reasoning", "text": "думаю про закупки"},) and reply.text == "Ответ"
    server = Server(ok(o_msg({"content": "x"})))
    gw, _ = oai(server, tmp_path)
    call(gw, messages=[{"role": "user", "content": "в"}, {"role": "assistant", "content": "Ответ", "raw": list(reply.raw)}, {"role": "user", "content": "ещё"}])
    assert "думаю" not in json.dumps(server.body(), ensure_ascii=False)
