"""Период колонки результата: утверждение паспорта «число посчитано за период P по колонке даты D» верно, только если обе границы стоят
прямо на одной колонке даты и действуют на все строки, из которых посчитана ЭТА колонка.

Границы действуют на колонку, если они стоят:
- в WHERE запроса и в ON внутренних соединений (на все строки запроса);
- в `CASE` или `FILTER` внутри выражения самой колонки;
- в ON внешнего соединения, если колонка берётся целиком из присоединённой таблицы;
- в WHERE подзапроса или CTE, из которого колонка берётся (и ниже по цепочке).
Границы в `CASE` или `FILTER` другой колонки на эту не действуют. Границы над подзапросом с оконной функцией (`lag`) к колонке из окна не
относятся: окно прочитало строки вне периода.

Не доказано (одна граница, OR, NOT, разные колонки даты, две разные пары параметров, сдвиг не константой): периода нет, условие остаётся
отбором текстом. Постоянный сдвиг (`{{period.start}} - interval '1 year'`) считается точно: период показывается сдвинутый, допущение словами.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.model import Model, conjuncts, param_name, restore_params, walk_level
from analyst.contracts import DateRange


def _side(name: str) -> tuple[str, str] | None:
    base, _, side = name.rpartition(".")
    return (base, side) if base and side in ("start", "end") else None


@dataclass
class Bound:
    base: str
    side: str  # start | end
    key: tuple[Any, ...]
    column: str
    shift: tuple[int, int]  # (месяцы, дни)


@dataclass
class ColumnPeriod:
    status: str  # ok | none | unproven
    period: DateRange | None = None
    column: str | None = None
    shift: tuple[int, int] = (0, 0)
    texts: list[str] = field(default_factory=list)  # условия на период, которые остаются отбором текстом


def _shift_of(node: exp.Expression) -> tuple[exp.Expression, tuple[int, int]] | None:
    """(выражение без сдвига, (месяцы, дни)) для `параметр ± interval` или `параметр ± число дней`; None — сдвиг не постоянный."""
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, (exp.Sub, exp.Add)):
        sign = -1 if isinstance(node, exp.Sub) else 1
        inner, delta = node.this, node.expression
        months = days = 0
        if isinstance(delta, exp.Interval):
            amount, unit = delta.this, str(delta.args.get("unit").name if delta.args.get("unit") is not None else "").lower()
            text = str(amount.this) if isinstance(amount, exp.Literal) else ""
            if not unit and " " in text:
                text, unit = text.split(None, 1)
            try:
                n = int(text)
            except ValueError:
                return None
            unit = unit.lower().rstrip("s")
            if unit == "year":
                months = 12 * n
            elif unit == "month":
                months = n
            elif unit == "week":
                days = 7 * n
            elif unit == "day":
                days = n
            else:
                return None
        elif isinstance(delta, exp.Literal) and not delta.is_string:
            days = int(delta.this)
        else:
            return None
        rest = _shift_of(inner)
        base, (m0, d0) = rest if rest is not None else (inner, (0, 0))
        return base, (m0 + sign * months, d0 + sign * days)
    return node, (0, 0)


def _add_months(d: date, months: int) -> date:
    index = d.year * 12 + (d.month - 1) + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(d.day, calendar.monthrange(year, month + 1)[1]))


def shifted(rng: DateRange, shift: tuple[int, int]) -> DateRange:
    months, days = shift
    return DateRange(_add_months(rng.start, months) + timedelta(days=days), _add_months(rng.end, months) + timedelta(days=days))


def _parse(m: Model, scope: Scope, node: exp.Expression) -> list[Bound] | str | None:
    """Границы периода в условии: список Bound; "bad" — условие про период, но не разобрано; None — про период не говорит."""
    names = [p for p in _params_in(node) if _side(p)]
    if not names:
        return None
    pred = m.pred_of(scope, node)
    if pred is None or pred.op not in (">=", ">", "<", "<=", "between"):
        return "bad"
    origin = m.resolve(pred.col, scope)
    if origin is None or origin.column is None:
        return "bad"
    key = (origin.leaf_key, origin.column)
    out: list[Bound] = []
    if pred.op == "between":
        for expr, side in ((pred.others[0], "start"), (pred.others[1], "end")):
            got = _bound(expr, side, key, origin.column)
            if got is None:
                return "bad"
            out.append(got)
        return out
    other = pred.others[0]
    pn = _param_of(other)
    side = _side(pn) if pn else None
    if side is None:
        return "bad"
    wanted = "start" if pred.op in (">=", ">") else "end"
    if side[1] != wanted:
        return "bad"
    got = _bound(other, wanted, key, origin.column)
    return [got] if got is not None else "bad"


def _bound(expr: exp.Expression, side: str, key: tuple[Any, ...], column: str) -> Bound | None:
    shifted_expr = _shift_of(expr)
    if shifted_expr is None:
        return None
    base_expr, shift = shifted_expr
    name = param_name(base_expr)
    parts = _side(name) if name else None
    if parts is None or parts[1] != side:
        return None
    return Bound(parts[0], side, key, column, shift)


def _param_of(expr: exp.Expression) -> str | None:
    shifted_expr = _shift_of(expr)
    return param_name(shifted_expr[0]) if shifted_expr is not None else None


def _params_in(node: exp.Expression) -> list[str]:
    from analyst.checks.model import params_in

    return params_in(node)


def _own_conditions(expr: exp.Expression) -> list[exp.Expression]:
    out: list[exp.Expression] = []
    for node, _w in walk_level(expr):
        if isinstance(node, exp.Filter) and node.args.get("expression") is not None:
            out += conjuncts(node.args["expression"].this)
        elif isinstance(node, exp.Case):
            for branch in node.args.get("ifs") or []:
                out += conjuncts(branch.this)
    return out


def _scope_nodes(scope: Scope, only_inner: bool = True) -> list[tuple[exp.Expression, str | None]]:
    """Условия WHERE и ON запроса: (узел, псевдоним присоединяемой таблицы для ON внешнего соединения, иначе None)."""
    sel = scope.expression
    out: list[tuple[exp.Expression, str | None]] = []
    if not isinstance(sel, exp.Select):
        return out
    where = sel.args.get("where")
    if where is not None:
        out += [(n, None) for n in conjuncts(where.this)]
    for join in sel.args.get("joins") or []:
        outer = str(join.args.get("side") or "").upper() in ("LEFT", "RIGHT", "FULL")
        right = join.this.alias_or_name.lower() if outer else None
        out += [(n, right) for n in conjuncts(join.args.get("on"))]
    return out


def _applicable(m: Model, scope: Scope, expr: exp.Expression, depth: int = 0) -> tuple[list[tuple[Scope, exp.Expression]], set[int]]:
    """Условия, которые действуют на строки колонки `expr` этого запроса. Второе — условия, стоящие над подзапросом с окном, из которого
    колонка берётся: окно прочитало строки до отбора, период к значению не относится."""
    nodes: list[tuple[Scope, exp.Expression]] = []
    after_window: set[int] = set()
    cols = [c for c in expr.find_all(exp.Column) if not isinstance(c.this, exp.Star)]
    aliases = set()
    for c in cols:
        o = m.resolve(c, scope)
        if o is not None and o.steps:
            aliases.add(o.steps[0].alias)
    for node, right in _scope_nodes(scope):
        if right is None:
            nodes.append((scope, node))
        elif aliases == {right}:
            nodes.append((scope, node))  # колонка целиком из присоединённой таблицы: условие в ON ограничивает и её значения
    # источники-подзапросы внутренних соединений отбирают строки всего запроса (соединение с отобранным по периоду набором)
    sel = scope.expression
    if isinstance(sel, exp.Select) and depth < 3:
        outer_aliases = {j.this.alias_or_name.lower() for j in sel.args.get("joins") or [] if str(j.args.get("side") or "").upper() in ("LEFT", "RIGHT", "FULL")}
        for alias, (_node, source) in m.sources(scope).items():
            if alias in aliases or alias in outer_aliases or not isinstance(source, Scope) or not isinstance(source.expression, exp.Select):
                continue
            if source.expression.args.get("from_") is None and source.expression.args.get("from") is None:
                continue
            nodes += [(source, n) for n, outer in _scope_nodes(source) if outer is None]
    nodes += [(scope, n) for n in _own_conditions(expr)]
    if depth < 3:
        for alias in aliases:
            source = m.sources(scope).get(alias)
            if source is None or not isinstance(source[1], Scope) or not isinstance(source[1].expression, exp.Select):
                continue
            inner = source[1]
            sel = inner.expression
            has_window = any(isinstance(n, exp.Window) for p in sel.expressions for n, _w in walk_level(p))
            for c in cols:
                o = m.resolve(c, scope)
                if o is None or not o.steps or o.steps[0].alias != alias:
                    continue
                proj = m.projection_expr(scope, alias, c.name.lower())
                if proj is None:
                    proj = exp.column(c.name)  # звёздочка: колонка идёт как есть из источника подзапроса
                sub_nodes, sub_after = _applicable(m, inner, proj, depth + 1)
                if has_window:
                    after_window |= {id(n) for sc, n in nodes if sc is scope}
                nodes += sub_nodes
                after_window |= sub_after
                break
    return nodes, after_window


def column_period(m: Model, column: str, params: dict[str, Any]) -> ColumnPeriod:
    """Период колонки результата `column` верхнего запроса."""
    tree = m.tree
    if not isinstance(tree, exp.Select):
        return ColumnPeriod("unproven")
    proj = next((p for p in tree.expressions if p.alias_or_name.lower() == column.lower()), None)
    if proj is None or isinstance(proj, exp.Star):
        return ColumnPeriod("unproven")
    expr = proj.this if isinstance(proj, exp.Alias) else proj
    root = next((s for s in m.select_scopes if s.expression is tree), None)
    if root is None:
        return ColumnPeriod("unproven")
    nodes, after_window = _applicable(m, root, expr)
    bounds: list[Bound] = []
    texts: list[str] = []
    bad = False
    for scope, node in nodes:
        got = _parse(m, scope, node)
        if got is None:
            continue
        texts.append(restore_params(node.sql(dialect="postgres")))
        if got == "bad" or id(node) in after_window:
            bad = True
        else:
            bounds += got  # type: ignore[arg-type]
    if not texts:
        return ColumnPeriod("none")
    if bad or not bounds:
        return ColumnPeriod("unproven", texts=texts)
    groups: dict[tuple[Any, ...], list[Bound]] = {}
    for b in bounds:
        groups.setdefault((b.base, b.key, b.shift), []).append(b)
    valid = [(k, g) for k, g in groups.items() if {x.side for x in g} == {"start", "end"}]
    keys_by_base: dict[str, set[Any]] = {}
    for b in bounds:
        keys_by_base.setdefault(b.base, set()).add(b.key)
    if len(valid) != 1 or len(groups) != 1 or any(len(v) > 1 for v in keys_by_base.values()):
        return ColumnPeriod("unproven", texts=texts)
    (base, _key, shift), group = valid[0]
    rng = params.get(base)
    if not isinstance(rng, DateRange):
        return ColumnPeriod("unproven", texts=texts)
    return ColumnPeriod("ok", shifted(rng, shift), group[0].column, shift, texts)
