"""Ответы человека, которые меняют, что считать верным запросом: выбор версии у связи (`version_choice`) и у ключа (`version_pick`).

Ответ подтверждает смысл, а не выключает проверку. Запрос разбирается по СПИСКУ ДОКАЗАННЫХ форм; форма, которой в списке нет, при
наличии ответа это «не проверено», а не «чисто».

Выбор версии у связи (`version_choice`: `latest` или `at_date` + `date_column` «таблица.колонка»): над соединением дочерней таблицы
с родителем по связи ищутся условия на колонки версии родителя (`versioned_by`):
- на дату: колонка родителя сравнивается с колонкой другой таблицы (`ops.op_date >= r.valid_from AND ops.op_date < r.valid_to`,
  `r.rate_date = ops.op_date`, `BETWEEN`); дата запроса определяется по этой колонке;
- последняя: `IS NULL` у колонки конца периода, `колонка = (SELECT MAX(колонка) …)` без связи с внешней строкой;
- условие на фиксированную дату или параметр: «фиксированная дата»;
- прочее (подзапрос вместо родителя, OR, функции): «не разобрано».
"""

from __future__ import annotations

from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.model import Model, conjuncts
from analyst.knowledge import fields as F
from analyst.contracts import FactKind

_CMP = (exp.EQ, exp.LT, exp.LTE, exp.GT, exp.GTE)


def _bare(name: str) -> str:
    return name.lower().rsplit(".", 1)[-1]


def _aliases_of(m: Model, scope: Scope, table: str) -> list[str]:
    out = []
    for alias, (node, source) in m.sources(scope).items():
        if not isinstance(source, Scope) and isinstance(node, exp.Table) and m.physical_name(node) == table:
            out.append(alias)
    return out


def _conditions(scope: Scope) -> list[tuple[exp.Expression, bool]]:
    """Условия WHERE и ON одним списком: (узел, из ON)."""
    sel = scope.expression
    out: list[tuple[exp.Expression, bool]] = []
    if not isinstance(sel, exp.Select):
        return out
    where = sel.args.get("where")
    if where is not None:
        out += [(n, False) for n in conjuncts(where.this)]
    for join in sel.args.get("joins") or []:
        out += [(n, True) for n in conjuncts(join.args.get("on"))]
    return out


def _column_alias(col: exp.Column) -> str:
    return col.table.lower() if col.table else ""


def _forms(m: Model, scope: Scope, alias: str, vby: set[str]) -> list[tuple[str, str | None]]:
    """Как запрос выбирает версию родителя `alias`: ("at", "таблица.колонка"), ("latest", None), ("const", None), ("unknown", None)."""
    forms: list[tuple[str, str | None]] = []

    def origin_of(col: exp.Column) -> str | None:
        o = m.resolve(col, scope)
        return f"{o.table}.{o.column}" if o is not None and o.table and o.column else None

    def date_first(cols: list[exp.Column]) -> exp.Column:
        """Среди колонок внешней строки сначала колонка-дата: `o.cur` в условии выбора версии дату не задаёт."""
        for c in cols:
            o = m.resolve(c, scope)
            if o is not None and o.table and o.column and any(w in m.kn.column_type(o.table, o.column).lower() for w in ("date", "time")):
                return c
        return cols[0]

    def mine(col: exp.Column) -> bool:
        return col.name.lower() in vby and _column_alias(col) in (alias, "") and (_column_alias(col) == alias or len(m.sources(scope)) == 1)

    for node, _on in _conditions(scope):
        cols = [c for c in node.find_all(exp.Column) if not isinstance(c.this, exp.Star)]
        mine_cols = [c for c in cols if mine(c)]
        if not mine_cols:
            continue
        others = [c for c in cols if c not in mine_cols]
        subquery = node.find(exp.Subquery) or node.find(exp.Select)
        while isinstance(node, exp.Paren):
            node = node.this
        if isinstance(node, (exp.Or, exp.Not, exp.Case)):
            forms.append(("unknown", None))
        elif isinstance(node, exp.Is):
            forms.append(("latest", None))  # колонка конца периода пуста: действующая версия
        elif subquery is not None:
            inner = subquery.this if isinstance(subquery, exp.Subquery) else subquery
            outer_refs = [c for c in inner.find_all(exp.Column) if _column_alias(c) in m.sources(scope) and _column_alias(c) != alias]
            has_max = inner.find(exp.Max) is not None
            if outer_refs and has_max:
                forms.append(("at", origin_of(date_first(outer_refs))))
            elif has_max:
                forms.append(("latest", None))
            else:
                forms.append(("unknown", None))
        elif isinstance(node, (*_CMP, exp.Between)):
            ref = [c for c in others if _column_alias(c) != alias]
            forms.append(("at", origin_of(date_first(ref))) if ref else ("const", None))
        else:
            forms.append(("unknown", None))
    return forms


def version_choice(m: Model) -> list[dict[str, Any]]:
    """Ответы `version_choice`, сверенные с запросом: [{kind: ok | mismatch | unknown, ...}]."""
    out: list[dict[str, Any]] = []
    for scope in m.select_scopes:
        for child in {m.physical_name(n) for _a, (n, s) in m.sources(scope).items() if isinstance(n, exp.Table) and not isinstance(s, Scope)}:
            if child is None:
                continue
            for fact in m.kn.facts(child, FactKind.RELATION):
                policy = str(fact.data.get(F.VERSION_CHOICE) or "").lower()
                parent = str(fact.data.get("to") or "")
                if policy not in ("latest", "at_date") or not parent:
                    continue
                vby = {str(c).lower() for c in (fact.data.get(F.VERSIONED_BY) or [])}
                child_aliases, parent_aliases = _aliases_of(m, scope, child), _aliases_of(m, scope, parent.lower())
                from analyst.checks.row_dups import _all_tables

                for alias, (_n, source) in m.sources(scope).items():  # родитель за подзапросом: способ выбора версии не разобрать
                    if isinstance(source, Scope) and parent.lower() in _all_tables(m, source) and any(alias in m.neighbours(scope, ca) for ca in child_aliases):
                        out.append({"child": child, "parent": parent, "policy": policy, "fact": fact.id, "kind": "unknown", "date_column": fact.data.get(F.DATE_COLUMN)})
                for pa in parent_aliases:
                    if not any(pa in m.neighbours(scope, ca) for ca in child_aliases):
                        continue
                    forms = _forms(m, scope, pa, vby)
                    if not forms:
                        continue
                    item = {"child": child, "parent": parent, "policy": policy, "fact": fact.id, "date_column": fact.data.get(F.DATE_COLUMN)}
                    kinds = {k for k, _d in forms}
                    dates = {d for k, d in forms if k == "at" and d}
                    if "unknown" in kinds or (kinds == {"at"} and not dates):
                        out.append({**item, "kind": "unknown"})
                    elif policy == "latest":
                        out.append({**item, "kind": "mismatch", "how": "at", "date": sorted(dates)[0]} if "at" in kinds else
                                   {**item, "kind": "mismatch", "how": "const"} if kinds == {"const"} else {**item, "kind": "ok"})
                    else:
                        want = _bare(str(fact.data.get(F.DATE_COLUMN) or ""))
                        want_full = str(fact.data.get(F.DATE_COLUMN) or "").lower()
                        good = {d for d in dates if d.lower() == want_full or _bare(d) == want}
                        if "latest" in kinds:
                            out.append({**item, "kind": "mismatch", "how": "latest"})
                        elif "const" in kinds and not dates:
                            out.append({**item, "kind": "mismatch", "how": "const"})
                        elif dates - good:
                            out.append({**item, "kind": "mismatch", "how": "other_date", "date": sorted(dates - good)[0]})
                        elif good:
                            out.append({**item, "kind": "ok"})
                        else:
                            out.append({**item, "kind": "unknown"})
    return out


# --- выбор версии строки (`version_pick` у ключа с `version`) ---------------------------------------------------


def version_direction(m: Model, leaf_key: tuple[int, str], version_cols: set[str], table: str) -> str:
    """Какую версию сущности берёт запрос: "last", "first", "const" (номер версии задан числом), "unknown" (не разобрано)
    или "none" (версия не ограничена). Доказанные формы: `MAX(версия)` и `MIN(версия)` (в подзапросе или в сравнении), порядок по версии
    у `row_number()`/`rank()` в окне или у `DISTINCT ON` (DESC — последняя, ASC — первая), `NOT EXISTS` с более новой (более старой)
    версией, отбор `версия = число`."""
    from analyst.checks.temporal import mentioned

    if not mentioned(m, leaf_key, version_cols):
        return "none"
    found: set[str] = set()
    by_expr = {id(sc.expression): sc for sc in m.scopes}
    for col in m.tree.find_all(exp.Column):
        if isinstance(col.this, exp.Star) or col.name.lower() not in version_cols:
            continue
        sel = col.parent_select
        scope = by_expr.get(id(sel)) if sel is not None else None
        o = m.resolve(col, scope) if scope is not None else None
        if o is None or o.table != table:  # любой экземпляр этой таблицы: версия выбирается и в коррелированном подзапросе
            continue
        node: exp.Expression | None = col.parent
        direction = ""
        while node is not None and node is not sel:
            if isinstance(node, exp.Max):
                direction = "last"
                break
            if isinstance(node, exp.Min):
                direction = "first"
                break
            if isinstance(node, exp.Ordered):
                parent = node.parent
                holder = parent.parent if isinstance(parent, exp.Order) else None
                if isinstance(holder, exp.Window) or (isinstance(holder, exp.Select) and holder.args.get("distinct") is not None
                                                     and holder.args["distinct"].args.get("on") is not None):
                    direction = "last" if node.args.get("desc") else "first"
                break
            if isinstance(node, (exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE)) and any(isinstance(x, exp.Literal) and not x.is_string for x in (node.left, node.right)):
                literal = next(x for x in (node.left, node.right) if isinstance(x, exp.Literal))
                direction = "first" if isinstance(node, exp.EQ) and literal.this == "1" else "const"
                break
            if isinstance(node, (exp.GT, exp.GTE, exp.LT, exp.LTE)) and isinstance(node.left, exp.Column) and isinstance(node.right, exp.Column):
                inner_aliases = set(m.sources(scope)) if scope is not None else set()
                if (col.table.lower() if col.table else "") not in inner_aliases or node.find_ancestor(exp.Exists) is None or not isinstance(node.find_ancestor(exp.Exists).parent, exp.Not):
                    break  # внешняя колонка этого сравнения: направление задаёт внутренняя
                inner_is_left = node.left is col
                newer = isinstance(node, (exp.GT, exp.GTE)) == inner_is_left  # внутренняя версия новее внешней
                direction = "last" if newer else "first"  # NOT EXISTS более новой версии оставляет последнюю
                break
            node = node.parent
        if direction:  # просто упоминание версии в условии (например, `версия = (SELECT MAX…)`) направления не задаёт
            found.add(direction)
    return next(iter(found)) if len(found) == 1 else "unknown"


# --- правила таблицы (факт `rule`: `sql_condition`, `applies_to`, `always`; ответы `values_changed`, `intended`) -------------------


def _normal(node: exp.Expression) -> str:
    """Условие без имён таблиц и псевдонимов, в нижнем регистре: так сравниваются отбор запроса и условие правила."""
    copy = node.copy()
    for col in list(copy.find_all(exp.Column)):
        col.set("table", None)
    return copy.sql(dialect="postgres").lower().replace(" ", "")


def _rule_parts(cond: str) -> list[str] | None:
    import sqlglot

    try:
        tree = sqlglot.parse_one(cond, dialect="postgres")
    except Exception:  # noqa: BLE001 - условие не разобралось: правило проверить нечем
        return None
    return [_normal(p) for p in conjuncts(tree)]


def rule_findings(m: Model) -> list[dict[str, Any]]:
    """Правила таблиц против запроса: kind = missing (запрос не исключает то, что человек велел исключать всегда),
    unclear (условие у запроса записано иначе), stale (человек ответил «значения изменились», а запрос это условие использует),
    intended (по условию ничего не отбирается или отбирается всё, человек так задумал)."""
    out: list[dict[str, Any]] = []
    for scope in m.select_scopes:
        for alias, (node, source) in m.sources(scope).items():
            if isinstance(source, Scope) or not isinstance(node, exp.Table):
                continue
            table = m.physical_name(node)
            if table is None:
                continue
            have = {_normal(n) for n, _on in _conditions(scope)}
            for fact in m.kn.facts(table, FactKind.RULE):
                cond = str(fact.data.get(F.SQL_CONDITION) or "")
                parts = _rule_parts(cond) if cond else None
                if not parts:
                    continue
                present = all(p in have for p in parts)
                item = {"table": table, "fact": fact.id, "cond": cond}
                if fact.data.get(F.VALUES_CHANGED) and present:
                    out.append({**item, "kind": "stale"})
                elif fact.data.get(F.INTENDED) and present:
                    out.append({**item, "kind": "intended"})
                elif fact.data.get(F.ALWAYS) is True and not present and not fact.data.get(F.VALUES_CHANGED):
                    cols = {c.name.lower() for part in conjuncts(_parse(cond)) for c in part.find_all(exp.Column)}
                    mentions = any(c.name.lower() in cols for n, _on in _conditions(scope) for c in n.find_all(exp.Column))
                    out.append({**item, "kind": "unclear" if mentions else "missing"})
    return out


def _parse(cond: str) -> exp.Expression:
    import sqlglot

    return sqlglot.parse_one(cond, dialect="postgres")
