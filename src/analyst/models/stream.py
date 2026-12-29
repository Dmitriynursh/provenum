"""Потоковая выдача (server-sent events): разбор событий и сборка целого ответа того же вида, что без потока.

Собранный ответ идёт в тот же `_parse`, что и обычный: проверки ответа, расход и вызовы инструментов считаются одним кодом.
Оборванный поток ответом не считается никогда: `finish` бросает обрыв связи, и половина текста за ответ не сойдёт.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from typing import Any

from analyst.models.base import ModelConnectionError, ModelError


async def events(chunks: AsyncIterator[bytes]) -> AsyncIterator[dict[str, Any]]:
    """События потока. Строки делятся только по переводу строки: внутри JSON бывают другие разделители Юникода."""
    tail, data = b"", []
    async for chunk in chunks:
        tail += chunk
        *lines, tail = tail.split(b"\n")
        for line in lines:
            line = line.rstrip(b"\r")
            if line.startswith(b"data:"):
                data.append(line[5:].removeprefix(b" "))
            elif not line and data:
                if (item := _load(data)) is not None:
                    yield item
                data = []
    if tail.startswith(b"data:"):
        data.append(tail.rstrip(b"\r")[5:].removeprefix(b" "))
    if data and (item := _load(data)) is not None:
        yield item


def _load(data: list[bytes]) -> dict[str, Any] | None:
    body = b"\n".join(data).strip()
    if not body or body == b"[DONE]":
        return None
    try:
        item = json.loads(body)
    except ValueError:
        raise ModelConnectionError("поток ответа повреждён") from None
    return item if isinstance(item, dict) else None


class Collector:
    """Собирает ответ из событий. `feed` возвращает новый кусок текста для показа или пустую строку."""

    def feed(self, event: Mapping[str, Any]) -> str:
        raise NotImplementedError

    def finish(self) -> dict[str, Any]:
        raise NotImplementedError


def _raise_stream_error(err: Any) -> None:
    kind = str(err.get("type") or err.get("code") or "") if isinstance(err, Mapping) else ""
    if any(w in kind for w in ("overloaded", "rate_limit", "timeout", "server_error", "api_error")) or not kind:
        raise ModelConnectionError(f"сбой у поставщика во время ответа ({kind or 'без кода'})")
    raise ModelError("request", f"поставщик прервал ответ ({kind})", retryable=False)


class AnthropicCollector(Collector):
    def __init__(self) -> None:
        self._message: dict[str, Any] = {}
        self._blocks: dict[int, dict[str, Any]] = {}
        self._json: dict[int, str] = {}
        self._done = False

    def feed(self, event: Mapping[str, Any]) -> str:
        kind = event.get("type")
        if kind == "message_start":
            self._message = dict(event["message"])
            self._message["usage"] = dict(self._message.get("usage") or {})
        elif kind == "content_block_start":
            self._blocks[event["index"]] = dict(event["content_block"])
        elif kind == "content_block_delta":
            return self._delta(event["index"], event["delta"])
        elif kind == "message_delta":
            self._message.update(event.get("delta") or {})
            self._message["usage"].update({k: v for k, v in (event.get("usage") or {}).items() if v is not None})  # итог нарастающий, не прибавка
        elif kind == "message_stop":
            self._done = True
        elif kind == "error":
            _raise_stream_error(event.get("error"))
        return ""

    def _delta(self, index: int, delta: Mapping[str, Any]) -> str:
        block, kind = self._blocks[index], delta.get("type")
        if kind == "text_delta":
            block["text"] = block.get("text", "") + delta["text"]
            return str(delta["text"])
        if kind == "input_json_delta":
            self._json[index] = self._json.get(index, "") + delta["partial_json"]
        elif kind == "thinking_delta":
            block["thinking"] = block.get("thinking", "") + delta["thinking"]
        elif kind == "signature_delta":
            block["signature"] = delta["signature"]
        return ""

    def finish(self) -> dict[str, Any]:
        if not self._done or not self._message.get("stop_reason"):
            raise ModelConnectionError("ответ модели оборвался на середине")
        for index, text in self._json.items():
            try:
                value = json.loads(text) if text.strip() else {}
            except ValueError:
                value = None
            if not isinstance(value, dict):  # вызов с обрезанными аргументами выполнять нельзя
                value, self._message["stop_reason"] = {}, "max_tokens"
            self._blocks[index]["input"] = value
        return {**self._message, "content": [self._blocks[i] for i in sorted(self._blocks)]}


class ChatCollector(Collector):
    """OpenAI Chat Completions и совместимые серверы."""

    def __init__(self) -> None:
        self._text: list[str] = []
        self._other: dict[str, str] = {}
        self._calls: list[dict[str, Any]] = []
        self._by_index: dict[Any, dict[str, Any]] = {}
        self._finish: str | None = None
        self._usage: dict[str, Any] | None = None

    def feed(self, event: Mapping[str, Any]) -> str:
        if event.get("error"):
            _raise_stream_error(event["error"])
        if isinstance(event.get("usage"), Mapping):
            self._usage = dict(event["usage"])
        shown = ""
        for choice in (event.get("choices") or ())[:1]:
            delta = choice.get("delta") or {}
            if delta.get("content"):
                shown = str(delta["content"])
                self._text.append(shown)
            for name in ("reasoning", "reasoning_content", "refusal"):
                if isinstance(delta.get(name), str):
                    self._other[name] = self._other.get(name, "") + delta[name]
            for part in delta.get("tool_calls") or ():
                self._call(part)
            self._finish = choice.get("finish_reason") or self._finish
        return shown

    def _call(self, part: Mapping[str, Any]) -> None:
        key = part.get("index")
        if key is None:  # некоторые серверы номер не присылают: новый вызов узнаётся по своему id
            key = part.get("id") or (self._calls[-1]["id"] if self._calls else 0)
        call = self._by_index.get(key)
        if call is None:
            call = {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
            self._by_index[key] = call
            self._calls.append(call)
        fn = part.get("function") or {}
        call["id"] = call["id"] or part.get("id") or ""
        call["function"]["name"] = call["function"]["name"] or fn.get("name") or ""
        call["function"]["arguments"] += fn.get("arguments") or ""

    def finish(self) -> dict[str, Any]:
        if self._finish is None:
            raise ModelConnectionError("ответ модели оборвался на середине")
        for i, call in enumerate(self._calls):
            call["id"] = call["id"] or f"call-{i + 1}"
        message: dict[str, Any] = {"role": "assistant", "content": "".join(self._text), **self._other}
        if self._calls:
            message["tool_calls"] = self._calls
        return {"choices": [{"message": message, "finish_reason": self._finish}], "usage": self._usage}


class ResponsesCollector(Collector):
    """OpenAI Responses: последнее событие приносит ответ целиком, куски нужны только для показа."""

    def __init__(self) -> None:
        self._items: list[dict[str, Any]] = []
        self._response: dict[str, Any] | None = None

    def feed(self, event: Mapping[str, Any]) -> str:
        kind = event.get("type")
        if kind == "response.output_text.delta":
            return str(event.get("delta") or "")
        if kind == "response.output_item.done" and isinstance(event.get("item"), Mapping):
            self._items.append(dict(event["item"]))
        elif kind in ("response.completed", "response.incomplete", "response.failed"):
            self._response = dict(event["response"])
        elif kind == "error":
            _raise_stream_error(event.get("error") or event)
        return ""

    def finish(self) -> dict[str, Any]:
        if self._response is None:
            raise ModelConnectionError("ответ модели оборвался на середине")
        if not self._response.get("output"):
            self._response["output"] = self._items
        return self._response


