"""Потоковая выдача, Responses и список моделей на подставном транспорте. Живых вызовов нет."""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import httpx
import pytest
from test_models_gateways import KEY, MSGS, TOOLS, Server, Sink, a_msg, ok

from analyst.models import AnthropicGateway, ModelAuthError, ModelConnectionError, ModelError, OpenAICompatGateway, PriceTable, Secret
from analyst.models.catalog import list_models
from analyst.models.openai_responses import OpenAIResponsesGateway
from analyst.models.pricing import Price
from analyst.models.wire import is_loopback, new_client

FREE = PriceTable({"openai_compat/m": Price(Decimal(1), Decimal(1), Decimal(1), Decimal(1))})


class Pieces(httpx.AsyncByteStream):
    """Тело приходит кусками по семь байт: границы кусков попадают и внутрь букв, и внутрь событий."""

    def __init__(self, data: bytes, cut: bool = False) -> None:
        self.data, self.cut = data, cut

    async def __aiter__(self):
        for i in range(0, len(self.data), 7):
            yield self.data[i : i + 7]
        if self.cut:
            raise httpx.ReadError("обрыв")


def sse(events: list, *, done: bool = False, cut: bool = False, newline: str = "\n") -> httpx.Response:
    text = "".join(f"event: {e.get('type', 'x')}{newline}data: {json.dumps(e, ensure_ascii=False)}{newline}{newline}" for e in events)
    if done:
        text += f"data: [DONE]{newline}{newline}"
    return httpx.Response(200, headers={"content-type": "text/event-stream; charset=utf-8"}, stream=Pieces(text.encode(), cut))


def run(gw, messages=MSGS, tools=TOOLS):
    shown: list[str] = []
    gw.bind(Sink())
    gw.show_text(shown.append)
    return asyncio.run(gw.complete("система", messages, tools)), shown


def anth_events(stop: str = "tool_use") -> list:
    return [
        {"type": "message_start", "message": {**a_msg([], None), "usage": {"input_tokens": 100, "cache_read_input_tokens": 7, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "подпись"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "ping"},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Смотрю\u2028"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "таблицы"}},
        {"type": "content_block_stop", "index": 1},
        {"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "t1", "name": "query_run", "input": {}}},
        {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '{"sql": "SEL'}},
        {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": 'ECT 1"}'}},
        {"type": "content_block_stop", "index": 2},
        {"type": "новое_событие", "x": 1},
        {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 50}},
        {"type": "message_stop"},
    ]


def anth(server: Server) -> AnthropicGateway:
    return AnthropicGateway("claude-sonnet-5-5", key=lambda: Secret(KEY), client=server.client(), stream=True)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_anthropic_stream_gives_the_same_reply_as_plain(newline):
    server = Server(
        sse(anth_events(), newline=newline),
        ok(a_msg([{"type": "thinking", "thinking": "", "signature": "подпись"}, {"type": "text", "text": "Смотрю\u2028таблицы"},
                  {"type": "tool_use", "id": "t1", "name": "query_run", "input": {"sql": "SELECT 1"}}], "tool_use",
                 {"input_tokens": 100, "cache_read_input_tokens": 7, "output_tokens": 50})),
    )
    gw = anth(server)
    streamed, shown = run(gw)
    gw.stream = False
    plain, _ = run(gw)
    assert streamed == plain and streamed.calls[0].arguments == {"sql": "SELECT 1"}
    assert shown == ["", "Смотрю\u2028", "Смотрю\u2028таблицы"]
    assert server.body(0)["stream"] is True and "stream" not in server.body(1)


@pytest.mark.parametrize("response", [sse(anth_events()[:9]), sse(anth_events()[:9], cut=True), sse([*anth_events()[:3], {"type": "error", "error": {"type": "overloaded_error"}}])])
def test_broken_stream_is_never_an_answer(response):
    with pytest.raises(ModelConnectionError) as e:
        run(anth(Server(response)))
    assert e.value.retryable


def test_cut_tool_arguments_are_not_run():
    events = [e for e in anth_events() if e.get("delta", {}).get("partial_json") != 'ECT 1"}']
    reply, _ = run(anth(Server(sse(events))))
    assert reply.stop_reason == "max_tokens" and reply.calls[0].arguments == {}


def chunk(delta: dict, finish: str | None = None, **over) -> dict:
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}], "usage": None, **over}


USAGE = {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def compat(server: Server, **kw) -> OpenAICompatGateway:
    return OpenAICompatGateway("m", base_url="http://127.0.0.1:1/v1", prices=FREE, client=server.client(), stream=True, **kw)


def test_chat_stream_collects_text_calls_and_usage():
    server = Server(sse([
        chunk({"role": "assistant", "reasoning_content": "ду"}), chunk({"reasoning_content": "маю"}), chunk({"content": "Да"}),
        chunk({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "query_run", "arguments": ""}}]}),
        chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"sql":'}}]}),
        chunk({"tool_calls": [{"index": 1, "id": "c2", "function": {"name": "query_run", "arguments": "{}"}}]}),
        chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"S"}'}}]}), chunk({}, "tool_calls"), USAGE], done=True))
    reply, shown = run(compat(server))
    assert [(c.id, c.arguments) for c in reply.calls] == [("c1", {"sql": "S"}), ("c2", {})]
    assert reply.text == "Да" and shown[-1] == "Да" and reply.usage.input_tokens == 10
    assert server.body()["stream_options"] == {"include_usage": True}
    assert reply.raw == ({"type": "reasoning", "field": "reasoning_content", "text": "думаю"},)


def test_calls_without_index_are_kept_apart():
    server = Server(sse([chunk({"tool_calls": [{"id": "c1", "function": {"name": "a", "arguments": "{}"}}, {"id": "c2", "function": {"name": "b", "arguments": "{}"}}]}), chunk({}, "tool_calls"), USAGE]))
    reply, _ = run(compat(server))
    assert [(c.id, c.name) for c in reply.calls] == [("c1", "a"), ("c2", "b")]


PLAIN = {"choices": [{"message": {"content": "Готово"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


def test_server_without_streaming_still_answers():
    refusal = httpx.Response(400, json={"error": {"message": "stream_options is not supported"}})
    server = Server(refusal, ok(PLAIN), ok(PLAIN))
    gw = compat(server)
    assert run(gw)[0].text == "Готово" and gw.stream is False
    assert run(gw)[0].text == "Готово" and "stream" not in server.body()
    plain = compat(Server(ok(PLAIN)))  # сервер просьбу о потоке не заметил
    assert run(plain)[0].text == "Готово" and plain.stream is True


def test_stream_without_usage_is_repeated_plain():
    gw = compat(Server(sse([chunk({"content": "x"}), chunk({}, "stop")], done=True), ok(PLAIN)))
    with pytest.raises(ModelError) as e:
        run(gw)
    assert e.value.retryable and gw.stream is False
    assert run(gw)[0].text == "Готово"


def test_deepseek_gets_its_reasoning_back():
    history = [*MSGS, {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "query_run", "arguments": {}}], "raw": [{"type": "reasoning", "field": "reasoning_content", "text": "думаю"}]},
               {"role": "tool", "tool_call_id": "c1", "name": "query_run", "content": "{}"}]
    for echo in (True, False):
        server = Server(ok(PLAIN))
        run(compat(server, echo_reasoning=echo), history)
        sent = next(m for m in server.body()["messages"] if m["role"] == "assistant")
        assert sent.get("reasoning_content") == ("думаю" if echo else None)


OUTPUT = [
    {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "шифр"},
    {"type": "message", "id": "m_1", "role": "assistant", "phase": "commentary", "content": [{"type": "output_text", "text": "Смотрю", "annotations": []}]},
    {"type": "function_call", "id": "fc_1", "call_id": "c1", "name": "query_run", "arguments": '{"sql":"S"}'},
]
RUSAGE = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 600, "cache_write_tokens": 100}, "output_tokens": 10}


def responses(server: Server) -> OpenAIResponsesGateway:
    return OpenAIResponsesGateway("gpt-6.2-sol", key=lambda: Secret(KEY), client=server.client(), stream=True)


def test_responses_round_trip():
    body = {"status": "completed", "output": OUTPUT, "usage": RUSAGE}
    server = Server(sse([{"type": "response.created", "response": {}}, {"type": "response.output_text.delta", "delta": "Смот"}, {"type": "response.output_text.delta", "delta": "рю"},
                         {"type": "response.completed", "response": body}]), ok({"status": "completed", "output": [OUTPUT[1]], "usage": RUSAGE}))
    gw = responses(server)
    reply, shown = run(gw)
    assert reply.text == "Смотрю" and shown[-1] == "Смотрю" and reply.stop_reason == "tool_use" and reply.calls[0].arguments == {"sql": "S"}
    assert reply.usage.money == (300 * Decimal(2) + 600 * Decimal("0.10") + 100 * Decimal("2.50") + 10 * Decimal(10)) / 1_000_000
    first = server.body(0)
    assert str(server.requests[0].url) == "https://api.openai.com/v1/responses" and first["store"] is False and first["tools"][0]["strict"] is False
    run(gw, [*MSGS, {"role": "assistant", "content": reply.text, "raw": [dict(b) for b in reply.raw], "tool_calls": [{"id": "c1", "name": "query_run", "arguments": {}}]},
             {"role": "tool", "tool_call_id": "c1", "name": "query_run", "content": "итог"}])
    assert server.body(1)["input"][2:] == [*OUTPUT, {"type": "function_call_output", "call_id": "c1", "output": "итог"}]


def test_responses_failures():
    cut = {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": OUTPUT[:2], "usage": RUSAGE}
    assert run(responses(Server(sse([{"type": "response.incomplete", "response": cut}]))))[0].stop_reason == "max_tokens"
    with pytest.raises(ModelConnectionError):
        run(responses(Server(sse([{"type": "response.output_text.delta", "delta": "a"}]))))
    with pytest.raises(ModelError) as e:
        run(responses(Server(sse([{"type": "response.failed", "response": {"status": "failed", "error": {"code": "invalid_prompt"}}}]))))
    assert not e.value.retryable


def test_long_requests_cost_more():
    price = PriceTable.load().price_for("anthropic", "claude-haiku-5-5")
    assert price.cost(uncached=100_000, cache_read=0, cache_write=0, output=0) == Decimal("0.01")
    assert price.cost(uncached=50_000, cache_read=50_001, cache_write=0, output=0) == (50_000 * Decimal("0.50") + 50_001 * Decimal("0.05")) / 1_000_000


def test_model_list():
    def ask(kind, url, response, secret=Secret(KEY)):
        server = Server(response)
        return asyncio.run(list_models(kind, url, secret, client=server.client())), server.requests[0]

    found, req = ask("anthropic", "https://api.anthropic.com", ok({"data": [{"id": "claude-x", "display_name": "Claude X"}]}))
    assert found == [{"id": "claude-x", "name": "Claude X"}] and req.url.path == "/v1/models" and req.headers["x-api-key"] == KEY and req.content == b""
    found, req = ask("openai", "https://api.openai.com/v1", ok({"data": [{"id": x} for x in ("gpt-6.3-astra", "gpt-image-2", "text-embedding-3", "gpt-6-realtime", "o4")]}))
    assert [m["id"] for m in found] == ["gpt-6.3-astra", "o4"] and KEY not in str(req.url)
    with pytest.raises(ModelAuthError) as e:
        ask("deepseek", "https://api.deepseek.com", httpx.Response(401, json={"error": {"message": f"bad key {KEY}"}}))
    assert KEY not in str(e.value)


def test_loopback_is_exact_and_ignores_proxy(monkeypatch):
    assert all(is_loopback(u) for u in ("http://localhost:11434/v1", "http://127.0.0.1/v1", "http://127.9.9.9", "http://[::1]:8000"))
    assert not any(is_loopback(u) for u in ("http://localhost.example.com", "http://192.168.1.5", "http://127.0.0.1.example.com", "http://127.0.0.1@example.com", ""))
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    assert not new_client("http://127.0.0.1:1/v1")._mounts and new_client("http://example.com")._mounts
