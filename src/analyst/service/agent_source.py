"""Источник агента: база (PostgreSQL) или файлы проекта (DuckDB), одним кодом для хода и для предпросмотра отправки.

Файлы проекта для агента один источник `local`: все таблицы файлов видны вместе, их можно соединять. За один ход агент работает с одним
источником; если в проекте и база, и файлы, выбор: явно приложенный, источник шагов анализа, единственный, иначе вопрос человеку.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from analyst.contracts import SendLevel
from analyst.service import analyses as an
from analyst.service import hidden as hidden_mod
from analyst.service import learn_svc
from analyst.service import sources as sv
from analyst.service.errors import ServiceError
from analyst.service.i18n import T
from analyst.service.rpc import Context

LOCAL = "local"


def local_entry(pdoc: dict[str, Any]) -> dict[str, Any] | None:
    """Файлы проекта как один источник; уровень отправки у них самый строгий из заданных, скрытые колонки объединены."""
    files = [e for e in sv.entries(pdoc) if e.get("type") == "file"]
    if not files:
        return None
    hidden = sorted({h for e in files for h in (e.get("hidden") or [])})
    return {"id": LOCAL, "type": "local", "name": "local", "hidden": hidden, "send_level": min(int(e.get("send_level", 2)) for e in files),
            "file_ids": [e["id"] for e in files], "limits": None}


def candidates(pdoc: dict[str, Any]) -> list[dict[str, Any]]:
    out = [e for e in sv.entries(pdoc) if e.get("type") == "postgres"]
    loc = local_entry(pdoc)
    return [*out, *([loc] if loc else [])]


def pick(pdoc: dict[str, Any], adoc: dict[str, Any], attach: list[dict[str, str]]) -> dict[str, Any] | None:
    """Явно приложенный, потом источник шагов анализа, потом единственный; None — спросить человека."""
    cands = {e["id"]: e for e in candidates(pdoc)}
    file_ids = set((cands.get(LOCAL) or {}).get("file_ids", []))

    def resolve(sid: str | None) -> dict[str, Any] | None:
        if sid is None:
            return None
        if sid == LOCAL or sid in file_ids:
            return cands.get(LOCAL)
        return cands.get(sid)

    by_id = {s["id"]: s for s in adoc["steps"]}
    for a in attach:
        if a["kind"] == "source" and (e := resolve(a["id"])):
            return e
    for a in attach:
        if a["kind"] == "step" and a["id"] in by_id and (e := resolve(by_id[a["id"]].get("source"))):
            return e
    used = [s.get("source") for s in adoc["steps"] if s.get("kind") == "sql" and s.get("source")]
    for sid in reversed(used):
        if e := resolve(sid):
            return e
    return next(iter(cands.values())) if len(cands) == 1 else None


def tables_entry(pdoc: dict[str, Any], attach: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Источник выбранных таблиц. Таблицы одного вопроса из одного источника (файлы проекта — один источник `local`).
    Старое окно присылало таблицу без источника: это можно, если источник в проекте один."""
    tabs = [a for a in attach if a["kind"] == "table"]
    if not tabs:
        return None
    cands = {e["id"]: e for e in candidates(pdoc)}
    file_ids = set((cands.get(LOCAL) or {}).get("file_ids", []))

    def resolve(sid: str) -> dict[str, Any] | None:
        return cands.get(LOCAL) if sid == LOCAL or sid in file_ids else cands.get(sid)

    found: dict[str, dict[str, Any]] = {}
    for a in tabs:
        entry = resolve(a["source"]) if a.get("source") else (next(iter(cands.values())) if len(cands) == 1 else None)
        if entry is None:
            raise ServiceError("bad_request", T("s_scope_no_source"), T("s_scope_no_source_fix"))
        found[entry["id"]] = entry
    for a in attach:  # явно приложенный источник другой, чем у таблиц, — тоже смешение
        if a["kind"] == "source" and (entry := resolve(a["id"])) is not None:
            found[entry["id"]] = entry
    if len(found) > 1:
        raise ServiceError("bad_request", T("s_scope_mixed"), T("s_scope_mixed_fix"))
    return next(iter(found.values()))


def selected_tables(kn: Any, attach: list[dict[str, Any]]) -> list[str]:
    """Полные имена выбранных таблиц по каталогу источника. Нет такой, название неоднозначно или нет права — отказ до обращения к модели."""
    tables = {t.name: t for t in kn.tables()}
    out: list[str] = []
    for a in attach:
        if a["kind"] != "table":
            continue
        hit = learn_svc.resolve([a["id"]], tables)
        if not hit:
            raise ServiceError("not_found", T("s_scope_no_table", name=a["id"]), T("s_scope_no_table_fix"))
        if len(hit) > 1:
            raise ServiceError("bad_request", T("s_scope_ambiguous", name=a["id"]), T("s_scope_ambiguous_fix"))
        name = next(iter(hit))
        if not tables[name].readable:
            raise ServiceError("no_access", T("s_scope_no_access", name=name), T("s_scope_no_access_fix"))
        if name not in out:
            out.append(name)
    return out


def sql_tables(kn: Any, dialect: str) -> Any:
    """Какие таблицы источника читает запрос: полные имена из каталога. Алиасы, CTE, подзапросы, кавычки и регистр — разбор запроса,
    а не поиск слов. None — запрос не разобрался: при выбранных таблицах это отказ."""

    def names(sql: str) -> set[str] | None:
        found = learn_svc.tables_of(sql, dialect)
        if found is None:
            return None
        known = [t.name for t in kn.tables()]
        low = {k.lower() for k in known}
        # имя со схемой, которого в каталоге нет (таблица новее каталога): остаётся как есть, чтобы граница о нём спросила
        return learn_svc.resolve(found, known) | {n for n in found if "." in n and n not in low}

    return names


@dataclass
class Setup:
    entry: dict[str, Any]
    ex: Any
    source_id: str
    dialect: str  # язык запросов в подсказке и описаниях инструментов
    sql_dialect: str  # для разбора скрытых колонок
    hidden: list[str]
    level: SendLevel
    env: dict[str, set[str]] = field(default_factory=dict)
    tcols: dict[str, list[str]] = field(default_factory=dict)
    local: bool = False
    run_limits: Any = None


async def setup(ctx: Context, root: Path, pdoc: dict[str, Any], entry: dict[str, Any], *, hidden: list[str] | None = None, level: int | None = None) -> Setup:
    from analyst.contracts import Limits

    lvl = SendLevel(int(level if level is not None else entry.get("send_level", 2)))
    hidden_list = sorted(dict.fromkeys(hidden if hidden is not None else (entry.get("hidden") or [])))
    env = hidden_mod.env_from_source(hidden_list)
    if entry["id"] == LOCAL:
        ex = await an.local_executor(ctx, root)
        tcols = {t.name.lower(): [c["name"] for c in t.columns] for t in ex.tables()} if env else {}
        return Setup(entry, ex, LOCAL, "DuckDB", "duckdb", hidden_list, lvl, env, tcols, True, Limits())
    ex = await sv.get_executor(ctx, root, pdoc, entry)
    tcols = await an.catalog_table_columns(ex) if env else {}
    lim = entry.get("limits") or sv.DEFAULT_LIMITS
    return Setup(entry, ex, entry["id"], "PostgreSQL", "postgres", hidden_list, lvl, env, tcols, False, Limits(seconds=float(lim["seconds"]), rows=int(lim["rows"])))


def _cols(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value.lower()}
    if isinstance(value, dict):
        return {str(k).lower() for k in value}
    if isinstance(value, list | tuple):
        return {str(x).lower() for x in value if isinstance(x, str)}
    return set()


class NoHidden:
    """Знания без всего, что рассказывает о скрытых человеком колонках: значения кодов, даты, единицы, ключи и вопросы про них.
    Скрытие может случиться уже после изучения, поэтому знания чистятся при каждом ходе и при предпросмотре, а не только при записи."""

    def __init__(self, inner: Any, hidden: list[str]) -> None:
        self._inner = inner
        self._hidden: dict[str, set[str]] = {}
        for path in hidden:
            table, _, col = path.rpartition(".")
            self._hidden.setdefault(table.lower(), set()).add(col.lower())

    def _touches(self, f: Any) -> bool:
        mine = self._hidden.get(f.table.lower(), set())
        data = f.data or {}
        refs: set[str] = set()
        for key in ("column", "columns", "unit_column", "date", "from", "name", "value_column"):
            refs |= _cols(data.get(key))
        if f.kind.value == "measure":
            import re as _re

            refs |= {w.lower() for w in _re.findall(r"[A-Za-z_][A-Za-z0-9_]*", str(data.get("sql") or ""))}
        if f.kind.value == "table":
            refs = set()  # описание таблицы: чистятся только подписи скрытых колонок (ниже), сама таблица остаётся
        if refs & mine:
            return True
        if f.kind.value == "relation":
            target = str(data.get("to") or "").lower()
            return bool(_cols(data.get("to_columns")) & self._hidden.get(target, set()))
        return False

    def tables(self) -> Any:
        return self._inner.tables()

    def _kept(self, f: Any) -> Any:
        if f.kind.value == "table" and isinstance(f.data.get("columns"), dict):
            mine = self._hidden.get(f.table.lower(), set())
            if mine & {str(k).lower() for k in f.data["columns"]}:
                import dataclasses

                return dataclasses.replace(f, data={**f.data, "columns": {k: v for k, v in f.data["columns"].items() if str(k).lower() not in mine}})
        return f

    def facts(self, table: str | None = None) -> Any:
        return tuple(self._kept(f) for f in self._inner.facts(table) if not self._touches(f))

    def _dropped_ids(self) -> set[str]:
        return {f.id for f in self._inner.facts() if self._touches(f)}  # знания пополняются по ходу: ответ не запоминается

    def search(self, text: str, limit: int = 20) -> Any:
        drop = self._dropped_ids()
        return tuple(x for x in self._inner.search(text, 200) if getattr(x, "id", None) not in drop)[:limit]

    def __getattr__(self, name: str) -> Any:
        if name == "questions":
            inner = self._inner.questions

            def questions() -> Any:
                drop = self._dropped_ids()
                return tuple(q for q in inner() if not (set(q.facts) & drop))

            return questions
        return getattr(self._inner, name)


async def knowledge(ctx: Context, root: Path, pdoc: dict[str, Any], su: Setup) -> Any:
    kn = await _knowledge(ctx, root, pdoc, su)
    return an.with_timezone(NoHidden(kn, su.hidden), root) if su.hidden else kn


async def _knowledge(ctx: Context, root: Path, pdoc: dict[str, Any], su: Setup) -> Any:
    """Знания для хода: все таблицы источника из каталога, а сведения о них — у тех, что уже изучены (`learn_svc.LiveKnowledge`)."""
    cat = await learn_svc.catalog(ctx, root, pdoc, su.source_id)
    return an.with_timezone(learn_svc.LiveKnowledge(root, su.source_id, cat, {LOCAL, *su.entry.get("file_ids", [])}), root)


def preparer(ctx: Context, root: Path, su: Setup, kn: Any, say: Any) -> Any:
    """Изучение таблиц по ходу работы агента: описание таблицы или запрос к ней. Возвращает находки «изучено не полностью».
    Описанные за ход таблицы изучаются вместе: агент смотрит их подряд, чтобы соединить, и связь нужна ему до запроса."""
    seen: list[str] = []

    async def prepare(*, table: str | None = None, sql: str | None = None) -> list[Any]:
        if table is not None:
            if table not in seen:
                seen.append(table)
            names = seen[-4:] if table in seen[-4:] else [table]
        else:
            names = list(learn_svc.tables_of(sql or "", su.sql_dialect) or ())
        found = await learn_svc.for_names(ctx, root, su.source_id, names, say)
        kn.refresh()
        return found

    return prepare
