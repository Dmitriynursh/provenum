"""Шлюз для сервера с протоколом OpenAI Chat Completions (свой сервер, vLLM, llama.cpp и т. п.) на httpx.

Адрес задаётся снаружи (`base_url`, например http://127.0.0.1:8000/v1). Кеш у таких серверов автоматический
по общему началу запроса: шлюз только держит начало запроса неизменным.
Расход сервер обязан вернуть в `usage`; нет расхода — ошибка, а не нулевая цена.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import httpx

from analyst.contracts import ModelReply, ToolCall, ToolSpec
from analyst.models.base import ModelConfigError, ModelError, ModelProtocolError
from analyst.models.keys import Secret, get_key
from analyst.models.pricing import PriceTable
from analyst.models.stream import ChatCollector
from analyst.models.wire import HttpGateway, usage_with_money

_FINISH = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use"}


def convert_messages(system: str, messages: Sequence[Mapping[str, Any]], *, echo_reasoning: bool = False) -> list[dict[str, Any]]:
    """`echo_reasoning` — вернуть модели её рассуждения (`reasoning_content`): DeepSeek без них отвечает отказом 400 на втором шаге с инструментами."""
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for msg in messages:
        role = msg["role"]
        if role == "assistant":
            item: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
            calls = msg.get("tool_calls")
            if calls:
                item["tool_calls"] = [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": json.dumps(c["arguments"], ensure_ascii=False, separators=(",", ":")),
                        },
                    }
                    for c in calls
                ]
                if not item["content"]:
                    item["content"] = None
            elif not item["content"]:
                item["content"] = "[пустой ответ]"
            if echo_reasoning:
                for block in msg.get("raw") or ():
                    if block.get("type") == "reasoning" and block.get("field") == "reasoning_content":
                        item["reasoning_content"] = block["text"]
            out.append(item)
        elif role == "tool":
            out.append({"role": "tool", "tool_call_id": msg["tool_call_id"], "content": msg["content"]})
        else:
            if out[-1]["role"] == "user":  # строгие серверы не любят два user подряд
                out[-1]["content"] += "\n\n" + msg["content"]
            else:
                out.append({"role": "user", "content": msg["content"]})
    return out


class OpenAICompatGateway(HttpGateway):
    provider = "openai_compat"

    def __init__(
        self,
        model: str,
        *,
        base_url: str,
        key_name: str | None = None,
        key: Callable[[], Secret] | None = None,
        prices: PriceTable | None = None,
        max_tokens: int = 16000,
        max_tokens_field: str = "max_tokens",
        timeout: float = 600.0,
        client: httpx.AsyncClient | None = None,
        stream: bool = False,
        echo_reasoning: bool = False,
    ) -> None:
        if not base_url:
            raise ModelConfigError("не задан адрес сервера (base_url)")
        if key is None and key_name is not None:
            name = key_name
            key = lambda: get_key(name)  # noqa: E731
        price = (prices or PriceTable.load()).price_for(self.provider, model)
        super().__init__(model=model, price=price, base_url=base_url, key=key, timeout=timeout, client=client, stream=stream)
        self._echo_reasoning = echo_reasoning
        self._max_tokens = max_tokens
        self._max_tokens_field = max_tokens_field  # у новых серверов OpenAI — max_completion_tokens

    def _collector(self) -> ChatCollector:
        return ChatCollector()

    def _stream_fields(self) -> dict[str, Any]:
        return {"stream": True, "stream_options": {"include_usage": True}}

    def _usage_missing(self, data: Mapping[str, Any]) -> bool:
        usage = data.get("usage")
        return not isinstance(usage, Mapping) or "prompt_tokens" not in usage or "completion_tokens" not in usage

    def _url(self) -> str:
        return f"{self._base_url}/chat/completions"

    def _headers(self, secret: Secret | None) -> dict[str, str]:
        headers = {"content-type": "application/json"}
        if secret is not None:
            headers["authorization"] = f"Bearer {secret.reveal()}"
        return headers

    def _build(self, system: str, messages: Sequence[Mapping[str, Any]], tools: Sequence[ToolSpec]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            self._max_tokens_field: self._max_tokens,
            "messages": convert_messages(system, messages, echo_reasoning=self._echo_reasoning),
        }
        if tools:
            payload["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": dict(t.schema)}}
                for t in tools
            ]
        return payload

    def _parse(self, data: Mapping[str, Any]) -> ModelReply:
        choice = data["choices"][0]
        message = choice["message"]
        finish = choice["finish_reason"]
        if finish == "content_filter" or message.get("refusal"):
            raise ModelError("refusal", "модель отказалась отвечать", retryable=False)
        usage = data.get("usage")
        if not isinstance(usage, dict) or "prompt_tokens" not in usage or "completion_tokens" not in usage:
            raise ModelProtocolError("сервер не вернул расход токенов (usage): деньги посчитать нельзя")
        cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0)
        prompt = int(usage["prompt_tokens"])
        reply_usage = usage_with_money(
            self, uncached=max(prompt - cached, 0), cache_read=cached, cache_write=0, output=int(usage["completion_tokens"])
        )
        calls: list[ToolCall] = []
        broken = False
        for raw in message.get("tool_calls") or ():
            fn = raw["function"]
            try:
                args = json.loads(fn["arguments"]) if fn["arguments"] else {}
            except (json.JSONDecodeError, TypeError):
                args, broken = {}, True
            if not isinstance(args, dict):
                args, broken = {}, True
            calls.append(ToolCall(raw["id"], fn["name"], args))
        stop = _FINISH.get(finish, finish)
        if broken:  # вызов с обрезанными или битыми аргументами выполнять нельзя
            stop = "max_tokens"
        # Рассуждения сервера (vLLM: поле reasoning, раньше reasoning_content) пишутся в журнал. Обратно они уходят только
        # тому, кто этого требует (`echo_reasoning`): документация vLLM не требует, а разбирает вызовы только из content.
        raw: tuple[dict[str, Any], ...] = ()
        for field in ("reasoning", "reasoning_content"):
            if message.get(field):
                raw = ({"type": "reasoning", "field": field, "text": str(message[field])},)
                break
        return ModelReply(message.get("content") or "", tuple(calls), stop, reply_usage, raw)
