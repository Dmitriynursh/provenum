"""Предпросмотр отправки модели (`source.preview`): настоящий текст, собранный тем же кодом, что и ход агента.

Ничего не отправляется, модель не нужна, в журнал ничего не пишется. `schema` — часть запроса про источник и карту таблиц
(`analyst.agent.context.schema_text`), `result` — пример ответа на запрос по настоящим данным источника через тот же `ToolRuntime`
и ту же политику уровня: строки, маленькие группы и скрытые колонки убираются так же, как при ходе.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from analyst.contracts import KnowledgeMode, SendLevel, ToolCall, TurnLimits
from analyst.service import hidden as hidden_mod
from analyst.service import agent_source as src
from analyst.service.agent_svc import project_notes
from analyst.service.presets import today_of
from analyst.agent import words
from analyst.service import i18n
from analyst.service.errors import ServiceError
from analyst.service.i18n import T
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service.rpc import Context

SAMPLE_GROUP_TYPES = ("text", "char", "varchar", "citext")


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def sample_queries(tables: Any, hidden: set[str], limit: int = 4) -> list[str]:
    """Запросы-примеры: число строк по значениям текстовой колонки. Скрытые колонки в разрез не берутся. Первый, чьи итоги можно показать, и есть пример."""
    out: list[str] = []
    for t in sorted(tables, key=lambda t: (-(t.rows_estimate or 0), t.name)):  # самая большая таблица первой
        for c in t.columns:
            if not t.readable or f"{t.name}.{c.name}".lower() in hidden or not c.type.lower().startswith(SAMPLE_GROUP_TYPES):  # без права таблицу не запрашиваем
                continue
            schema, _, name = t.name.partition(".")
            ref = f"{_quote(schema)}.{_quote(name)}" if name else _quote(schema)
            col = _quote(c.name)
            out.append(f"SELECT {col} AS value, count(*) AS n FROM {ref} GROUP BY {col} ORDER BY n DESC LIMIT 10")
            if len(out) >= limit:
                return out
    return out


async def preview(ctx: Context, root: Path, source: str, level: int, hidden: list[str] | None) -> dict[str, Any]:
    from analyst.agent.context import schema_text
    from analyst.agent.loop import TurnParams, context_inputs
    from analyst.agent.policy import SendPolicy
    from analyst.agent.runtime import ToolRuntime
    from analyst.app import AutoShapeClassifier
    from analyst.checks import SqlChecker, SqlPassportBuilder
    from analyst.guard import SqlGuard

    doc = pj.load_doc(root)
    entry = _entry(doc, source)
    su = await src.setup(ctx, root, doc, entry, hidden=hidden, level=level)
    kn = await src.knowledge(ctx, root, doc, su)
    params = TurnParams("", su.source_id, KnowledgeMode.CONFIRMED, su.level, TurnLimits(), today_of(root), project_notes(root, kn, doc, su), su.dialect, i18n.lang())
    words.use(i18n.lang())  # предпросмотр говорит на языке программы, как и ход
    schema = schema_text(context_inputs(params, kn))
    result: str | None = None
    sqls = sample_queries(kn.tables(), {h.lower() for h in su.hidden}) if su.level is not SendLevel.SCHEMA else []
    if sqls:
        known = {t.name for t in kn.tables()}
        known |= {part for name in known for part in name.split(".")}
        known |= {c.name for t in kn.tables() for c in t.columns}
        runtime = ToolRuntime(
            task="", source=su.source_id, executor=su.ex, knowledge=kn, checker=SqlChecker(SqlGuard()), classifier=AutoShapeClassifier(lambda _s: root),
            passports=SqlPassportBuilder(), human=None, policy=SendPolicy(su.level, known),  # type: ignore[arg-type] - вопросов человеку здесь нет
            hidden_for=lambda q, r: hidden_mod.hidden_positions(q.sql, su.env, len(r.columns), su.sql_dialect, su.tcols),
            before_query=lambda q: hidden_mod.agent_needs_human(q.sql, su.env, su.sql_dialect, su.tcols), hidden_columns=su.hidden, run_limits=su.run_limits,
        )
        for sql in sqls:
            outcome = await runtime.call_tool(ToolCall("preview", "query_run", {"sql": sql}))
            result = outcome.content
            if '"shape":"rows"' not in result or su.level is SendLevel.ROWS:  # итоги (или строки уровня 3) показаны модели: это и есть пример
                break
    return {"schema": schema, "result": result}


def _entry(doc: dict[str, Any], source: str) -> dict[str, Any]:
    """Источник по номеру: база или файлы проекта (любой источник-файл, как и `local`, значит файлы проекта целиком)."""
    found = sv.find(doc, source) if source != src.LOCAL else None
    if found is None or found.get("type") == "file":
        loc = src.local_entry(doc)
        if loc is None:
            raise ServiceError("not_found", T("s_agent_svc_006"))
        return loc
    return found
