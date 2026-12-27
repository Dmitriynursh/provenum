"""Ч-10 (среднее от средних, среднее от долей, сумма уникальных) и Ч-15 (ловушки времени) по тексту.

Только текст запроса и типы колонок из знаний. Предупреждения наугад не добавляются: то, чего текст не показывает
(не та причина в отборе, не та смена, события вместо численности), — граница проверок, см. README.
"""

from __future__ import annotations

from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.model import Model, conjuncts_nnf, unwrap_column, walk_level
from analyst.checks.clock_literals import offset_literal_issues
from analyst.checks.temporal import end_inclusive_of
from analyst.text import M
from analyst.checks.text_checks import (
    _agg_columns,
    _agg_label,
    _aggregates,
    _clean,
    _finding,
    _is_distinct,
)
from analyst.contracts import CheckRequest, CheckState, Finding

# --- Ч-10 -----------------------------------------------------------------------------


def _agg_nodes(expr: exp.Expression) -> list[exp.AggFunc]:
    return [n for n, _w in walk_level(expr) if isinstance(n, exp.AggFunc)]


def _ratio_of_aggregates(expr: exp.Expression) -> bool:
    for n, _w in walk_level(expr):
        if isinstance(n, exp.Div) and (_agg_nodes(n.left) or _agg_nodes(n.right)):
            return True
    return False


def _derived_kind(m: Model, scope: Scope, col: exp.Column, depth: int = 0) -> str | None:
    """Чем посчитана колонка подзапроса или CTE: 'avg', 'ratio', 'count_distinct' или None."""
    origin = m.resolve(col, scope)
    if origin is None or origin.table is not None or depth > 4:
        return None
    last = origin.leaf
    expr = m.projection_expr(last.scope, last.alias, last.column)
    if expr is None:
        return None
    if any(isinstance(n, exp.Avg) for n in _agg_nodes(expr)):
        return "avg"
    if _ratio_of_aggregates(expr):
        return "ratio"
    if any(isinstance(n, exp.Count) and _is_distinct(n) for n in _agg_nodes(expr)):
        return "count_distinct"
    # колонка внешнего подзапроса — просто имя колонки внутреннего: идём глубже
    _node, source = m.sources(last.scope)[last.alias]
    if isinstance(source, Scope) and isinstance(expr, exp.Column):
        return _derived_kind(m, source, expr, depth + 1)
    if isinstance(source, Scope):
        # доля как отношение колонок группового подзапроса: a / b, где a и b — агрегаты внутри
        if isinstance(expr, (exp.Div, exp.Mul, exp.Paren, exp.Cast)):
            div = expr.find(exp.Div)
            if div is not None:
                cols = [c for c in div.find_all(exp.Column) if not isinstance(c.this, exp.Star)]
                kinds = [_derived_kind_of_source(m, source, c) for c in cols]
                if kinds and all(k for k in kinds):
                    return "ratio"
    return None


def _derived_kind_of_source(m: Model, source: Scope, col: exp.Column) -> bool:
    o = m.resolve(col, source)
    if o is None or o.table is not None:
        return False
    last = o.leaf
    expr = m.projection_expr(last.scope, last.alias, last.column)
    return expr is not None and bool(_agg_nodes(expr))


def _row_ratio(m: Model, scope: Scope, agg: exp.Avg) -> bool:
    """Внутри AVG стоит отношение двух колонок, и это не названный в знании показатель «процент по строке»."""
    arg = agg.this
    while isinstance(arg, exp.Paren):
        arg = arg.this
    divs = [n for n in arg.find_all(exp.Div) if n.left.find(exp.Column) is not None and n.right.find(exp.Column) is not None]
    if not divs:
        return False
    text = _norm_sql(arg)
    for col in _agg_columns(agg):
        o = m.resolve(col, scope)
        if o is not None and o.table:
            for fact in m.kn.measures(o.table, o.column or ""):
                if _norm_sql_text(str(fact.data.get("sql", ""))) == text:
                    return False
    return True


def _norm_sql(node: exp.Expression) -> str:
    return "".join(node.sql(dialect="postgres").lower().split()).replace("(", "").replace(")", "")


def _norm_sql_text(text: str) -> str:
    try:
        import sqlglot

        return _norm_sql(sqlglot.parse_one(text, dialect="postgres"))
    except Exception:  # noqa: BLE001
        return "".join(text.lower().split()).replace("(", "").replace(")", "")


def _step_kind(m: Model, scope: Scope, col: exp.Column) -> str | None:
    """Колонка шага анализа, выведенная как среднее, отношение или число уникальных (факт `measure`, `derived`)."""
    origin = m.resolve(col, scope)
    if origin is None or origin.table is None or origin.column is None or not m.kn.is_step(origin.table):
        return None
    for fact in m.kn.measures(origin.table, origin.column):
        derived = str(fact.data.get("derived", ""))
        if derived in ("avg", "ratio", "count_distinct", "min", "max"):
            return derived
    return None


def check_avg_of_avg(m: Model, request: CheckRequest) -> Finding:
    problems: list[dict[str, Any]] = []
    for scope, agg, _win in _aggregates(m, (exp.Avg, exp.Sum)):
        if _is_distinct(agg):
            continue
        label = _agg_label(agg)
        if any(_agg_nodes(c) for c in [agg.this] if c is not None and not isinstance(c, exp.Column)):
            inner = [n for n in _agg_nodes(agg.this) if n is not agg]
            if isinstance(agg, exp.Avg) and inner:
                problems.append({"kind": "avg" if any(isinstance(n, exp.Avg) for n in inner) else "ratio", "agg": label})
            continue
        for col in _agg_columns(agg):
            kind = _derived_kind(m, scope, col) or _step_kind(m, scope, col)
            if kind is None:
                continue
            if isinstance(agg, exp.Avg) and kind in ("avg", "ratio"):
                problems.append({"kind": kind, "agg": label})
            elif isinstance(agg, exp.Sum) and kind == "count_distinct":
                problems.append({"kind": kind, "agg": label})
            elif isinstance(agg, exp.Sum) and kind in ("min", "max"):
                problems.append({"kind": "min_max", "agg": label})
        if isinstance(agg, exp.Avg) and not any(p["agg"] == label for p in problems) and _row_ratio(m, scope, agg):
            problems.append({"kind": "row_ratio", "agg": label})
    if not problems:
        return _clean("Ч-10")
    d = problems[0]
    keys = {
        "avg": "avg_avg",
        "ratio": "avg_ratio",
        "min_max": "avg_minmax",
        "row_ratio": "avg_row_ratio",
        "count_distinct": "avg_count_distinct",
    }
    key = keys[d["kind"]]
    msg, fix = M(key, agg=d["agg"]), M("fix_" + key)
    return _finding("Ч-10", CheckState.WARNING, msg, fix, found=problems[:5])


# --- Ч-15 -----------------------------------------------------------------------------

_DAY_FUNCS = (exp.TimestampTrunc, exp.DateTrunc, exp.Date, exp.TimeToStr, exp.Extract)


def _tz_aware(m: Model, col: exp.Column, scope: Scope) -> tuple[str, str] | None:
    origin = m.resolve(col, scope)
    if origin is None or origin.table is None or origin.column is None:
        return None
    ctype = m.kn.column_type(origin.table, origin.column).lower()
    if "timestamptz" in ctype or "with time zone" in ctype or m.kn.timezone_of(origin.table, origin.column) == "utc_stored":
        return origin.table, origin.column
    return None


def _day_operand(node: exp.Expression) -> exp.Column | None:
    """Колонка, к которой применено «обнуление до суток» или выбор части даты. Пояс не задан явно."""
    if isinstance(node, (exp.TimestampTrunc, exp.DateTrunc)):
        if node.args.get("zone") is not None:
            return None
        unit = str(node.args.get("unit") or "").lower()
        if unit and unit.strip("'\"") in ("hour", "minute", "second", "millisecond"):
            return None
        target = node.this
    elif isinstance(node, exp.Cast):
        if node.args["to"].sql(dialect="postgres").lower() != "date":
            return None
        target = node.this
    elif isinstance(node, (exp.Date, exp.TimeToStr)):
        target = node.this
    elif isinstance(node, exp.Extract):
        target = node.expression
    else:
        return None
    while isinstance(target, exp.Paren):
        target = target.this
    return target if isinstance(target, exp.Column) and not isinstance(target.this, exp.Star) else None


def _hour_expr(node: exp.Expression) -> str | None:
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Extract) and str(node.this).strip().upper().strip("'\"") == "HOUR":
        return node.expression.sql(dialect="postgres")
    if isinstance(node, exp.Hour):
        return node.this.sql(dialect="postgres")
    if isinstance(node, exp.Cast) and node.args["to"].sql(dialect="postgres").lower().startswith("time"):
        return node.this.sql(dialect="postgres")
    return None


def _num(node: exp.Expression) -> Any:
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Literal):
        if node.is_string:
            return node.this if ":" in node.this else None
        try:
            return float(node.this)
        except ValueError:
            return None
    return None


def check_time_traps(m: Model, request: CheckRequest) -> Finding:
    problems: list[str] = []
    for scope in m.select_scopes:
        sel = scope.expression
        # сутки по колонке с часовым поясом без явного пояса
        for node, _w in walk_level(sel):
            col = _day_operand(node)
            if col is None:
                continue
            parent = col.parent
            protected = False
            while parent is not None and parent is not node:
                if isinstance(parent, exp.AtTimeZone):
                    protected = True
                parent = parent.parent
            if protected:
                continue
            info = _tz_aware(m, col, scope)
            if info is None:
                continue
            table, column = info
            problems.append(M("tz_bare", table=table, column=column, expr=node.sql(dialect="postgres")[:60]))
        # интервал часов через полночь, записанный одним диапазоном
        where = sel.args.get("where") if isinstance(sel, exp.Select) else None
        lowers: dict[str, list[tuple[Any, bool]]] = {}
        uppers: dict[str, list[tuple[Any, bool]]] = {}
        for node, neg in conjuncts_nnf(where.this if where else None):
            if neg:
                continue
            if isinstance(node, exp.Between):
                key = _hour_expr(node.this)
                lo, hi = _num(node.args["low"]), _num(node.args["high"])
                if key and lo is not None and hi is not None and type(lo) is type(hi) and lo > hi:
                    problems.append(_midnight(lo, hi))
                continue
            ops = {exp.GT: (">", True), exp.GTE: (">=", True), exp.LT: ("<", False), exp.LTE: ("<=", False)}
            for cls, (sign, is_lower) in ops.items():
                if isinstance(node, cls):
                    left, right = node.left, node.right
                    key, value = _hour_expr(left), _num(right)
                    low_side = is_lower
                    if key is None:
                        key, value, low_side = _hour_expr(right), _num(left), not is_lower
                    if key is None or value is None:
                        continue
                    (lowers if low_side else uppers).setdefault(key, []).append((value, sign in (">", "<")))
        for key, lows in lowers.items():
            for ups in [uppers.get(key, [])]:
                for lo, lo_strict in lows:
                    for hi, hi_strict in ups:
                        if type(lo) is type(hi) and (lo > hi or (lo == hi and (lo_strict or hi_strict))):
                            problems.append(_midnight(lo, hi))
    problems += _timestamp_against_date_end(m)
    offsets, offsets_unknown = offset_literal_issues(m, _tz_aware)
    if offsets and not problems:
        return _finding("Ч-15", CheckState.WARNING, offsets[0]["message"], offsets[0]["fix"], problems=[o["message"] for o in offsets[:5]])
    problems += [o["message"] for o in offsets]
    if not problems and offsets_unknown:
        u = offsets_unknown[0]
        return _finding("Ч-15", CheckState.NOT_CHECKED, u["message"], u["fix"])
    if not problems:
        return _clean("Ч-15")
    unique = list(dict.fromkeys(problems))
    return _finding(
        "Ч-15",
        CheckState.WARNING,
        unique[0],
        M("fix_midnight"),
        problems=unique[:5],
    )


def _midnight(lo: Any, hi: Any) -> Any:
    if isinstance(lo, float):
        return M("midnight_hours", lo=f"{lo:g}", hi=f"{hi:g}")
    return M("midnight_time", lo=lo, hi=hi)


def _is_date_cast(node: exp.Expression) -> bool:
    while isinstance(node, exp.Paren):
        node = node.this
    return isinstance(node, (exp.Cast, exp.TryCast)) and node.args["to"].sql(dialect="postgres").lower() == "date"


def _timestamp_column(m: Model, node: exp.Expression, scope: Scope) -> bool:
    while isinstance(node, exp.Paren):
        node = node.this
    if not isinstance(node, exp.Column) or isinstance(node.this, exp.Star):
        return False
    o = m.resolve(node, scope)
    return bool(o and o.table and o.column and "timestamp" in m.kn.column_type(o.table, o.column).lower())


def _valid_end(m: Model, node: exp.Expression, scope: Scope) -> str | None:
    """Таблица, если это конец периода (дата, `end_inclusive: true`); иначе None."""
    col, _w = unwrap_column(node)
    if col is None or _is_date_cast(node):
        return None
    o = m.resolve(col, scope)
    if o is None or not o.table or not o.column:
        return None
    ends = {d.column for d in m.kn.dates(o.table) if d.role == "valid_to"}
    if o.column not in ends or end_inclusive_of(m, o.table) is not True:
        return None
    ctype = m.kn.column_type(o.table, o.column).lower()
    return o.table if "date" in ctype and "time" not in ctype else None


def _timestamp_against_date_end(m: Model) -> list[str]:
    """Конец периода — дата и он включительный, а с ним сравнивают время: всё, что позже полуночи последнего дня,
    отбрасывается (`<=` и `BETWEEN`) или день теряется целиком (`<`)."""
    out: list[str] = []
    for scope in m.select_scopes:
        for node, _w in walk_level(scope.expression):
            pairs: list[tuple[exp.Expression, exp.Expression]] = []
            if isinstance(node, exp.Between):
                pairs.append((node.this, node.args["high"]))
            elif isinstance(node, (exp.LT, exp.LTE)):
                pairs.append((node.left, node.right))
            elif isinstance(node, (exp.GT, exp.GTE)):
                pairs.append((node.right, node.left))
            for value, end in pairs:
                table = _valid_end(m, end, scope)
                if table and not _is_date_cast(value) and _timestamp_column(m, value, scope):
                    out.append(M("ts_vs_date_end", table=table))
    return list(dict.fromkeys(out))
