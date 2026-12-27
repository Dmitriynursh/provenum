"""Шлюз с записанными ответами: для тестов цикла и воспроизведения хода (шаг 1).

Живых поставщиков здесь нет. Шлюз пишет в журнал `model.sent`: ровно то, что ему передали.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Any

from analyst.contracts import ModelReply, ToolCall, ToolSpec, Usage
from analyst.models.base import (
    ModelConnectionError,
    ModelError,
    ModelProtocolError,
    ModelRateLimitError,
    RecordSink,
)

type ScriptItem = ModelReply | Exception


def usage_to_dict(usage: Usage) -> dict[str, Any]:
    return {
        "steps": usage.steps,
        "input_tokens": usage.input_tokens,
        "cached_tokens": usage.cached_tokens,
        "output_tokens": usage.output_tokens,
        "money": str(usage.money),
        "seconds": usage.seconds,
    }


def usage_from_dict(data: Mapping[str, Any]) -> Usage:
    return Usage(
        steps=int(data.get("steps", 0)),
        input_tokens=int(data.get("input_tokens", 0)),
        cached_tokens=int(data.get("cached_tokens", 0)),
        output_tokens=int(data.get("output_tokens", 0)),
        money=Decimal(str(data.get("money", "0"))),
        seconds=float(data.get("seconds", 0.0)),
    )


def reply_to_dict(reply: ModelReply) -> dict[str, Any]:
    return {
        "text": reply.text,
        "calls": [
            {"id": c.id, "name": c.name, "arguments": dict(c.arguments)} for c in reply.calls
        ],
        "stop_reason": reply.stop_reason,
        "usage": usage_to_dict(reply.usage),
        "raw": [dict(b) for b in reply.raw],
    }


def reply_from_dict(data: Mapping[str, Any]) -> ModelReply:
    return ModelReply(
        text=str(data.get("text", "")),
        calls=tuple(
            ToolCall(id=str(c["id"]), name=str(c["name"]), arguments=dict(c["arguments"]))
            for c in data.get("calls", ())
        ),
        stop_reason=str(data.get("stop_reason", "end_turn")),
        usage=usage_from_dict(data.get("usage", {})),
        raw=tuple(dict(b) for b in data.get("raw", ())),
    )


def tools_to_dict(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    return [{"name": t.name, "description": t.description, "schema": dict(t.schema)} for t in tools]


def _freeze(value: Any) -> Any:
    """Снимок через JSON: что записано, то и ушло, даже если список потом изменят."""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


class RecordedGateway:
    """Отдаёт ответы по очереди. Элемент-исключение поднимается как сбой связи и т. п."""

    provider = "recorded"
    model = "recorded"

    def __init__(self, script: Iterable[ScriptItem]) -> None:
        self._script = list(script)
        self._pos = 0
        self._sink: RecordSink | None = None
        self.calls = 0

    def bind(self, sink: RecordSink) -> None:
        self._sink = sink

    def ensure_ready(self) -> None:
        """Ключа нет и не нужен."""

    @property
    def exhausted(self) -> bool:
        return self._pos >= len(self._script)

    async def complete(
        self,
        system: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[ToolSpec],
    ) -> ModelReply:
        self.calls += 1
        if self._sink is None:
            raise ModelProtocolError("шлюз не привязан к журналу: отправлять нельзя")
        self._sink.append(
            "model.sent",
            provider=self.provider,
            model=self.model,
            system=system,
            messages=_freeze(list(messages)),
            tools=_freeze(tools_to_dict(tools)),
        )
        if self.exhausted:
            raise ModelProtocolError("записанные ответы кончились")
        item = self._script[self._pos]
        self._pos += 1
        if isinstance(item, Exception):
            raise item
        return item

    @classmethod
    def from_records(cls, records: Iterable[Mapping[str, Any]]) -> RecordedGateway:
        """Ответы и сбои модели из записей журнала, в порядке записи."""
        script: list[ScriptItem] = []
        for rec in records:
            if rec["kind"] == "model.response":
                script.append(reply_from_dict(rec))
            elif rec["kind"] == "error" and rec.get("where") == "model":
                script.append(error_from_record(rec))
        return cls(script)


def error_from_record(rec: Mapping[str, Any]) -> ModelError:
    code = str(rec.get("code", "connection"))
    message = str(rec.get("message", ""))
    if code == "connection":
        return ModelConnectionError(message or "обрыв связи с моделью")
    if code == "rate_limit":
        return ModelRateLimitError(message or "поставщик просит подождать")
    if code == "protocol":
        return ModelProtocolError(message)
    return ModelError(code, message, retryable=bool(rec.get("retryable", False)))
