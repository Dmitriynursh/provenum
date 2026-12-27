from __future__ import annotations

import asyncio
import itertools
import json
from collections.abc import Callable, Coroutine
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from analyst.agent import Agent
from analyst.contracts import KnowledgeMode, SendLevel, TurnLimits
from analyst.models import RecordedGateway
from agent_stubs import (
    GROUPED,
    PURCHASES,
    SUPPLIERS,
    ScriptedHuman,
    StubChecker,
    StubClassifier,
    StubExecutor,
    StubKnowledge,
    StubPassports,
)


from agent_support import run  # noqa: E402,F401


_IDS = itertools.count(1)


class Rig:
    def __init__(self, tmp_path: Path, script: list[Any], **overrides: Any) -> None:
        self.knowledge = overrides.pop("knowledge", StubKnowledge([PURCHASES, SUPPLIERS]))
        self.executor = overrides.pop(
            "executor",
            StubExecutor({GROUPED: (["supplier", "total"], [{"supplier": "Альфа", "total": Decimal("1200.50")}])}),
        )
        self.checker = overrides.pop("checker", StubChecker())
        self.classifier = overrides.pop("classifier", StubClassifier())
        self.gateway = RecordedGateway(script)
        self.human = overrides.pop("human", ScriptedHuman())
        self.sleeps: list[float] = []
        self._ids = _IDS

        async def sleep(seconds: float) -> None:
            self.sleeps.append(seconds)

        self.ticks = 0.0
        self.tick_step = 0.0

        def stopwatch() -> float:
            self.ticks += self.tick_step
            return self.ticks

        self.agent = Agent(
            gateway=self.gateway,
            executor=self.executor,
            knowledge_for=lambda source, mode: self.knowledge,
            checker=self.checker,
            classifier=self.classifier,
            passports=StubPassports(),
            journal_dir=tmp_path / "journals",
            today=lambda: date(2026, 12, 25),
            new_turn_id=lambda: f"t-{next(self._ids):04d}",
            sleep=sleep,
            stopwatch=stopwatch,
            **overrides,
        )

    def ask(self, task: str = "Сколько закупили у поставщика Альфа?", **kw: Any) -> Any:
        return run(
            self.agent.run(
                task,
                source="demo",
                knowledge=kw.pop("knowledge", KnowledgeMode.AUTO),
                level=kw.pop("level", SendLevel.AGGREGATES),
                human=kw.pop("human", self.human),
                limits=kw.pop("limits", TurnLimits()),
            )
        )


@pytest.fixture
def rig(tmp_path: Path) -> Callable[..., Rig]:
    def make(script: list[Any], **overrides: Any) -> Rig:
        return Rig(tmp_path, script, **overrides)

    return make


from agent_support import direct, server_info  # noqa: E402


@pytest.fixture(scope="session")
def projects(tmp_path_factory):
    """Изученные проекты учебных баз (настоящее изучение ядра, один раз на прогон тестов)."""
    from analyst.knowledge import learn_project
    from analyst.knowledge.discover import DiscoverConfig
    from analyst.sources import PostgresConfig, PostgresExecutor

    info = server_info()
    root = tmp_path_factory.mktemp("projects")
    out = {}
    for db in ("bench_clear", "bench_codes"):
        direct(db, "select 1")  # пропуск, если базы нет
        r = info["reader"]
        ex = PostgresExecutor(PostgresConfig(info["host"], int(info["port"]), db, r["user"], r["password"], ssl="disable", timezone="UTC"), db, root / f"{db}-res")
        asyncio.run(learn_project(ex, db, root / db, config=DiscoverConfig(timezone="UTC")))
        out[db] = root / db
    return out
