"""Паспорт: одна фраза без модели о том, что посчитано в колонке, — выведена из SQL и знаний, без догадок.

`column_reading(sql, column, knowledge)` возвращает фразу или None (не выводится однозначно). Отборы в фразу не входят: они
в `filters` паспорта. Все тексты — в каталоге `analyst.text` (ключи `rd_*`); фраза хранит ключ и параметры, слова подставляются при показе.
"""

from __future__ import annotations

from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.know import KnowledgeIndex
from analyst.checks.model import Model, parse_sql, restore_params, walk_level
from analyst.contracts import Knowledge
from analyst.text import M

_QUOTED = ("column", "unit_column", "num", "den", "date")


def _q(name: Any) -> Any:
    return name if isinstance(name, M) or not name else M("rd_q", name=name)


def say(key: str, **params: Any) -> M:
    """Фраза каталога текстов (ключи `rd_*`); вложенная фраза передаётся параметром `inner`. Имена колонок берутся в кавычки языка."""
    for k in _QUOTED:
        if k in params:
            params[k] = _q(params[k])
    if isinstance(params.get("groups"), str):
        params["groups"] = [_q(g) for g in params["groups"].split(", ")]
    return M("rd_" + key, **params)


def _per_unit_column(phrase: Any) -> str | None:
    """Колонка единицы, если фраза (или вложенная в неё) уже говорит «отдельно по каждому значению»."""
    while isinstance(phrase, M):
        if phrase.key == "rd_sum_per_unit":
            name = phrase.params["unit_column"]
            return str(name.params["name"] if isinstance(name, M) and "name" in name.params else name)
        phrase = phrase.params.get("inner")
    return None


def _unparen(node: exp.Expression) -> exp.Expression:
    while isinstance(node, exp.Paren):
        node = node.this
    return node


def _col(node: exp.Expression) -> str:
    return node.name if isinstance(node, exp.Column) else node.sql(dialect="postgres")


def column_reading(sql: str, column: str, knowledge: Knowledge) -> M | None:
    """Что посчитано в колонке `column` результата запроса `sql`; None — не выводится однозначно."""
    try:
        parsed = parse_sql(sql)
        kn = KnowledgeIndex(knowledge)
        m = Model(parsed, kn)
    except Exception:  # noqa: BLE001 - не разобралось: догадок нет
        return None
    tree = parsed.tree
    if not isinstance(tree, exp.Select) or m.unparsed or tree.find(exp.Window) or tree.find(exp.TableSample):
        return None
    if _cuts_rows(m, tree):
        return None
    roots = [s for s in m.scopes if s.expression is tree]
    if not roots:
        return None
    scope = roots[0]
    proj = next((p for p in tree.expressions if p.alias_or_name.lower() == column.lower()), None)
    if proj is None or isinstance(proj, exp.Star):
        return None
    expr = _unparen(proj.this if isinstance(proj, exp.Alias) else proj)
    base = _phrase(m, kn, scope, expr)
    if base is None:
        return None
    groups = _group_names(tree)
    unit = _per_unit_column(base)
    if unit is not None:  # единица уже названа в фразе: второй раз её в группах не повторяем
        groups = [g for g in groups if g.lower() != unit]
    if groups and not isinstance(expr, exp.Column):
        return say("per_group", inner=base, groups=", ".join(groups))
    return base


def _cuts_rows(m: Model, tree: exp.Select) -> bool:
    """Во вложенном запросе (CTE, подзапрос) строки обрезаны, выбраны по одной на ключ или взята выборка: фраза о таблице
    была бы неправдой. Верхний запрос: LIMIT и подобное при группировке обрезают список групп."""
    for scope in m.scopes:
        sel = scope.expression
        if not isinstance(sel, exp.Select):
            continue
        cut = any(sel.args.get(k) is not None for k in ("limit", "offset", "distinct", "sample"))
        if sel is tree:
            if (sel.args.get("limit") is not None or sel.args.get("offset") is not None) and sel.args.get("group"):
                return True
        elif cut:
            return True
    return False


def _group_names(tree: exp.Select) -> list[str]:
    group = tree.args.get("group")
    if not group:
        return []
    projections = list(tree.expressions)
    out = []
    for g in group.expressions:
        if isinstance(g, exp.Literal) and not g.is_string:
            idx = int(g.this) - 1
            if 0 <= idx < len(projections):
                out.append(projections[idx].alias_or_name)
            continue
        out.append(_col(g))
    return out


def _source_phrase(m: Model, kn: KnowledgeIndex, scope: Scope) -> str | None:
    names: list[str] = []
    for _alias, (node, source) in m.sources(scope).items():
        if isinstance(source, Scope):
            names.append("")
            continue
        table = m.physical_name(node) if isinstance(node, exp.Table) else None
        if table is None:
            return None
        names.append(table)
    if not names:
        return None
    if len(names) == 1:
        if not names[0]:
            return say("rows_of_subquery")
        if kn.is_step(names[0]):
            return say("rows_of_step", step=kn.label(names[0]))
        return say("rows_of_table", table=names[0])
    return say("rows_of_tables", tables=", ".join(kn.label(n) if n else M("rd_subquery") for n in names))


def _literal(node: exp.Expression) -> str | None:
    node = _unparen(node)
    return node.this if isinstance(node, exp.Literal) and not node.is_string else None


def _cond_text(cond: exp.Expression) -> str:
    return restore_params(cond.sql(dialect="postgres"))


def _phrase(m: Model, kn: KnowledgeIndex, scope: Scope, expr: exp.Expression) -> str | None:
    expr = _unparen(expr)
    # обёртки, которые смысл не меняют
    if isinstance(expr, exp.Coalesce) and len(expr.expressions) == 1 and _literal(expr.expressions[0]) is not None:
        inner = _phrase(m, kn, scope, expr.this)
        return say("or_zero", inner=inner) if inner else None
    if isinstance(expr, exp.Round):
        inner = _phrase(m, kn, scope, expr.this)
        digits = _literal(expr.args["decimals"]) if expr.args.get("decimals") is not None else "0"
        return say("rounded", inner=inner, digits=digits) if inner and digits is not None else None
    if isinstance(expr, (exp.Div, exp.Mul)) and _literal(expr.right) is not None and not _has_agg_free(expr.left):
        inner = _phrase(m, kn, scope, expr.left)
        key = "divided" if isinstance(expr, exp.Div) else "multiplied"
        return say(key, inner=inner, number=_literal(expr.right)) if inner else None
    if isinstance(expr, exp.Filter):
        agg = _unparen(expr.this)
        cond = expr.args["expression"].this
        inner = _phrase(m, kn, scope, agg)
        return say("only_where", inner=inner, cond=_cond_text(cond)) if inner else None
    # сумма с условием внутри: SUM(CASE WHEN c THEN x END) — только строки, где c
    if isinstance(expr, exp.Sum) and isinstance(_unparen(expr.this), exp.Case):
        case = _unparen(expr.this)
        ifs = case.args.get("ifs") or []
        default = case.args.get("default")
        zero_else = default is None or isinstance(default, exp.Null) or _literal(default) == "0"
        then = ifs[0].args.get("true") if len(ifs) == 1 else None
        if then is not None and zero_else and isinstance(_unparen(then), exp.Column):
            inner = _sum_phrase(m, kn, scope, _unparen(then))
            return say("only_where", inner=inner, cond=_cond_text(ifs[0].this)) if inner else None
        return None
    if isinstance(expr, exp.Count):
        arg = expr.this
        if isinstance(arg, exp.Star):
            return _source_phrase(m, kn, scope)
        if isinstance(arg, exp.Distinct) and len(arg.expressions) == 1 and isinstance(arg.expressions[0], exp.Column):
            return _noted(m, scope, say("count_distinct", column=_col(arg.expressions[0])), arg.expressions[0])
        if isinstance(arg, exp.Column):
            return _noted(m, scope, say("count_values", column=_col(arg)), arg)
        return None
    if isinstance(expr, exp.Sum) and isinstance(_unparen(expr.this), exp.Column):
        return _sum_phrase(m, kn, scope, _unparen(expr.this))
    if isinstance(expr, exp.Avg):
        arg = _unparen(expr.this)
        if isinstance(arg, exp.Column):
            if _derived(m, scope, arg):
                return None
            return _noted(m, scope, say("avg", column=_col(arg)), arg)
        if isinstance(arg, exp.Div) and isinstance(_unparen(arg.left), exp.Column) and isinstance(_unparen(arg.right), exp.Column):
            return _noted(m, scope, say("avg_ratio", num=_col(_unparen(arg.left)), den=_col(_unparen(arg.right))), _unparen(arg.left))
        return None
    if isinstance(expr, exp.Div):
        a, b = _unparen(expr.left), _unparen(expr.right)
        if isinstance(a, exp.Sum) and isinstance(b, exp.Sum):
            ca, cb = _unparen(a.this), _unparen(b.this)
            if isinstance(ca, exp.Column) and isinstance(cb, exp.Column) and not _derived(m, scope, ca) and not _derived(m, scope, cb):
                return _noted(m, scope, say("ratio_of_sums", num=_col(ca), den=_col(cb)), ca)
        return None
    if isinstance(expr, (exp.Min, exp.Max)) and isinstance(_unparen(expr.this), exp.Column):
        col = _unparen(expr.this)
        if _derived(m, scope, col):
            return None
        return say("min" if isinstance(expr, exp.Min) else "max", column=_col(col))
    if isinstance(expr, exp.Column) and not isinstance(expr.this, exp.Star):
        return say("plain", column=_col(expr))
    return None


def _has_agg_free(node: exp.Expression) -> bool:
    return not any(isinstance(n, exp.AggFunc) for n, _w in walk_level(node))


def _derived(m: Model, scope: Scope, col: exp.Column) -> bool:
    """Колонка вложенного запроса, не дошедшая до таблицы (вычислена или свёрнута): человеку она ничего не говорит."""
    origin = m.resolve(col, scope)
    return origin is None or origin.table is None or origin.column is None


def _noted(m: Model, scope: Scope, phrase: M, col: exp.Column) -> M:
    """Фраза с пометкой «по строкам соединения», если строки могли размножиться."""
    tables = _join_note(m, scope, col)
    return say("over_join", inner=phrase, tables=tables) if tables else phrase


def _join_note(m: Model, scope: Scope, col: exp.Column) -> str:
    """Таблицы соединения, если при нём строки таблицы могут размножиться и по ключам не доказано обратное; иначе пусто."""
    if len(m.sources(scope)) < 2:
        return ""
    origin = m.resolve(col, scope)
    if origin is None:
        return ""
    from analyst.checks.text_checks import _fan_from

    for step in origin.steps:
        mult, unknown = _fan_from(m, step.scope, step.alias)
        if mult or unknown:
            tables = ", ".join(m.kn.label(m.physical_name(n) or a) for a, (n, _src) in m.sources(scope).items() if isinstance(n, exp.Table))
            return tables
    return ""


def _restricted(m: Model, leaf_key: tuple[int, str], column: str) -> bool:
    """Запрос ограничил эту колонку отбором (любым условием), а не только оставил все значения."""
    for sc in m.select_scopes:
        for pred in m.preds(sc):
            o = m.resolve(pred.col, sc)
            if o is not None and o.leaf_key == leaf_key and o.column == column:
                return True
        for node, _outer in m.unrecognized(sc):
            for c in node.find_all(exp.Column):
                o = m.resolve(c, sc)
                if o is not None and o.leaf_key == leaf_key and o.column == column:
                    return True
    return False


def _sum_phrase(m: Model, kn: KnowledgeIndex, scope: Scope, col: exp.Column) -> M | None:
    phrase = _sum_core(m, kn, scope, col)
    return _noted(m, scope, phrase, col) if phrase is not None else None


def _sum_core(m: Model, kn: KnowledgeIndex, scope: Scope, col: exp.Column) -> M | None:
    column = _col(col)
    origin = m.resolve(col, scope)
    if origin is None or origin.table is None or origin.column is None:
        return None  # колонка вложенного запроса: что в ней, из её имени не видно
    table, name = origin.table, origin.column
    leaf = origin.leaf
    tree = scope.expression
    groups = {
        (o.leaf_key, o.column)
        for g in (tree.args["group"].expressions if tree.args.get("group") else [])
        if isinstance(g, exp.Column) and (o := m.resolve(g, scope)) is not None
    }
    pins = m.pins(leaf.scope, leaf.alias)
    for unit in kn.units(table, name):
        if unit.data.get("unit"):
            return say("sum_in_unit", column=column, unit=unit.data["unit"])
        ucol = str(unit.data.get("unit_column", "")).lower()
        if ucol:
            if (origin.leaf_key, ucol) in groups:
                return say("sum_per_unit", column=column, unit_column=ucol)
            if ucol in pins:
                return say("sum_pinned_unit", column=column, unit_column=ucol)
            if _restricted(m, origin.leaf_key, ucol):
                return say("unit_some", column=column, unit_column=ucol)
            return say("sum_unit_mixed", column=column, unit_column=ucol)
    for measure in kn.measures(table, name):
        if str(measure.data.get("additive", "")).lower() in ("не по времени", "snapshot", "balance"):
            dcol = str(measure.data.get("date", "")).lower()
            if dcol and ((origin.leaf_key, dcol) in groups or dcol in pins):
                return say("sum_balance_day", column=column)
            if dcol and _restricted(m, origin.leaf_key, dcol):
                return say("dates_some", column=column, date=dcol)
            return say("sum_balance_dates", column=column, date=dcol or M("rd_date_unnamed"))
    return say("sum", column=column)
