"""Записанные ответы модели для службы: сценарий лежит в JSON-файле, путь в PROVENUM_TEST_SCRIPT.

Элементы: {"text", "calls": [{"id","name","arguments"}], "stop"} или {"sleep": секунды} перед следующим ответом.
`{{FIRST}}`, `{{LAST}}` в тексте заменяются номерами результатов, которые уже вернул query_run/step_write.
"""

from __future__ import annotations

import asyncio
import json
import os
from decimal import Decimal

from analyst.contracts import ModelReply, ToolCall, Usage
from analyst.models import RecordedGateway


class _Gw(RecordedGateway):
    def __init__(self, items):
        super().__init__([])
        self._items = items
        self._show = lambda _text: None

    def show_text(self, callback):
        self._show = callback

    async def complete(self, system, messages, tools):
        self.calls += 1
        self._sink.append("model.sent", provider="recorded", model="recorded", system=system, messages=json.loads(json.dumps(list(messages), default=str)), tools=[t.name for t in tools])
        while self._items and "sleep" in self._items[0]:
            await asyncio.sleep(self._items.pop(0)["sleep"])
        item = self._items.pop(0)
        refs = []
        for m in messages:
            if m["role"] == "tool" and m["name"] in ("query_run", "step_write"):
                head = json.loads(str(m["content"]).split("\n", 1)[0])
                if head.get("ok") and head.get("ref"):
                    refs.append(head["ref"])
        text = item.get("text", "")
        for piece in item.get("stream", ()):  # что модель «уже написала» к этому мгновению
            self._show(piece)
            await asyncio.sleep(0.25)
        if refs:
            text = text.replace("{{FIRST}}", refs[0]).replace("{{LAST}}", refs[-1])
        calls = tuple(ToolCall(c["id"], c["name"], c["arguments"]) for c in item.get("calls", ()))
        return ModelReply(text, calls, item.get("stop", "tool_use" if calls else "end_turn"),
                          Usage(input_tokens=100, output_tokens=10, money=Decimal(item.get("money", "0.01"))))


def make():
    with open(os.environ["PROVENUM_TEST_SCRIPT"], encoding="utf-8") as f:
        return _Gw(json.load(f))
