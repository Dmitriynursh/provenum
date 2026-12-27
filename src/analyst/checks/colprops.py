"""Свойства колонок результата, выведенные из SQL и знаний (с шагами): шаг даты и колонка единицы.

`result_column_properties(sql, knowledge)` — одна функция для службы: имя колонки результата -> `ColumnProps`.
- `date_step` — `year`, `quarter`, `month` или `week`, только если это доказано текстом запроса: `date_trunc` с литералом,
  приведение типа от него, `make_date` от частей той же даты, та же колонка из предыдущего шага (`with_steps`), `min` и
  `max` от такой колонки. Иначе None: по значениям не угадывается.
- `unit_key` — колонка валюты или единицы по знаниям (в том числе под псевдонимом и через шаг): на неё ссылается
  `unit_column` знания `unit` у какой-то меры.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlglot import exp

from analyst.checks.know import KnowledgeIndex
from analyst.checks.model import Model, parse_sql
from analyst.contracts import FactKind, Knowledge

_STEPS = {"year", "quarter", "month", "week", "day"}


@dataclass(frozen=True, slots=True)
class ColumnProps:
    date_step: str | None = None
    unit_key: bool = False
    additive: bool = False  # сумма или число строк: такие величины складываются

    def as_json(self) -> dict[str, Any]:
        """Поля `ResultColumn` окна: `dateStep` и `unitKey` — только когда они доказаны."""
        out: dict[str, Any] = {}
        if self.date_step:
            out["dateStep"] = self.date_step
        if self.unit_key:
            out["unitKey"] = True
        if self.additive:
            out["additive"] = True
        return out


def _unparen(node: exp.Expression) -> exp.Expression:
    while isinstance(node, (exp.Paren, exp.Cast, exp.TryCast)):
        node = node.this
    return node


def _norm(node: exp.Expression) -> str:
    """Текст выражения без приведений типов, скобок и пробелов: для сравнения «то же выражение»."""
    wrapper = exp.Paren(this=node.copy())
    while True:
        found = next((n for n in wrapper.find_all(exp.Cast, exp.TryCast, exp.Paren) if n is not wrapper), None)
        if found is None:
            break
        found.replace(found.this)
    return "".join(wrapper.this.sql(dialect="postgres").lower().split())


def projections(m: Model, kn: KnowledgeIndex, scope: Any, tree: exp.Select) -> list[tuple[str, exp.Expression]] | None:
    """Выходные колонки запроса: (имя, выражение). Звёздочки раскрываются, если колонки источника известны; иначе None."""
    sources = m.sources(scope)
    out: list[tuple[str, exp.Expression]] = []
    for proj in tree.expressions:
        if isinstance(proj, exp.Star) or (isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star)):
            qualifier = proj.table.lower() if isinstance(proj, exp.Column) else ""
            for alias in sources:
                if qualifier and alias != qualifier:
                    continue
                cols = m.source_columns(scope, alias)
                if cols is None:
                    return None
                phys = m.physical_name(sources[alias][0]) or ""
                known_order = [c for c in kn.columns.get(phys, {}) if c in cols]
                for col in known_order or sorted(cols):
                    out.append((col, exp.column(col, table=alias)))
            continue
        out.append((proj.alias_or_name, proj.this if isinstance(proj, exp.Alias) else proj))
    return out or None


def _unit_literal(node: exp.Expression | None) -> str | None:
    text = str(node.this if isinstance(node, (exp.Var, exp.Literal)) else node).strip("'\" ").lower()
    return text if text in _STEPS else None


def _extract(node: exp.Expression) -> tuple[str, str] | None:
    """(часть даты, колонка) для `extract(part from col)` и `date_part('part', col)`, возможно под приведением."""
    node = _unparen(node)
    if isinstance(node, exp.Extract):
        target = _unparen(node.expression)
        if isinstance(target, exp.Column):
            return str(node.this).strip("'\" ").lower(), _norm(target)
    return None


def date_step_of(m: Model, kn: KnowledgeIndex, scope: Any, expr: exp.Expression) -> str | None:
    """Шаг даты, доказанный выражением (см. модуль). None — не доказан."""
    node = expr
    while isinstance(node, (exp.Paren, exp.Cast, exp.TryCast)):
        node = node.this
    if isinstance(node, (exp.TimestampTrunc, exp.DateTrunc)):
        return _unit_literal(node.args.get("unit"))
    if isinstance(node, (exp.Min, exp.Max)):
        return date_step_of(m, kn, scope, node.this)
    if isinstance(node, exp.DateFromParts):
        return _make_date_step(node)
    if isinstance(node, exp.Column) and not isinstance(node.this, exp.Star):
        origin = m.resolve(node, scope)
        if origin is not None and origin.table is not None and origin.column is not None:
            for fact in kn.facts(origin.table, FactKind.TABLE):
                steps = fact.data.get("date_steps")
                if str(fact.data.get("role", "")).lower() == "шаг" and isinstance(steps, dict):
                    value = steps.get(origin.column)
                    return value if value in _STEPS else None
    return None


def _make_date_step(node: exp.DateFromParts) -> str | None:
    day, month, year = node.args.get("day"), node.args.get("month"), node.args.get("year")
    if day is None or month is None or year is None:
        return None
    d = _unparen(day)
    if not (isinstance(d, exp.Literal) and not d.is_string and d.this == "1"):
        return None
    y = _extract(year)
    if y is None or y[0] != "year":
        return None
    col = y[1]
    mo = _unparen(month)
    if isinstance(mo, exp.Literal) and not mo.is_string and mo.this == "1":
        return "year"
    me = _extract(month)
    if me is not None and me == ("month", col):
        return "month"
    quarter = _norm(exp.maybe_parse(f"(extract(quarter from {col}) - 1) * 3 + 1", dialect="postgres"))
    if _norm(month) == quarter:
        return "quarter"
    return None


def _additive(m: Model, kn: KnowledgeIndex, scope: Any, node: exp.Expression) -> bool:
    """Сумма или число строк, не отличное: складывается. `sum` по мере с пометкой «не складывается» (доля, цена за единицу) — нет."""
    if isinstance(node, exp.Count):
        return not isinstance(node.this, exp.Distinct)
    if isinstance(node, exp.Sum):
        arg = _unparen(node.this)
        if isinstance(arg, exp.Distinct):
            return False
        cols = list(arg.find_all(exp.Column)) if not isinstance(arg, exp.Column) else [arg]
        if not cols:
            return False
        for c in cols:
            origin = m.resolve(c, scope) if not isinstance(c.this, exp.Star) else None
            if origin is None or origin.table is None or origin.column is None:
                return False
            if kn.non_additive(origin.table, origin.column):
                return False
        return True
    return False


def result_column_properties(sql: str, knowledge: Knowledge) -> dict[str, ColumnProps]:
    """Свойства каждой колонки результата по SQL и знаниям. Не разобралось — пустой словарь, догадок нет."""
    try:
        parsed = parse_sql(sql)
        kn = KnowledgeIndex(knowledge)
        m = Model(parsed, kn)
    except Exception:  # noqa: BLE001
        return {}
    tree = parsed.tree
    if not isinstance(tree, exp.Select):
        return {}
    roots = [s for s in m.scopes if s.expression is tree]
    cols = projections(m, kn, roots[0], tree) if roots else None
    if not cols:
        return {}
    scope = roots[0]
    unit_columns: set[tuple[str, str]] = set()
    for table in kn.tables:
        for fact in kn.facts(table, FactKind.UNIT):
            ucol = str(fact.data.get("unit_column", "")).lower()
            if ucol:
                unit_columns.add((table, ucol))
    result: dict[str, ColumnProps] = {}
    for out, expr in cols:
        step = date_step_of(m, kn, scope, expr)
        unit_key = False
        plain = _unparen(expr)
        if isinstance(plain, exp.Column) and not isinstance(plain.this, exp.Star):
            origin = m.resolve(plain, scope)
            unit_key = bool(origin and origin.table and origin.column and (origin.table, origin.column) in unit_columns)
        result[out] = ColumnProps(step, unit_key, _additive(m, kn, scope, plain))
    return result
