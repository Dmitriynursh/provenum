"""Знания о шагах анализа: свойства колонок результата шага выводятся из его SQL и знаний об исходных таблицах.

Местный шаг читает другой шаг: `A = SELECT …, count(*) AS n …`, `Б = SELECT sum(n) FROM A`. Для проверок шаг А — таблица
с именем шага. `with_steps(знания, шаги)` отдаёт обёртку по протоколу `Knowledge`: к настоящим таблицам и знаниям добавлены
таблицы-шаги и выведенные факты в формате знаний проекта. Проверки менять не нужно: Ч-02, Ч-08, Ч-09, Ч-10
читают эти факты как любые другие.

Что выводится (без догадок):
- `count(*)`, `count(x)` — количество, единицы нет, складывается по непересекающимся группам;
- `count(distinct x)` — складывать нельзя (`additive: нет`, `derived: count_distinct`);
- `avg(x)` и отношения (деление с агрегатом) — не складываются (`additive: нет`, `derived: avg` / `ratio`);
- `sum(x)`, `min(x)`, `max(x)` и `x` без изменений — единица и вид меры от `x` (остаток остаётся остатком; единица,
  лежащая в колонке-валюте, сохраняет связь: `unit_column` указывает на колонку шага, если она выведена, а если валюта
  зафиксирована отбором — единица записывается значением);
- зерно: колонки `GROUP BY` (ключ шага); `DISTINCT` — все колонки;
- всё, что не вывелось (выражения над несколькими колонками, `UNION`, неизвестная единица), помечается в факте
  `table` с `role: шаг` полем `unresolved`: проверки отвечают «не проверено», как для таблицы без знаний.

Имя шага в текстах проверок выводится как `шаг «название»`: название берётся из `StepDef.title`, а без него — имя шага.
Служба может подставить своё название, заменив эту подстроку. Факты шага наследуют статус факта-источника (подтверждённое
человеком остаётся подтверждённым); зерно и количество — `verified` (следует из текста запроса).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlglot import exp

from analyst.checks.colprops import date_step_of, projections as _projections
from analyst.checks.know import KnowledgeIndex
from analyst.checks.model import Model, ParseFailure, parse_sql
from analyst.text import M
from analyst.contracts import Column, Fact, FactKind, FactStatus, Knowledge, Table

_NOT_OVER_TIME = {"не по времени", "not_over_time", "snapshot", "balance"}
_NOT_ADDITIVE = {"нет", "no", "false", "none", "not_additive"}


@dataclass(frozen=True, slots=True)
class StepDef:
    name: str  # имя шага: так его читает следующий шаг (`FROM имя`)
    sql: str
    title: str = ""  # название для человека; в текстах проверок подставляется вместо имени


class _Plain:
    """Знания из готовых таблиц и фактов (промежуточный слой для вывода цепочек шагов)."""

    def __init__(self, tables: tuple[Table, ...], facts: tuple[Fact, ...]) -> None:
        self._tables, self._facts = tables, facts

    def tables(self) -> tuple[Table, ...]:
        return self._tables

    def facts(self, table: str | None = None) -> tuple[Fact, ...]:
        return self._facts if table is None else tuple(f for f in self._facts if f.table == table)

    def search(self, text: str, limit: int = 20) -> tuple[Fact | Table, ...]:
        return ()


class StepKnowledge:
    """Реализует `Knowledge`: знания проекта плюс таблицы-шаги."""

    def __init__(self, base: Knowledge, steps: Mapping[str, StepDef | str]) -> None:
        self._base = base
        self._steps: dict[str, StepDef] = {}
        for key, value in steps.items():
            step = value if isinstance(value, StepDef) else StepDef(key, str(value))
            self._steps[step.name.lower()] = step
        self._derived: tuple[tuple[Table, ...], tuple[Fact, ...]] | None = None

    @property
    def project_timezone(self) -> Any:
        return getattr(self._base, "project_timezone", None)

    def step_titles(self) -> dict[str, str]:
        return {name: (s.title or s.name) for name, s in self._steps.items()}

    def _build(self) -> tuple[tuple[Table, ...], tuple[Fact, ...]]:
        if self._derived is None:
            tables: list[Table] = []
            facts: list[Fact] = []
            done: set[str] = set()
            for name in self._steps:
                _derive(self._base, self._steps, name, tables, facts, done, ())
            self._derived = (tuple(tables), tuple(facts))
        return self._derived

    def tables(self) -> tuple[Table, ...]:
        return (*self._base.tables(), *self._build()[0])

    def facts(self, table: str | None = None) -> tuple[Fact, ...]:
        mine = self._build()[1]
        if table is None:
            return (*self._base.facts(), *mine)
        return (*self._base.facts(table), *(f for f in mine if f.table == table.lower()))

    def search(self, text: str, limit: int = 20) -> tuple[Fact | Table, ...]:
        return self._base.search(text, limit)


def with_steps(knowledge: Knowledge, steps: Mapping[str, StepDef | str]) -> Knowledge:
    """Знания проекта плюс шаги анализа (имя шага -> `StepDef` или просто текст SQL)."""
    return StepKnowledge(knowledge, steps)


# --- вывод свойств колонок --------------------------------------------------------------


def _derive(
    base: Knowledge,
    steps: dict[str, StepDef],
    name: str,
    tables: list[Table],
    facts: list[Fact],
    done: set[str],
    stack: tuple[str, ...],
) -> None:
    if name in done or name in stack:
        return
    done.add(name)
    step = steps[name]
    try:
        parsed = parse_sql(step.sql)
    except ParseFailure:
        return
    if not isinstance(parsed.tree, exp.Select):
        return
    for table in parsed.tree.find_all(exp.Table):  # зависимости: шаги, которые читает этот шаг
        dep = table.name.lower()
        if not table.args.get("db") and dep in steps and dep != name:
            _derive(base, steps, dep, tables, facts, done, (*stack, name))
    know = _Plain((*base.tables(), *tables), (*base.facts(), *facts))
    try:
        built = _derive_one(step, parsed, know)
    except Exception:  # noqa: BLE001 - не вывелось: шаг остаётся без таблицы, проверки скажут «не проверено»
        return
    if built is not None:
        tables.append(built[0])
        facts.extend(built[1])


def _fact(step: str, n: int, kind: FactKind, text: str, data: dict[str, Any], status: FactStatus) -> Fact:
    return Fact(f"step:{step}:{n}", step, kind, text, data, status, affects_numbers=kind is not FactKind.KEY)


def _trusted(status: FactStatus) -> FactStatus:
    return status if status in (FactStatus.CONFIRMED, FactStatus.VERIFIED) else FactStatus.ASSUMED


def _derive_one(step: StepDef, parsed: Any, know: Knowledge) -> tuple[Table, list[Fact]] | None:
    kn = KnowledgeIndex(know)
    m = Model(parsed, kn)
    tree: exp.Select = parsed.tree
    roots = [s for s in m.scopes if s.expression is tree]
    if not roots:
        return None
    scope = roots[0]
    name = step.name.lower()
    sources = m.sources(scope)

    # 1. список выходных колонок (звёздочки раскрываются, если колонки известны)
    projections = _projections(m, kn, scope, tree)
    if projections is None:
        return None

    def unparen(node: exp.Expression) -> exp.Expression:
        while isinstance(node, exp.Paren):
            node = node.this
        return node

    # откуда у каждой выходной колонки-«как есть» её значение: (листовой экземпляр, колонка) -> имя в шаге
    passthrough: dict[tuple[tuple[int, str], str], str] = {}
    for out, expr in projections:
        e = unparen(expr)
        if isinstance(e, exp.Column) and not isinstance(e.this, exp.Star):
            o = m.resolve(e, scope)
            if o is not None and o.table is not None and o.column is not None:
                passthrough.setdefault((o.leaf_key, o.column), out)

    out_columns: list[Column] = []
    out_facts: list[Fact] = []
    unresolved: list[str] = []
    counter = 0

    def add(kind: FactKind, text: str, data: dict[str, Any], status: FactStatus) -> None:
        nonlocal counter
        counter += 1
        out_facts.append(_fact(name, counter, kind, text, data, status))

    for out, expr in projections:
        e = unparen(expr)
        ctype, ok = "", True
        if isinstance(e, exp.Count):
            ctype = "bigint"
            if isinstance(e.this, exp.Distinct):
                add(FactKind.MEASURE, M("stp_count_distinct"), {"name": out, "sql": out, "table": name, "additive": "нет", "derived": "count_distinct"},
                    FactStatus.VERIFIED)
            else:
                add(FactKind.MEASURE, M("stp_count"),
                    {"name": out, "sql": out, "table": name, "additive": "да", "derived": "count"}, FactStatus.VERIFIED)
        elif isinstance(e, exp.Avg) or (
            e.find(exp.Div) is not None and e.find(exp.AggFunc) is not None
        ):
            ctype = "numeric"
            kind = "avg" if isinstance(e, exp.Avg) else "ratio"
            add(FactKind.MEASURE, M("stp_avg"),
                {"name": out, "sql": out, "table": name, "additive": "нет", "derived": kind}, FactStatus.VERIFIED)
        elif isinstance(e, (exp.Sum, exp.Min, exp.Max)) or (isinstance(e, exp.Column) and not isinstance(e.this, exp.Star)):
            arg = unparen(e.this) if isinstance(e, (exp.Sum, exp.Min, exp.Max)) else e
            ok = isinstance(arg, exp.Column) and not isinstance(arg.this, exp.Star)
            if ok:
                ok, ctype = _inherit(m, kn, scope, arg, out, name, passthrough, add, aggregate=not isinstance(e, exp.Column))
                if ok and isinstance(e, (exp.Min, exp.Max)):
                    add(FactKind.MEASURE, M("stp_minmax"),
                        {"name": out, "sql": out, "table": name, "additive": "да", "derived": "min" if isinstance(e, exp.Min) else "max"},
                        FactStatus.VERIFIED)
        elif isinstance(e, (exp.DateTrunc, exp.TimestampTrunc)) and isinstance(unparen(e.this), exp.Column):
            src = unparen(e.this)
            o = m.resolve(src, scope)
            if o is not None and o.table and o.column and kn.is_dateish(o.table, o.column):
                ctype = "date"
                for d in kn.dates(o.table):
                    if d.column == o.column and d.role == "main":
                        add(FactKind.DATE, M("stp_date_main", step=name),
                            {"column": out, "role": "main"}, _trusted(d.fact.status))
            else:
                ok = False
        else:
            ok = False
        if not ok:
            unresolved.append(out)
        out_columns.append(Column(out, ctype))

    # зерно: колонки GROUP BY (или все колонки при DISTINCT)
    group = tree.args.get("group")
    key_cols: list[str] | None = None
    if group:
        key_cols = []
        by_sql = {unparen(expr).sql(dialect="postgres").lower(): out for out, expr in projections}
        for g in group.expressions:
            if isinstance(g, exp.Literal) and not g.is_string:
                idx = int(g.this) - 1
                if not 0 <= idx < len(projections):
                    key_cols = None
                    break
                key_cols.append(projections[idx][0])
                continue
            out = by_sql.get(unparen(g).sql(dialect="postgres").lower())
            if out is None:
                key_cols = None
                break
            key_cols.append(out)
    elif tree.args.get("distinct"):
        key_cols = [out for out, _ in projections]
    if key_cols:
        add(FactKind.KEY, M("stp_grain", cols=", ".join(key_cols)), {"columns": key_cols, "unique": True}, FactStatus.VERIFIED)
    date_steps = {out.lower(): step_ for out, expr in projections if (step_ := date_step_of(m, kn, scope, expr))}
    add(FactKind.TABLE, M("stp_result", step=name), {"role": "шаг", "unresolved": unresolved, "date_steps": date_steps}, FactStatus.VERIFIED)
    table = Table(name, tuple(out_columns), comment=step.title)
    return table, out_facts


def _inherit(
    m: Model, kn: KnowledgeIndex, scope: Any, arg: exp.Column, out: str, step: str,
    passthrough: dict[tuple[tuple[int, str], str], str], add: Any, *, aggregate: bool,
) -> tuple[bool, str]:
    """Единица, вид меры и дата колонки-источника переходят к колонке шага. (выведено ли, тип)."""
    o = m.resolve(arg, scope)
    if o is None or o.table is None or o.column is None:
        return False, ""
    table, column = o.table, o.column
    ctype = kn.column_type(table, column)
    leaf = o.leaf
    pinned = m.pins(leaf.scope, leaf.alias)
    ok = True
    # единица
    for unit in kn.units(table, column):
        status = _trusted(unit.status)
        if unit.data.get("unit"):
            add(FactKind.UNIT, unit.text, {"column": out, "unit": unit.data["unit"]}, status)
        elif unit.data.get("unit_column"):
            ucol = str(unit.data["unit_column"]).lower()
            carried = passthrough.get((o.leaf_key, ucol))
            if carried is not None:
                add(FactKind.UNIT, M("stp_unit_col", col=carried), {"column": out, "unit_column": carried}, status)
            elif ucol in pinned:
                value = _pinned_value(m, leaf.scope, leaf.alias, ucol)
                if value is None:
                    ok = False
                else:
                    add(FactKind.UNIT, M("stp_unit_pinned", value=value), {"column": out, "unit": value}, status)
            else:
                ok = False  # связь с единицей потеряна ещё в этом шаге: его проверки уже сказали своё, дальше — «не проверено»
    # вид меры
    for measure in kn.measures(table, column):
        additive = str(measure.data.get("additive", "")).lower()
        status = _trusted(measure.status)
        if additive in _NOT_ADDITIVE:
            add(FactKind.MEASURE, measure.text, {"name": out, "sql": out, "table": step, "additive": "нет", "derived": "inherited"}, status)
        elif additive in _NOT_OVER_TIME:
            dcol = str(measure.data.get("date", "")).lower()
            if not dcol:
                dates = [d.column for d in kn.dates(table) if d.main]
                dcol = dates[0] if dates else ""
            carried = passthrough.get((o.leaf_key, dcol)) if dcol else None
            if carried is not None:
                add(FactKind.MEASURE, measure.text, {"name": out, "sql": out, "table": step, "date": carried,
                                                     "additive": "не по времени", "derived": "inherited"}, status)
            elif dcol and dcol in pinned:
                pass  # остаток на одну дату: складывать по складам, станкам и т. п. можно
            else:
                ok = False
        elif additive:
            add(FactKind.MEASURE, measure.text, {"name": out, "sql": out, "table": step, "additive": "да", "derived": "inherited"}, status)
    # дата (для колонки «как есть»)
    if not aggregate:
        for d in kn.dates(table):
            if d.column == column and d.role in ("main", "other"):
                add(FactKind.DATE, d.fact.text, {"column": out, "role": d.role}, _trusted(d.fact.status))
    return ok, ctype


def _pinned_value(m: Model, scope: Any, alias: str, column: str) -> str | None:
    for pred in m.preds(scope):
        if pred.op != "=" or len(pred.others) != 1:
            continue
        o = m.resolve(pred.col, scope)
        lit = pred.others[0]
        if o is not None and o.steps[0].alias == alias and o.column == column and isinstance(lit, exp.Literal) and lit.is_string:
            return lit.this
    return None
