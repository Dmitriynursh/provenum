"""Фабрика для `python -m bench run --agent bench_recorded:make` в тестах: настоящее приложение, ответы модели записаны.

Подставной шлюз живёт здесь, в тестах, а не в `analyst/app.py`.
"""

from __future__ import annotations

from pathlib import Path

from agent_stubs import RefGateway

from analyst.app import Application, Paths

SCRIPTS: dict[str, list] = {}  # текст вопроса -> ответы модели
PATHS: dict[str, Paths] = {}


class ByQuestionGateway:
    def __init__(self) -> None:
        self._sink = None
        self._inner = None

    def bind(self, sink) -> None:
        self._sink = sink
        self._inner = None

    def ensure_ready(self) -> None:
        return None

    async def complete(self, system, messages, tools):
        if self._inner is None:
            question = str(messages[0]["content"]).split("\n", 2)[1]
            self._inner = RefGateway(list(SCRIPTS[question]))
            self._inner.bind(self._sink)
        return await self._inner.complete(system, messages, tools)


def make(taskset, today):
    return Application(
        gateway=ByQuestionGateway(),
        paths=PATHS["paths"],
        project_for=lambda source: Path(taskset.projects) / source,  # как делает analyst.app.make
        today=today,
    )


make.network = False  # записанные ответы не ходят в сеть: осмотру не нужны ключ и цена; остальной осмотр остаётся
