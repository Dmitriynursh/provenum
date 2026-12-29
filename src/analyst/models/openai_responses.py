"""Шлюз OpenAI Responses API на httpx: новые модели OpenAI вызывают инструменты только через него, а не через Chat Completions.

Сверено с документацией 2026-12-29 (developers.openai.com: responses/create, reasoning, function-calling, prompt-caching).
Сервер ничего не хранит (`store: false`): вся история уходит каждый раз, вместе с зашифрованными рассуждениями прошлых шагов.
Кеш у поставщика автоматический по общему началу запроса.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import httpx

from analyst.contracts import ModelReply, ToolCall, ToolSpec
from analyst.models.base import ModelConnectionError, ModelError, ModelProtocolError
from analyst.models.keys import Secret
from analyst.models.pricing import PriceTable
from analyst.models.stream import ResponsesCollector
from analyst.models.wire import HttpGateway, usage_with_money

DEFAULT_BASE_URL = "https://api.openai.com/v1"


def convert_messages(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Наша история в `input`. Ход модели с `raw` уходит ровно теми элементами, какими пришёл (рассуждения, phase, id)."""
    out: list[dict[str, Any]] = []
    for msg in messages:
        role = msg["role"]
        if role == "assistant":
            if msg.get("raw"):
                calls = {c["id"] for c in msg.get("tool_calls", ())}
                # оборванный вызов в историю не идёт: вызов без результата сервер не принимает
                out.extend(dict(b) for b in msg["raw"] if b.get("type") != "function_call" or b.get("call_id") in calls)
                continue
            if msg.get("content"):
                out.append({"role": "assistant", "content": msg["content"]})
            for call in msg.get("tool_calls", ()):
                out.append({"type": "function_call", "call_id": call["id"], "name": call["name"],
                            "arguments": json.dumps(call["arguments"], ensure_ascii=False, separators=(",", ":"))})
        elif role == "tool":
            out.append({"type": "function_call_output", "call_id": msg["tool_call_id"], "output": msg["content"]})
        else:
            out.append({"role": "user", "content": msg["content"]})
    return out


class OpenAIResponsesGateway(HttpGateway):
    provider = "openai"

    def __init__(
        self,
        model: str,
        *,
        key: Callable[[], Secret],
        prices: PriceTable | None = None,
        base_url: str = DEFAULT_BASE_URL,
        max_tokens: int = 16000,
        timeout: float = 600.0,
        client: httpx.AsyncClient | None = None,
        stream: bool = False,
    ) -> None:
        price = (prices or PriceTable.load()).price_for(self.provider, model)
        super().__init__(model=model, price=price, base_url=base_url, key=key, timeout=timeout, client=client, stream=stream)
        self._max_tokens = max_tokens

    def _collector(self) -> ResponsesCollector:
        return ResponsesCollector()

    def _usage_missing(self, data: Mapping[str, Any]) -> bool:
        return data.get("status") != "failed" and super()._usage_missing(data)  # у отказа расхода нет: причину назовёт `_parse`

    def _url(self) -> str:
        return f"{self._base_url}/responses"

    def _headers(self, secret: Secret | None) -> dict[str, str]:
        assert secret is not None
        return {"content-type": "application/json", "authorization": f"Bearer {secret.reveal()}"}

    def _build(self, system: str, messages: Sequence[Mapping[str, Any]], tools: Sequence[ToolSpec]) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": self.model, "instructions": system, "max_output_tokens": self._max_tokens, "store": False,
                                   "include": ["reasoning.encrypted_content"]}
        if tools:  # strict выключен: у наших инструментов есть необязательные поля, вход проверяет сама программа
            payload["tools"] = [{"type": "function", "name": t.name, "description": t.description, "parameters": dict(t.schema), "strict": False} for t in tools]
        payload["input"] = convert_messages(messages)
        return payload

    def _parse(self, data: Mapping[str, Any]) -> ModelReply:
        status = data.get("status")
        if status == "failed":
            code = str((data.get("error") or {}).get("code") or "")
            if code in ("server_error", "rate_limit_exceeded", ""):
                raise ModelConnectionError(f"сбой у поставщика ({code or 'без кода'})")
            raise ModelError("request", f"запрос отклонён ({code})", retryable=False)
        why = str((data.get("incomplete_details") or {}).get("reason") or "")
        if why == "content_filter":
            raise ModelError("refusal", "модель отказалась отвечать", retryable=False)
        usage = data.get("usage")
        if not isinstance(usage, Mapping):
            raise ModelProtocolError("сервер не вернул расход токенов (usage): деньги посчитать нельзя")
        text, calls, cut = "", [], status == "incomplete"
        for item in data["output"]:
            if item["type"] == "message":
                for part in item["content"]:
                    if part["type"] == "refusal":
                        raise ModelError("refusal", "модель отказалась отвечать", retryable=False)
                    text += part.get("text", "")
            elif item["type"] == "function_call":
                try:
                    args = json.loads(item["arguments"]) if item["arguments"] else {}
                except ValueError:
                    args = None
                if not isinstance(args, dict):  # вызов с битыми аргументами выполнять нельзя
                    args, cut = {}, True
                calls.append(ToolCall(item["call_id"], item["name"], args))
        details = usage.get("input_tokens_details") or {}
        cached, written = int(details.get("cached_tokens") or 0), int(details.get("cache_write_tokens") or 0)
        money = usage_with_money(self, uncached=max(int(usage["input_tokens"]) - cached - written, 0), cache_read=cached, cache_write=written, output=int(usage["output_tokens"]))
        stop = "max_tokens" if cut else "tool_use" if calls else "end_turn"
        return ModelReply(text, tuple(calls), stop, money, tuple(dict(i) for i in data["output"]))
