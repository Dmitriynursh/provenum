"""`knowledge.effect`: что изменит ответ на вопрос, одной и той же величиной при каждом варианте.

Считается по данным настоящим запросом через исполнителя источника (та же защита, пределы и срок, что у проверок); скрытые
колонки не раскрываются; не уложились в срок или честно посчитать нельзя — `None`. Вариант «другое» в расчёт не входит.
Считается только то, что считается честно: главная дата (мера по месяцам, общие для вариантов месяцы) и повторы строк (итог с повторами и без).
Результат помнится, пока не изменились знания и язык.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from analyst.contracts import Author, FactKind, KnowledgeMode, Limits, Query
from analyst.knowledge import fields as F
from analyst.service import analyses as an
from analyst.service import knowledge_svc as ks
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service.errors import ServiceError
from analyst.service.i18n import T, lang
from analyst.service.rpc import Context
from analyst.service.util import fmt_value
from analyst.text.svc_ru import MONEY_NAMES

SECONDS = 25.0
MAX_MONTHS = 12
_CACHE: dict[tuple[str, str, str, str], dict[str, Any] | None] = {}


def _quote_table(name: str) -> str:
    return ".".join('"' + part.replace('"', '""') + '"' for part in name.split("."))


def _col(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _measure(st: Any, table: str, hidden: set[str]) -> tuple[str, str] | None:
    """(выражение, подпись) главной меры таблицы, если она складывается по времени, не скрыта и единицы в строках одни; иначе None — считаем строки."""
    facts = [f for f in st.facts() if f.kind is FactKind.MEASURE and f.table == table and f.status.value != "rejected"
             and (f.data or {}).get(F.ADDITIVE) == F.ADDITIVE_YES and not (f.data or {}).get(F.UNIT_COLUMN)]
    for f in sorted(facts, key=lambda f: f.id):
        expr = str((f.data or {}).get(F.SQL) or (f.data or {}).get(F.NAME) or "")
        label = str((f.data or {}).get(F.NAME) or expr)
        words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", expr.lower()))
        if expr and not (words & {h.rsplit(".", 1)[-1].lower() for h in hidden if h.lower().startswith(table.lower() + ".")}):
            return expr, label
    return _money_column(st, table, hidden)


MONEY_WORDS = re.compile("(" + MONEY_NAMES + ")", re.I)
NUMERIC_TYPES = ("int", "numeric", "decimal", "float", "double", "real", "bigint", "smallint", "hugeint")


def _money_column(st: Any, table: str, hidden: set[str]) -> tuple[str, str] | None:
    """Мера не названа в знаниях: берётся числовая колонка с денежным названием (не ключ, не скрытая), если в таблице нет колонки единиц.
    Единица в строках разная (валюта) — сложение несопоставимо, тогда мер нет и считаются строки."""
    t = next((x for x in st.tables() if x.name == table), None)
    if t is None:
        return None
    if any(f.kind is FactKind.MEASURE and f.table == table and (f.data or {}).get(F.UNIT_COLUMN) for f in st.facts()):
        return None
    keys = {c.lower() for f in st.facts() if f.table == table and f.kind in (FactKind.KEY, FactKind.GRAIN) for c in ((f.data or {}).get(F.COLUMNS) or [])}
    mine = {h.rsplit(".", 1)[-1].lower() for h in hidden if h.lower().startswith(table.lower() + ".")}
    for c in t.columns:
        if c.type.lower().startswith(NUMERIC_TYPES) and MONEY_WORDS.search(c.name) and c.name.lower() not in keys | mine:
            return _col(c.name), c.name
    return None


async def _executor(ctx: Context, root: Path, doc: dict[str, Any], entry: dict[str, Any]) -> tuple[Any, str]:
    if entry.get("type") == "file":
        return await an.local_executor(ctx, root), "local"
    return await sv.get_executor(ctx, root, doc, entry), entry["id"]


async def _rows(ex: Any, source: str, sql: str) -> list[dict[str, Any]]:
    res = await ex.run(Query(sql, source, Author.CHECK), Limits(seconds=SECONDS - 5))
    try:
        return await ex.read(res.ref, 0, max(res.rows, 1))
    finally:
        ex.release(res.ref)


def _name_in_analyses(root: Path, column: str | None) -> str | None:
    """Как мера названа в анализах человека: «sum(amount) AS Выручка» -> «Выручка». Нет такого названия — None."""
    if not column:
        return None
    pat = re.compile(r'(?is)\bsum\(\s*(?:[\w"]+\.)?"?' + re.escape(column) + r'"?\s*\)\s+as\s+(?:"([^"]+)"|(\w+))')
    for aid in an.list_ids(root):
        try:
            doc = an.load(root, aid)
        except ServiceError:
            continue
        for st in doc["steps"]:
            if st.get("kind") == "sql":
                m = pat.search(an.sql_of(root, aid, st))
                if m:
                    return m.group(1) or m.group(2)
    return None


def _measure_text(label: str | None, monthly: bool) -> str:
    if label is None:
        return str(T("s_effect_rows_by_month" if monthly else "s_effect_rows"))
    return str(T("s_effect_sum_by_month" if monthly else "s_effect_sum", col=label))


async def _main_date(st: Any, q: Any, options: list[tuple[str, str]], ex: Any, source: str, hidden: set[str], root: Path | None = None) -> dict[str, Any] | None:
    table = q.table
    meas = _measure(st, table, hidden)
    agg, label = (f"sum({meas[0]})", meas[1]) if meas else ("count(*)", None)
    per: dict[str, dict[str, Any]] = {}
    for oid, _ in options:
        column = oid.split(":", 1)[1] if ":" in oid else ""
        if not column or f"{table}.{column}".lower() in {h.lower() for h in hidden}:
            return None  # скрытую дату по месяцам не показываем
        sql = (f"SELECT CAST(date_trunc('month', {_col(column)}) AS date) AS m, {agg} AS v FROM {_quote_table(table)} "
               f"WHERE {_col(column)} IS NOT NULL GROUP BY 1 ORDER BY 1")
        per[oid] = {str(r["m"])[:7]: r["v"] for r in await _rows(ex, source, sql) if r["m"] is not None and r["v"] is not None}
    common = sorted(set.intersection(*(set(v) for v in per.values()))) if per else []
    common = common[-MAX_MONTHS:]
    if not common:
        return None
    out = []
    for oid, _ in options:
        vals = [per[oid][m] for m in common]
        out.append({"id": oid, "points": [{"label": m, "value": fmt_value(v)} for m, v in zip(common, vals, strict=True)], "total": fmt_value(sum(vals))})
    return {"measure": _measure_text((_name_in_analyses(root, label) if root else None) or label, True), "options": out}


async def _duplicates(st: Any, q: Any, options: list[tuple[str, str]], ex: Any, source: str, hidden: set[str], root: Path | None = None) -> dict[str, Any] | None:
    table = q.table
    meas = _measure(st, table, hidden)
    agg, label = (f"sum({meas[0]})", meas[1]) if meas else ("count(*)", None)
    ref = _quote_table(table)
    with_rows = await _rows(ex, source, f"SELECT {agg} AS v FROM {ref}")
    without = await _rows(ex, source, f"SELECT {agg} AS v FROM (SELECT DISTINCT * FROM {ref}) AS d")
    if not with_rows or not without or with_rows[0]["v"] is None or without[0]["v"] is None:
        return None
    totals = {"keep": fmt_value(with_rows[0]["v"]), "dedupe": fmt_value(without[0]["v"])}
    if any(oid not in totals for oid, _ in options):
        return None
    return {"measure": _measure_text((_name_in_analyses(root, label) if root else None) or label, False), "options": [{"id": oid, "points": [], "total": totals[oid]} for oid, _ in options]}


async def effect(ctx: Context, root: Path, question: str) -> dict[str, Any] | None:
    st = ks.store(root, KnowledgeMode.CONFIRMED)
    q = next((x for x in (st._questions if st is not None else ()) if x.id == question), None)  # noqa: SLF001 - и отвеченные тоже
    if st is None or q is None:
        raise ServiceError("not_found", T("s_effect_no_question"))
    if q.kind not in ("main_date", "duplicate_rows"):
        return None
    doc = pj.load_doc(root)
    entry = sv.find(doc, ks._owner_of(root, doc, q.table))  # noqa: SLF001
    key = (str(root), question, ks.knowledge_fp(root) + "|" + ",".join(sorted(entry.get("hidden") or [])), lang())
    if key in _CACHE:
        return _CACHE[key]
    options = [(oid, label) for oid, label in zip(ks._option_ids(q), q.question.options, strict=False) if oid not in q.free_text]  # noqa: SLF001
    hidden = set(entry.get("hidden") or [])
    result: dict[str, Any] | None
    try:
        ex, source = await _executor(ctx, root, doc, entry)
        work = _main_date if q.kind == "main_date" else _duplicates
        result = await asyncio.wait_for(work(st, q, options, ex, source, hidden, root), timeout=SECONDS)
    except Exception:  # noqa: BLE001 - срок, защита, сбой запроса: честно посчитать не вышло
        result = None
    _CACHE[key] = result
    return result
