"""Шлюз Anthropic Messages API на httpx.

Сверено с документацией (прочитана 2026-12-25), ссылки в src/analyst/models/README.md:
запрос POST {base}/v1/messages; заголовки x-api-key, anthropic-version, content-type;
tools[].input_schema; tool_use / tool_result; usage.input_tokens + cache_read_input_tokens + cache_creation_input_tokens;
кеш — явные точки cache_control на последнем неизменном блоке.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import httpx

from analyst.contracts import ModelReply, ToolCall, ToolSpec
from analyst.models.base import ModelError, ModelProtocolError
from analyst.models.keys import Secret, get_key
from analyst.models.pricing import PriceTable
from analyst.models.wire import HttpGateway, usage_with_money

DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_VERSION = "2026-10-21"  # значение из примеров документации; можно переопределить
EPHEMERAL = {"type": "ephemeral"}
_TRUNCATED = {"max_tokens", "model_context_window_exceeded", "server_timeout", "schema_enforcement_failed"}


def _is_error_content(content: str) -> bool:
    return content.startswith('{"ok":false')


def convert_messages(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Сообщения нашего формата в формат Anthropic. История только дописывается, прошлое не меняется.

    Ход ассистента с `raw` уходит ровно из `raw` (размышления с подписями, в исходном порядке, пустые тоже):
    по документации размышления возвращаются без изменений, иначе 400 или работа по чужим размышлениям.
    Подряд идущие user и tool сливаются в одно сообщение (tool_result раньше текста).
    Точка кеша одна: последний блок последнего сообщения (запись кеша идёт только в точках, а проверка
    смотрит назад на 20 блоков и находит прошлую запись). Ещё одна точка стоит на system.
    """
    out: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []

    def flush() -> None:
        if results or texts:
            out.append({"role": "user", "content": [*results, *texts]})
            results.clear()
            texts.clear()

    for msg in messages:
        role = msg["role"]
        if role == "assistant":
            flush()
            if msg.get("raw"):
                blocks = [dict(b) for b in msg["raw"]]
            else:
                blocks = []
                if msg.get("content"):
                    blocks.append({"type": "text", "text": msg["content"]})
                for call in msg.get("tool_calls", ()):
                    blocks.append(
                        {"type": "tool_use", "id": call["id"], "name": call["name"], "input": dict(call["arguments"])}
                    )
                if not blocks:
                    blocks.append({"type": "text", "text": "[пустой ответ]"})
            out.append({"role": "assistant", "content": blocks})
        elif role == "tool":
            block: dict[str, Any] = {
                "type": "tool_result",
                "tool_use_id": msg["tool_call_id"],
                "content": msg["content"],
            }
            if _is_error_content(msg["content"]):
                block["is_error"] = True
            results.append(block)
        else:
            texts.append({"type": "text", "text": msg["content"]})
    flush()
    if out and out[-1]["role"] == "user":
        out[-1]["content"][-1]["cache_control"] = dict(EPHEMERAL)
    return out


class AnthropicGateway(HttpGateway):
    provider = "anthropic"

    def __init__(
        self,
        model: str,
        *,
        key_name: str | None = None,
        key: Callable[[], Secret] | None = None,
        prices: PriceTable | None = None,
        base_url: str = DEFAULT_BASE_URL,
        max_tokens: int = 16000,
        effort: str | None = None,
        timeout: float = 600.0,
        version: str = DEFAULT_VERSION,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if key is None:
            if key_name is None:
                raise ValueError("нужно имя ключа (key_name) или функция key")
            name = key_name
            key = lambda: get_key(name)  # noqa: E731
        price = (prices or PriceTable.load()).price_for(self.provider, model)
        super().__init__(model=model, price=price, base_url=base_url, key=key, timeout=timeout, client=client)
        self._max_tokens = max_tokens
        self._effort = effort  # output_config.effort; None — по умолчанию модели
        self._version = version

    def _url(self) -> str:
        return f"{self._base_url}/v1/messages"

    def _headers(self, secret: Secret | None) -> dict[str, str]:
        assert secret is not None
        return {
            "x-api-key": secret.reveal(),
            "anthropic-version": self._version,
            "content-type": "application/json",
        }

    def _build(self, system: str, messages: Sequence[Mapping[str, Any]], tools: Sequence[ToolSpec]) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": self.model, "max_tokens": self._max_tokens}
        if tools:  # без инструментов (описание таблиц) поле не отправляется; порядок: tools, system, messages
            payload["tools"] = [{"name": t.name, "description": t.description, "input_schema": dict(t.schema)} for t in tools]
        payload["system"] = [{"type": "text", "text": system, "cache_control": dict(EPHEMERAL)}]
        payload["messages"] = convert_messages(messages)
        if self._effort:
            payload["output_config"] = {"effort": self._effort}
        return payload

    def _error_text(self, data: Any) -> str:
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            return str(data["error"].get("message", ""))
        return ""

    def _is_unretryable_429(self, data: Any) -> bool:
        try:
            return data["error"]["details"]["error_code"] == "enforced_spend_limit_reached"
        except (KeyError, TypeError):
            return False

    def _parse(self, data: Mapping[str, Any]) -> ModelReply:
        content = data["content"]
        stop = data["stop_reason"]
        if stop == "refusal":
            raise ModelError("refusal", "модель отказалась отвечать", retryable=False)
        if stop == "pause_turn":
            raise ModelProtocolError("сервер вернул pause_turn: серверных инструментов у агента нет")
        text = "".join(b["text"] for b in content if b["type"] == "text")
        calls = tuple(
            ToolCall(b["id"], b["name"], dict(b["input"])) for b in content if b["type"] == "tool_use"
        )
        usage = data["usage"]
        reply_usage = usage_with_money(
            self,
            uncached=int(usage.get("input_tokens", 0)),
            cache_read=int(usage.get("cache_read_input_tokens", 0) or 0),
            cache_write=int(usage.get("cache_creation_input_tokens", 0) or 0),
            output=int(usage["output_tokens"]),
        )
        mapped = "max_tokens" if stop in _TRUNCATED else ("tool_use" if calls and stop == "tool_use" else stop)
        raw = tuple(dict(b) for b in content)  # как пришли, в исходном порядке
        return ModelReply(text, calls, mapped, reply_usage, raw)
