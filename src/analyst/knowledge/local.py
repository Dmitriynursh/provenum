"""Изучение таблиц из файлов (источник «местный», DuckDB): тот же порядок решений, что для PostgreSQL.

Различия вынесены сюда и в ``schema.family``: каталог берётся из таблиц исполнителя (в файлах нет объявленных ключей,
внешних ключей и комментариев — всё остальное выводится по данным и названиям), запросы идут только через
``LocalExecutor.run`` (изолированный процесс, защита диалекта DuckDB, пределы времени и строк). Правил здесь нет.

    learned = await learn_local(executor, "local", project_dir)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from analyst.contracts import Limits, Query, Result
from analyst.knowledge.discover import DiscoverConfig, Learned
from analyst.knowledge.learn import learn_project
from analyst.knowledge.schema import ColumnSchema, TableSchema
from analyst.local.executor import LocalExecutor

SCHEMA = "main"  # в защите DuckDB таблицы файлов доступны как main.<имя>; в знаниях они так и называются


class LocalProbe:
    """Приводит ``LocalExecutor`` к тому, что читает ``Discoverer``: ``run``, ``read``, ``schema``, ``release``."""

    def __init__(self, executor: LocalExecutor) -> None:
        self._ex = executor

    async def run(self, query: Query, limits: Limits) -> Result:
        return await self._ex.run(query, limits)

    async def read(self, ref: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        return await self._ex.read(ref, offset, limit)

    def release(self, ref: str) -> None:
        """Служебный результат изучения не остаётся на диске (значения из чужих файлов)."""
        self._ex.release(ref)

    async def schema(self) -> dict[str, TableSchema]:
        out: dict[str, TableSchema] = {}
        for e in self._ex.tables():
            if e.kind == "snapshot":
                continue
            t = TableSchema(f"{SCHEMA}.{e.name}", "r", "", e.rows)
            for i, c in enumerate(e.columns, 1):
                t.columns.append(ColumnSchema(c["name"], str(c["type"]).lower(), True, "", i))
            out[t.name] = t
        return out


async def learn_local(
    executor: LocalExecutor,
    source: str,
    project: Path,
    *,
    sql_dir: Path | None = None,
    config: DiscoverConfig | None = None,
) -> Learned:
    """Изучает все таблицы файлов проекта и пишет ``<project>/knowledge/``. Время и строки — пределы ``config.limits``."""
    return await learn_project(LocalProbe(executor), source, project, sql_dir=sql_dir, config=config)  # type: ignore[arg-type]
