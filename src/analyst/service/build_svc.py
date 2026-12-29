"""Дашборд по таблице без модели: предложение по знаниям и типам (`options`) и сборка анализа с плитками (`build`).

Запросы строятся выражениями sqlglot для PostgreSQL и DuckDB (файлы), не склейкой строк; в текст попадает только `{{period.start}}` и
`{{period.end}}` вместо меток. Шаги — те же, что у `step.save` (`an.apply_draft`), плитки — через `dashboards.py`, расчёт — как `dashboard.refresh`.
Всё, что запись меняет в проекте, идёт одним изменением: одна отмена убирает и анализ, и дашборд.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlglot import exp

from analyst.contracts import FactKind, FactStatus, KnowledgeMode
from analyst.knowledge import fields as F
from analyst.knowledge.schema import ColumnSchema, TableSchema
from analyst.knowledge.semantics import NOT_MEASURE_NAME as _NOT_A_MEASURE
from analyst.knowledge.semantics import PERCENT_UNITS, PRICE_NAME, RATIO_NAME
from analyst.service import analyses as an
from analyst.service import dashboards as dsh
from analyst.service import knowledge_svc as ks
from analyst.service import learn_svc
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service.errors import ServiceError
from analyst.service.files import batch
from analyst.service.presets import today_in
from analyst.service.i18n import T, unit_name
from analyst.service.rpc import Context
from analyst.service.util import now, slug, unique

MAX_MEASURES = 6
MAX_DIMS = 3
SUGGEST_MEASURES, SUGGEST_DIMS = 3, 2  # отмечено заранее: дюжина плиток читается, тридцать — нет
GRAINS = ("day", "week", "month", "quarter", "year")
AGGS = ("sum", "avg", "min", "max", "count")
PERIOD_PARAM = "period"
ROWS = ""  # «колонка» показателя «число строк» в предложении; в плане — null
_NUMERIC = ("int", "num", "float")
_DATES = ("date", "ts")


# --- помощники ----------------------------------------------------------------------------------------------------


def _edge(text: Any, last: bool) -> date | None:
    """Край диапазона из знаний («ГГГГ-ММ-ДД», «ГГГГ-ММ» или «ГГГГ»): начало или конец периода."""
    s = str(text or "").strip()[:10]
    try:
        if len(s) == 10:
            return date.fromisoformat(s)
        if len(s) == 7:
            d = date.fromisoformat(s + "-01")
            return (_add_months(d, 1) - timedelta(days=1)) if last else d
        if len(s) == 4 and s.isdigit():
            return date(int(s), 12, 31) if last else date(int(s), 1, 1)
    except ValueError:
        return None
    return None


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def default_period(until: date | None, today: date) -> tuple[date, date]:
    """Последние полные 12 месяцев до «данные по»: конец периода не входит. Нет даты данных — до начала нынешнего месяца."""
    last = until or today
    nxt = last + timedelta(days=1)
    end = nxt if nxt.day == 1 else date(last.year, last.month, 1)  # последний день месяца — месяц полный, иначе он не берётся
    return _add_months(end, -12), end


def pick_grain(start: date | None, end: date | None) -> str:
    if start is None or end is None or end < start:
        return "month"
    days = (end - start).days + 1
    if days <= 62:
        return "day"
    if days <= 366 * 4:
        return "month"
    return "quarter" if days <= 366 * 15 else "year"


def _label(c: ColumnSchema | TableSchema) -> str:
    """Короткое название: первая часть описания до «;» или «:» («Сумма заказа: итог по всем строкам» → «Сумма заказа»), иначе имя."""
    head = re.split(r"[;:]\s", (c.comment or "").strip(), maxsplit=1)[0].strip(" .")
    return head if 3 <= len(head) <= 60 else c.name


def _title(t: TableSchema, entry: dict[str, Any], full: str) -> str:
    """Название дашборда: описание таблицы, у файла — название источника, иначе «Таблица …»."""
    label = _label(t)
    if label != t.name:
        return label
    name = str(entry.get("name") or "").strip() if entry.get("type") == "file" else ""
    return name[:60] if name else str(T("s_bo_title", table=_short(full)))


def _short(full: str) -> str:
    return full.split(".", 1)[-1]


class _Facts:
    """Нужное из знаний об одной таблице."""

    def __init__(self, root: Path, full: str, hidden: set[str]) -> None:
        st = ks.store(root, KnowledgeMode.CONFIRMED)
        facts = [f for f in (st.facts(full) if st is not None else ()) if f.status is not FactStatus.REJECTED and f.table == full]
        self.store, self.facts = st, facts
        self.keys: set[str] = set()
        self.single: set[str] = set()  # колонка, которая одна находит строку: разбивки по ней не бывает
        self.fk: set[str] = set()
        self.refs: dict[str, str] = {}  # колонка -> таблица, на которую она ссылается
        self.codes: dict[str, int | None] = {}
        self.dates: dict[str, dict[str, Any]] = {}
        self.units: dict[str, dict[str, Any]] = {}  # колонка меры -> {unit, unit_column}
        self.measures: dict[str, str] = {}  # колонка -> additive («да», «нет», «не по времени»)
        self.duplicates = 0
        for f in facts:
            d = f.data
            if f.kind in (FactKind.KEY, FactKind.GRAIN):
                own_key = [str(c) for c in d.get(F.COLUMNS) or ()]
                self.keys.update(own_key)
                if len(own_key) == 1:
                    self.single.update(own_key)
            elif f.kind is FactKind.RELATION:
                own = [str(c) for c in d.get(F.FROM) or ()]
                self.fk.update(own)
                if len(own) == 1 and d.get(F.TO):
                    self.refs[own[0]] = str(d.get(F.TO))
            elif f.kind is FactKind.CODE:
                dist = d.get(F.DISTINCT)
                self.codes[str(d.get(F.COLUMN))] = int(dist) if isinstance(dist, int | float) else None
            elif f.kind is FactKind.DATE:
                self.dates[str(d.get(F.COLUMN))] = dict(d)
            elif f.kind is FactKind.UNIT:
                self.units[str(d.get(F.COLUMN))] = {"unit": d.get(F.UNIT), "unit_column": d.get(F.UNIT_COLUMN)}
            elif f.kind is FactKind.MEASURE:
                col = str(d.get(F.NAME) or "")
                self.measures[col] = str(d.get(F.ADDITIVE) or "")
                if d.get(F.UNIT_COLUMN) and col not in self.units:
                    self.units[col] = {"unit": None, "unit_column": d.get(F.UNIT_COLUMN)}
            elif f.kind is FactKind.TABLE and d.get(F.DUPLICATE_ROWS):
                self.duplicates = max(self.duplicates, int(d.get(F.DUPLICATE_ROWS) or 0))
                if d.get(F.DUPLICATES_POLICY) == "count_once":
                    self.duplicates = 0
        self.hidden = hidden

    def is_fraction(self, c: ColumnSchema) -> bool:
        return bool(RATIO_NAME.search(c.name) or PRICE_NAME.search(c.name))  # только по имени колонки: слова из описания дают ложные срабатывания


# --- таблица и колонки ------------------------------------------------------------------------------------------------


async def _table(ctx: Context, root: Path, doc: dict[str, Any], source: str, table: str, *, refresh_rights: bool) -> tuple[dict[str, Any], str, TableSchema, str, dict[str, TableSchema]]:
    """Запись источника, полное имя в каталоге, схема таблицы, имя для запросов (у файла без схемы)."""
    entry = sv.file_entry(doc, source, table) if source == "local" else sv.find(doc, source)
    key = learn_svc._source_key(root, doc, source)  # noqa: SLF001
    if entry.get("type") == "file":
        cat = await learn_svc.catalog(ctx, root, doc, source)
        full = f"main.{entry['table']}"
        found = learn_svc.resolve([full], cat)
        if len(found) != 1:
            raise ServiceError("not_found", T("s_rows_no_table"))
        return entry, next(iter(found)), cat[next(iter(found))], entry["table"], cat
    cat = await learn_svc.catalog(ctx, root, doc, key, whole=True)
    found = learn_svc.resolve([table], cat)
    if len(found) != 1:
        raise ServiceError("not_found", T("s_rows_no_table"))
    full = next(iter(found))
    if not cat[full].readable:
        cat, _ = await learn_svc._without_blocked(ctx, root, doc, key, cat, {full}, refresh_rights, None)  # noqa: SLF001 - без права: ошибка сразу
    return entry, full, cat[full], full, cat


def _usable(t: TableSchema, hidden: set[str], full: str) -> list[ColumnSchema]:
    """Колонки, которые можно читать и которые человек не скрыл."""
    h = {x.lower() for x in hidden}
    return [c for c in t.columns if c.readable and f"{full}.{c.name}".lower() not in h]


# --- предложение --------------------------------------------------------------------------------------------------------


def suggest(root: Path, full: str, t: TableSchema, entry: dict[str, Any], learned: dict[str, Any], today: date, cat: dict[str, TableSchema]) -> dict[str, Any]:
    """BuildOptions из знаний и типов. Колонка без права или скрытая человеком не предлагается."""
    cols = _usable(t, set(entry.get("hidden") or ()), full)
    fx = _Facts(root, full, set(entry.get("hidden") or ()))
    by_name = {c.name: c for c in cols}
    warnings: list[str] = []
    # даты
    cand: list[tuple[int, int, ColumnSchema]] = []
    for i, c in enumerate(cols):
        if c.family not in _DATES:
            continue
        role = str((fx.dates.get(c.name) or {}).get(F.ROLE, "")).lower()
        rank = 0 if role == F.ROLE_MAIN else 1 if c.name in fx.dates and role != F.ROLE_VALID_TO else 3 if role == F.ROLE_VALID_TO else 2
        cand.append((rank, i, c))
    dates = []
    precise = fx.store.data_until(full) if fx.store is not None else None
    for rank, _, c in sorted(cand, key=lambda x: x[:2]):
        d = fx.dates.get(c.name) or {}
        start = _edge(d.get(F.MIN), False)
        end = _edge(precise, True) if rank == 0 and precise else _edge(d.get(F.MAX), True)
        dates.append({"column": c.name, "label": _label(c), "from": start.isoformat() if start else None, "until": end.isoformat() if end else None})
    main = dates[0] if dates else None
    grain = pick_grain(_edge(main["from"], False), _edge(main["until"], True)) if main else None
    # показатели
    units_cols = {u["unit_column"] for u in fx.units.values() if u.get("unit_column")}
    measures: list[dict[str, Any]] = []  # «число строк» в предложении нет: план просит его как { column: null, agg: "count" }
    ranked: list[tuple[int, int, dict[str, Any]]] = []
    for i, c in enumerate(cols):
        if c.family not in _NUMERIC or c.name in fx.fk or c.name in units_cols or c.name in fx.codes:
            continue
        if _NOT_A_MEASURE.search(c.name):
            continue
        add = fx.measures.get(c.name)
        info = fx.units.get(c.name) or {}
        unit_col = info.get("unit_column")
        agg, note = "sum", None
        if add == F.ADDITIVE_NOT_BY_TIME:
            agg, note = "avg", str(T("s_bo_note_stock"))
        elif add == F.ADDITIVE_NO:
            agg, note = "avg", str(T("s_bo_note_nonadditive"))
        elif fx.is_fraction(c) or str(info.get("unit") or "").lower() in PERCENT_UNITS:
            agg, note = "avg", str(T("s_bo_note_ratio"))
        aggs = ["avg", "min", "max"] if agg == "avg" else ["sum", "avg", "min", "max"]
        usable_unit = not unit_col or unit_col in by_name
        lone = c.name in fx.keys  # в маленькой таблице и сумма бывает без повторов: выбрать её можно, заранее не отмечается
        item: dict[str, Any] = {"column": c.name, "label": _label(c), "unit": (unit_name(str(info["unit"])) if info.get("unit") else None), "agg": agg, "aggs": aggs, "suggested": usable_unit and not lone}
        if note:
            item["note"] = note
        if unit_col and not usable_unit:
            item["note"] = str(T("s_bo_unit_unreadable", column=unit_col))
        ranked.append((2 if lone else 0 if (c.name in fx.measures or c.name in fx.units) else 1, i, item))
        if unit_col and usable_unit:
            warnings.append(str(T("s_bo_unit_split", column=c.name, unit=unit_col)))
    for _, _, item in sorted(ranked, key=lambda x: x[:2]):
        measures.append(item)
    left = SUGGEST_MEASURES
    for item in measures:
        if item["suggested"]:
            left -= 1
            if left < 0:
                item["suggested"] = False
    # разрезы: колонки со знанием о значениях (коды), логические; ключи, даты и сами показатели не предлагаются
    dims: list[dict[str, Any]] = []
    refs = {own[0]: target for own, target, _, _ in t.foreign if len(own) == 1} | fx.refs  # объявленные в базе ссылки и найденные при изучении
    skip = {c["column"] for c in dates} | fx.single | {m["column"] for m in measures if m["column"]}
    for c in cols:
        if c.name in skip and c.name not in fx.codes:
            continue
        if c.name in fx.single and c.name not in fx.codes:
            continue
        if c.name not in fx.codes and c.family != "bool" and c.name not in refs:
            continue
        count = fx.codes.get(c.name)
        if count is None and c.name in refs:  # ссылка на справочник: значений не больше, чем в нём строк
            target = cat.get(refs[c.name])
            count = target.rows_estimate if target is not None and target.rows_estimate and target.rows_estimate > 0 else None
        dims.append({"column": c.name, "label": _label(c), "distinct": count, "suggested": False})
    for d in [d for d in dims if d["distinct"] is not None and 2 <= d["distinct"] <= 30 and d["column"] not in units_cols][:SUGGEST_DIMS]:
        d["suggested"] = True
    # остальные разрезы и колонки для «сколько разных»: сами не предлагаются, но выбрать их на плитке можно
    listed = {d["column"] for d in dims} | {d["column"] for d in dates} | {m["column"] for m in measures}
    more = [{"column": c.name, "label": _label(c)} for c in cols if c.name not in listed and c.name not in fx.single and c.family in ("text", "bool", "int")]
    counts = [c.name for c in cols if c.family in ("text", "int") and c.name not in {m["column"] for m in measures}]
    # сомнения
    if fx.duplicates:
        warnings.append(str(T("s_bo_dups")))
    if learned.get("learned") == "partial":
        warnings.append(str(T("s_bo_partial")))
    elif learned.get("learned") != "yes":
        warnings.append(str(T("s_bo_unlearned")))
    if not main:
        warnings.append(str(T("s_bo_no_date")))
    return {"table": _short(full) if entry.get("type") == "file" else full, "source": "local" if entry.get("type") == "file" else entry["id"], "title": _title(t, entry, full),
            "dates": dates, "grain": grain, "measures": measures, "dims": dims, "moreDims": more, "counts": counts, "warnings": list(dict.fromkeys(warnings))}


async def options(ctx: Context, root: Path, doc: dict[str, Any], source: str, table: str, say: Any) -> dict[str, Any]:
    """Изучает таблицу, если ещё не изучена, и собирает предложение. Без права читать — отказ сразу, без обращения к данным."""
    entry, full, t, _, cat = await _table(ctx, root, doc, source, table, refresh_rights=True)
    key = learn_svc._source_key(root, doc, source)  # noqa: SLF001
    await learn_svc.learn(ctx, root, source, [full], say)
    learned = learn_svc.learned_view(root, full, key, learn_svc._local_ids(doc))  # noqa: SLF001
    return suggest(root, full, t, entry, learned, today_in(str(doc.get("timezone") or "UTC")), cat)


# --- сборка ---------------------------------------------------------------------------------------------------------------


def _ident(name: str) -> exp.Identifier:
    return exp.to_identifier(name, quoted=True)


def _col(name: str) -> exp.Column:
    return exp.column(_ident(name))


def _agg_expr(agg: str, col: str | None) -> exp.Expression:
    if col is None:
        return exp.Count(this=exp.Star())
    c = _col(col)
    return {"sum": exp.Sum, "avg": exp.Avg, "min": exp.Min, "max": exp.Max, "count": exp.Count}[agg](this=c)


def _period_sql(sql: str) -> str:
    return sql.replace("'__PERIOD_START__'", "{{period.start}}").replace("'__PERIOD_END__'", "{{period.end}}")


def make_sql(*, table: str, schema: str | None, dialect: str, date_col: str | None, grain: str | None, agg: str, col: str | None, value: str,
             dim: str | None, unit: str | None, period_alias: str, by_time: bool) -> str:
    """Запрос плитки: показатель (число), по времени (линия) или по разрезу (столбцы). Единица или валюта показателя — всегда отдельный разрез."""
    tbl = exp.Table(this=_ident(table), db=_ident(schema) if schema else None)
    selects: list[exp.Expression] = []
    group: list[int] = []
    if by_time and date_col and grain:
        trunc = exp.Cast(this=exp.DateTrunc(unit=exp.Literal.string(grain), this=_col(date_col)), to=exp.DataType.build("date"))
        selects.append(exp.alias_(trunc, _ident(period_alias)))
        group.append(len(selects))
    if dim:
        selects.append(exp.alias_(_col(dim), _ident(dim)))
        group.append(len(selects))
    if unit and unit != dim:
        selects.append(exp.alias_(_col(unit), _ident(unit)))
        group.append(len(selects))
    selects.append(exp.alias_(_agg_expr(agg, col), _ident(value)))
    q = exp.select(*selects).from_(tbl)
    if date_col:
        c = _col(date_col)
        q = q.where(exp.GTE(this=c, expression=exp.Literal.string("__PERIOD_START__"))).where(exp.LT(this=_col(date_col), expression=exp.Literal.string("__PERIOD_END__")))
    if group:
        q = q.group_by(*[exp.Literal.number(i) for i in group])
        if by_time:
            q = q.order_by(exp.Literal.number(1))
        else:
            q = q.order_by(exp.Ordered(this=exp.Literal.number(len(selects)), desc=True))
    return _period_sql(q.sql(dialect=dialect))


def _agg_word(agg: str) -> str:
    return str(T(f"s_bo_agg_{agg}"))


def check_plan(plan: dict[str, Any], opts: dict[str, Any], cols: dict[str, ColumnSchema]) -> None:
    """План должен состоять из того, что предложено: колонки есть, читаются, показателей до 6, разрезов до 3."""
    dates = {d["column"] for d in opts["dates"]}
    if plan["date"] is not None and plan["date"] not in dates:
        raise ServiceError("bad_request", T("s_bo_bad_date"))
    if plan["date"] is None and (plan.get("grain") or plan.get("period")):
        raise ServiceError("bad_request", T("s_bo_no_date_plan"))
    if plan["grain"] is not None and plan["grain"] not in GRAINS:
        raise ServiceError("bad_request", T("s_bo_bad_grain"))
    if plan["period"] is not None:
        try:
            s, e = date.fromisoformat(plan["period"]["start"]), date.fromisoformat(plan["period"]["end"])
        except (KeyError, TypeError, ValueError):
            raise ServiceError("bad_request", T("s_bo_bad_period")) from None
        if e <= s:
            raise ServiceError("bad_request", T("s_bo_bad_period"))
    ms = plan["measures"]
    if not 1 <= len(ms) <= MAX_MEASURES:
        raise ServiceError("bad_request", T("s_bo_measures_count", n=MAX_MEASURES))
    allowed = {m["column"]: m for m in opts["measures"]}
    allowed[ROWS] = {"aggs": ["count"]}  # число строк есть всегда
    seen: set[tuple[Any, str]] = set()
    for m in ms:
        key = m["column"] or ROWS
        if key not in allowed:
            raise ServiceError("bad_request", T("s_bo_bad_measure", name=str(m["column"])[:60]))
        if m["agg"] not in allowed[key]["aggs"]:
            raise ServiceError("bad_request", T("s_bo_bad_agg", name=str(m["column"] or "")[:60]), T("s_bo_bad_agg_fix", aggs=", ".join(allowed[key]["aggs"])))
        if (m["column"], m["agg"]) in seen:
            raise ServiceError("bad_request", T("s_bo_dup_measure"))
        seen.add((m["column"], m["agg"]))
    dims = plan["dims"]
    known = {d["column"] for d in opts["dims"]}
    if len(dims) > MAX_DIMS or len(set(dims)) != len(dims) or any(d not in known for d in dims):
        raise ServiceError("bad_request", T("s_bo_bad_dims", n=MAX_DIMS))


async def build(ctx: Context, root: Path, doc: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    """Создаёт анализ с шагами и дашборд с плитками одним изменением проекта. Расчёт — отдельным заданием (его запускает команда)."""
    title = p["title"].strip()
    if not title or len(title) > 120:
        raise ServiceError("bad_request", T("s_m_analysis_001"))
    plan = p["plan"]
    source, table = p["source"], p["table"]
    entry, full, t, tname, cat = await _table(ctx, root, doc, source, table, refresh_rights=True)
    key = learn_svc._source_key(root, doc, source)  # noqa: SLF001
    learned = learn_svc.learned_view(root, full, key, learn_svc._local_ids(doc))  # noqa: SLF001
    today = today_in(str(doc.get("timezone") or "UTC"))
    opts = suggest(root, full, t, entry, learned, today, cat)
    usable = {c.name: c for c in _usable(t, set(entry.get("hidden") or ()), full)}
    check_plan(plan, opts, usable)
    fx = _Facts(root, full, set(entry.get("hidden") or ()))
    dialect = "duckdb" if entry.get("type") == "file" else "postgres"
    schema = None if entry.get("type") == "file" else full.partition(".")[0]
    name = tname if entry.get("type") == "file" else full.partition(".")[2]
    date_col, grain = plan["date"], (plan["grain"] or ("month" if plan["date"] else None))
    if plan["date"] is not None and not plan["grain"]:
        grain = opts["grain"] or "month"
    if date_col is not None:
        if plan["period"]:
            start, end = date.fromisoformat(plan["period"]["start"]), date.fromisoformat(plan["period"]["end"])
        else:
            main = next(d for d in opts["dates"] if d["column"] == date_col)
            start, end = default_period(_edge(main["until"], True), today)
        params = an.params_store([{"name": PERIOD_PARAM, "label": str(T("s_bo_param")), "type": "date_range", "value": {"start": start.isoformat(), "end": end.isoformat()}}])
    else:
        params = {}
    source_id = "local" if entry.get("type") == "file" else entry["id"]
    was = pj.trust_store(ctx).is_trusted(root)
    aid = unique(slug(title, "analysis"), set(an.list_ids(root)))
    period_alias = str(T("s_bo_col_period"))
    tiles: list[tuple[dict[str, Any], str]] = []  # (шаг, вид плитки)
    with batch(root, str(T("s_bo_label", title=title)), now()):
        adoc = {"id": aid, "title": title, "params": params, "steps": [], "seq": 0}
        an.save(ctx, root, adoc, str(T("s_bo_label", title=title)))

        def add(draft: dict[str, Any]) -> dict[str, Any]:
            _, step = an.apply_draft(ctx, root, aid, {"source": source_id, **draft}, "user")
            return step

        add({"kind": "text", "title": str(T("s_bo_intro_title")), "text": _intro(opts, plan, fx, entry)})
        for m in plan["measures"]:
            col, agg = m["column"], m["agg"]
            if not col:
                label, value, col_name = str(T("s_bo_rows")), str(T("s_bo_rows")), None
            else:
                value, col_name = f"{_agg_word(agg)} {col}", col
                label = str(T("s_bo_measure", name=_label(usable[col]), agg=_agg_word(agg).lower()))
            unit = (fx.units.get(col or "") or {}).get("unit_column") if col else None
            if unit and unit not in usable:
                raise ServiceError("bad_request", T("s_bo_unit_unreadable", column=unit))
            base = dict(table=name, schema=schema, dialect=dialect, date_col=date_col, grain=grain, agg=agg, col=col_name, value=value, unit=unit, period_alias=period_alias)
            chosen = {"source": opts["source"], "table": opts["table"], "date": date_col, "measures": [{"column": col_name, "agg": agg}], **({"unit": unit} if unit else {}),
                      "values": [value], "alias": period_alias}

            def sql_draft(title: str, dim: str | None, by_time: bool, chosen: dict[str, Any] = chosen, base: dict[str, Any] = base) -> dict[str, Any]:
                """Шаг вместе с выбором: собранную плитку потом меняют теми же кнопками на дашборде (`tile_svc`)."""
                from analyst.service.tile_svc import sql_hash

                sql = make_sql(**base, dim=dim, by_time=by_time)
                return {"kind": "sql", "title": title, "sql": sql, "pick": {**chosen, "grain": grain if by_time else None, "dims": [dim] if dim else [], "title": title, "hash": sql_hash(sql)}}

            num = add({**sql_draft(label, None, False),
                       "chart": ({"type": "table", "y": [value]} if unit else {"type": "number", "y": [value]})})
            tiles.append((num, "table" if unit else "number"))
            if date_col:
                line = add({**sql_draft(str(T("s_bo_by_time", name=label)), None, True),
                            "chart": {"type": "line", "x": period_alias, "y": [value], **({"series": unit} if unit else {})}})
                tiles.append((line, "line"))
            for dim in plan["dims"]:
                chart: dict[str, Any] = {"type": "bar", "x": dim, "y": [value], "limit": 10}
                if agg in ("sum", "count") and not unit:
                    chart["other"] = True  # «остальные» складываются только там, где это сумма и единица одна
                if unit and unit != dim:
                    chart["series"] = unit
                step = add({**sql_draft(str(T("s_bo_by_dim", name=label, dim=_label(usable[dim]))), dim, False), "chart": chart})
                tiles.append((step, "bar"))
        did = dsh.new_id(root, title)
        dash = {"id": did, "title": title, "own": aid, "layout": 2, "params": dict(params), "tiles": []}
        x = y = row = 0  # row — высота нынешнего ряда: следующий начинается под самой высокой плиткой
        order = {"number": 0, "table": 1, "line": 1, "bar": 2}  # числа сверху, потом время (итог по валютам — рядом со своей линией), потом разрезы
        for i, (step, kind) in enumerate(sorted(tiles, key=lambda s: order[s[1]]), 1):
            w, h = (3, 2) if kind == "number" else (6, 4)
            if x + w > 12 or (row and h != row):
                x, y, row = 0, y + row, 0
            row = max(row, h)
            dash["tiles"].append({"id": f"t{i}", "analysis": aid, "step": step["id"], "title": step["title"], "at": {"x": x, "y": y, "w": w, "h": h},
                                  "params": {PERIOD_PARAM: PERIOD_PARAM} if params else {}, "ignores": []})
            x += w
        dsh.save(ctx, root, dash, str(T("s_bo_label", title=title)))
    pj.trust_store(ctx).refresh_if(root, was)
    return {"analysis": aid, "dashboard": did}


def _intro(opts: dict[str, Any], plan: dict[str, Any], fx: _Facts, entry: dict[str, Any]) -> str:
    lines = [str(T("s_bo_intro", table=opts["table"]))]
    names = {m["column"]: m for m in opts["measures"]}
    for m in plan["measures"]:
        o = names.get(m["column"] or ROWS) or {}
        lines.append("- " + (str(T("s_bo_rows")) if not m["column"] else f"{_agg_word(m['agg'])} {m['column']}") + (f": {o['note']}" if o.get("note") else ""))
    lines += [str(w) for w in opts["warnings"]]
    return "\n".join(lines)
