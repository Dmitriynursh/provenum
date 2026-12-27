from __future__ import annotations

import asyncio

import pytest

from analyst.contracts import ModelReply, ToolCall, ToolSpec, Usage
from analyst.models import JournaledGateway, ModelConnectionError, ModelProtocolError, RecordedGateway
from analyst.models.recorded import reply_from_dict, reply_to_dict


class Sink:
    def __init__(self) -> None:
        self.records: list[tuple[str, dict]] = []

    def append(self, kind: str, **data) -> int:
        self.records.append((kind, data))
        return len(self.records)


TOOLS = (ToolSpec("t", "описание", {"type": "object"}),)
REPLY = ModelReply("текст", (ToolCall("c1", "t", {"a": 1}),), "tool_use", Usage(input_tokens=5))


def test_sends_are_recorded_exactly_before_the_answer():
    sink = Sink()
    gw = RecordedGateway([REPLY])
    gw.bind(sink)
    messages = [{"role": "user", "content": "привет"}]
    got = asyncio.run(gw.complete("система", messages, TOOLS))
    messages.append({"role": "user", "content": "позже"})  # потом изменили список
    assert got is REPLY
    kind, data = sink.records[0]
    assert kind == "model.sent" and data["system"] == "система"
    assert data["messages"] == [{"role": "user", "content": "привет"}]
    assert data["tools"][0]["name"] == "t"


def test_unbound_gateway_refuses_to_send():
    gw = RecordedGateway([REPLY])
    with pytest.raises(ModelProtocolError):
        asyncio.run(gw.complete("s", [], TOOLS))


def test_errors_in_script_and_exhaustion():
    sink = Sink()
    gw = RecordedGateway([ModelConnectionError(), REPLY])
    gw.bind(sink)
    with pytest.raises(ModelConnectionError):
        asyncio.run(gw.complete("s", [], TOOLS))
    assert asyncio.run(gw.complete("s", [], TOOLS)) is REPLY
    with pytest.raises(ModelProtocolError):
        asyncio.run(gw.complete("s", [], TOOLS))
    assert len(sink.records) == 3  # отправка пишется и при сбое


def test_roundtrip_and_from_records():
    assert reply_from_dict(reply_to_dict(REPLY)) == REPLY
    gw = RecordedGateway.from_records(
        [
            {"kind": "model.response", **reply_to_dict(REPLY)},
            {"kind": "error", "where": "model", "code": "connection", "message": "обрыв"},
            {"kind": "tool.call"},
        ]
    )
    gw.bind(Sink())
    assert asyncio.run(gw.complete("s", [], TOOLS)) == REPLY
    with pytest.raises(ModelConnectionError):
        asyncio.run(gw.complete("s", [], TOOLS))


def test_satisfies_protocol():
    assert isinstance(RecordedGateway([]), JournaledGateway)
