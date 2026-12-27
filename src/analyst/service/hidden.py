"""Скрытые колонки: какие колонки результата не уходят модели (3.8, п. 4).

Принцип: колонка результата видна, только если ДОКАЗАНО, что она чистая. Сопоставление идёт по МЕСТУ колонки, не по имени.

    hidden_positions(sql, env, n) -> номера (с нуля) скрытых колонок результата из n

1. В запросе нет таблиц со скрытыми колонками — чисто всё.
2. Иначе доказательство: все узлы дерева из короткого списка понятных (`_known`), каждая колонка разрешилась в известную колонку известной
   таблицы или результата подзапроса, и разбор по местам показал, что колонка не выросла из скрытой. Не доказано — скрыто.
   Скрытость идёт через выражения, подзапросы, CTE, UNION и соединения. Условия WHERE, HAVING, ON, GROUP BY, ORDER BY (в том числе по
   номеру колонки), окна и DISTINCT, которые трогают скрытое, делают скрытыми все колонки той же области (результат зависит от значений).
   Любая незнакомая форма узла, источника или области видимости скрывает результат целиком.

`agent_needs_human` — правило 4: запрос агента, где скрытая колонка стоит в WHERE, HAVING, JOIN, GROUP BY или ORDER BY, значений не выдаёт,
но сравнение с константой позволяет их угадывать; поэтому нужен человек. Соединение по равенству двух колонок можно.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from sqlglot import exp
from analyst.service.i18n import T

Env = dict[str, set[str]]  # таблица (малыми буквами, с схемой и без) -> скрытые колонки (малыми буквами)
Columns = Mapping[str, list[str]]  # таблица (малыми буквами) -> колонки по порядку

_PARAM = re.compile(r"\{\{\s*[A-Za-z_][A-Za-z0-9_.]*\s*\}\}")
_QUERY = (exp.Select, exp.SetOperation, exp.Subquery)


def env_from_source(hidden: list[str]) -> Env:
    """`схема.таблица.колонка` -> окружение для разбора."""
    env: Env = {}
    for path in hidden:
        schema, table, column = (x.lower() for x in path.split(".", 2))
        env.setdefault(f"{schema}.{table}", set()).add(column)
        env.setdefault(table, set()).add(column)
    return env


class Unknown(Exception):
    """Незнакомая форма: результат скрывается целиком."""


# --- шаги 1 и 2: быстрые ответы ---------------------------------------------------------------------------------------


def _parse(sql: str, dialect: str) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(_PARAM.sub("0", sql), read=dialect)
    except Exception:  # noqa: BLE001
        return None


def _table_key(t: exp.Table) -> str:
    name = t.name.lower()
    return f"{t.db.lower()}.{name}" if t.db else name


def _hidden_of(t: exp.Table, env: Env) -> set[str]:
    key = _table_key(t)
    return set(env.get(key, ())) | (set(env.get(t.name.lower(), ())) if not t.db else set())


def _all_hidden_names(env: Env) -> set[str]:
    out: set[str] = set()
    for v in env.values():
        out |= v
    return out


def _touches_hidden_table(tree: exp.Expression, env: Env) -> bool:
    return any(isinstance(t, exp.Table) and _hidden_of(t, env) for t in tree.find_all(exp.Table))


_KNOWN = (
    exp.Select, exp.SetOperation, exp.Subquery, exp.Table, exp.TableAlias, exp.Identifier, exp.Column, exp.Alias, exp.Star, exp.Literal,
    exp.Boolean, exp.Null, exp.From, exp.Join, exp.Where, exp.Group, exp.Having, exp.Order, exp.Ordered, exp.Limit, exp.Offset, exp.With,
    exp.CTE, exp.Values, exp.Tuple, exp.Paren, exp.Distinct, exp.Window, exp.WindowSpec, exp.Lateral, exp.Unnest, exp.Filter,
    exp.Binary, exp.Unary, exp.Func, exp.Predicate, exp.Case, exp.If, exp.Array, exp.Cast, exp.DataType, exp.DataTypeParam, exp.Bracket,
    exp.Interval, exp.Qualify, exp.Fetch,
)
_UNKNOWN = (exp.Columns, exp.PositionalColumn, exp.Lambda)


def _known(node: exp.Expression) -> bool:
    return isinstance(node, _KNOWN) and not isinstance(node, _UNKNOWN)


# --- шаг 3: разбор по местам ------------------------------------------------------------------------------------------


@dataclass
class Rel:
    names: list[str | None]
    taint: list[bool]
    open: bool = False  # ширина неизвестна
    open_taint: bool = False  # в неизвестной части может быть скрытое

    def any(self) -> bool:
        return any(self.taint) or self.open_taint


@dataclass
class Scope:
    rels: list[tuple[str, Rel]] = field(default_factory=list)


@dataclass
class Analyzer:
    env: Env
    tcols: Mapping[str, list[str]]
    names: set[str]
    uses: list[tuple[str, exp.Expression]] = field(default_factory=list)  # (где, условие) — для правила 4
    no_sub: bool = False  # считать подзапросы чистыми: их условия уже учтены внутри
    row_order: bool = False  # окно сортирует или делит по скрытому: порядок строк результата зависит от значений

    # --- запросы ---

    def query(self, node: exp.Expression, ctes: dict[str, Rel], scopes: list[Scope]) -> Rel:
        if isinstance(node, exp.Subquery):
            if node.args.get("alias") is not None and not isinstance(node.this, _QUERY):
                raise Unknown("subquery")
            return self.query(node.this, ctes, scopes)
        if isinstance(node, exp.SetOperation):  # Union, Intersect, Except
            left, right = self.query(node.left, ctes, scopes), self.query(node.right, ctes, scopes)
            if left.open or right.open or len(left.names) != len(right.names):
                if left.any() or right.any():
                    raise Unknown("width")
                return Rel([], [], True, False)
            taint = [a or b for a, b in zip(left.taint, right.taint, strict=True)]
            dedup = not (isinstance(node, exp.Union) and node.args.get("distinct") is False)  # UNION ALL — единственный без сравнения строк
            if dedup and any(taint):
                taint = [True] * len(taint)  # дубли и совпадение строк зависят от всех колонок
            return Rel(list(left.names), taint)
        if isinstance(node, exp.Select):
            return self.select(node, ctes, scopes)
        raise Unknown(type(node).__name__)

    def select(self, sel: exp.Select, ctes: dict[str, Rel], scopes: list[Scope]) -> Rel:
        for key in ("kind", "hint", "exclude", "operation_modifiers", "laterals", "match", "sample", "connect", "prewhere", "locks", "into", "cluster", "distribute", "sort"):
            if sel.args.get(key):
                raise Unknown(f"select.{key}")
        ctes = dict(ctes)
        w = sel.args.get("with_") or sel.args.get("with")
        if w is not None:
            if w.args.get("recursive"):
                raise Unknown("recursive")
            for cte in w.expressions:
                rel = self.query(cte.this, ctes, scopes)
                cols = [c.name.lower() for c in cte.args["alias"].columns] if cte.args.get("alias") is not None and cte.args["alias"].columns else None
                ctes[cte.alias.lower()] = _rename(rel, cols)
        scope = Scope()
        chain = [scope, *scopes]
        implicit = False
        frm = sel.args.get("from_") or sel.args.get("from")
        items: list[tuple[exp.Expression, exp.Join | None]] = []
        if frm is not None:
            items.append((frm.this, None))
        for j in sel.args.get("joins") or ():
            if str(j.args.get("method") or "").upper() == "NATURAL":
                raise Unknown("natural")
            items.append((j.this, j))
        for node, join in items:
            alias, rel = self.source(node, ctes, chain)
            scope.rels.append((alias, rel))
            if join is not None:
                cond = join.args.get("on")
                if cond is not None and self.cond("join", cond, ctes, chain):
                    implicit = True
                for ident in join.args.get("using") or ():
                    if self.column(exp.column(ident.name), chain):
                        implicit = True
        # колонки результата
        outer_flag, self.row_order = self.row_order, False
        names: list[str | None] = []
        taint: list[bool] = []
        open_ = False
        open_taint = False
        for proj in sel.expressions:
            inner = proj.this if isinstance(proj, exp.Alias) else proj
            if isinstance(inner, exp.Star) or (isinstance(inner, exp.Column) and isinstance(inner.this, exp.Star)):
                if inner.args.get("except_") or inner.args.get("except") or inner.args.get("replace") or inner.args.get("rename"):
                    raise Unknown("star modifiers")
                tab = inner.table.lower() if isinstance(inner, exp.Column) else ""
                rels = [r for a, r in scope.rels if (not tab or a == tab)]
                if tab and not rels:
                    raise Unknown("star source")
                for r in rels:
                    names += r.names
                    taint += r.taint
                    open_ = open_ or r.open
                    open_taint = open_taint or r.open_taint
                continue
            names.append(proj.alias.lower() if isinstance(proj, exp.Alias) else (inner.name.lower() if isinstance(inner, exp.Column) else None))
            taint.append(self.taint(inner, ctes, chain))
        # условия, от которых зависит набор строк и порядок; имена результата видны им как запасные
        out_chain = [*chain, Scope([("", Rel(list(names), list(taint), open_, open_taint))])]
        for key, label in (("where", "where"), ("having", "having"), ("qualify", "qualify")):
            clause = sel.args.get(key)
            if clause is not None and self.cond(label, clause.this, ctes, out_chain):
                implicit = True
        for key, label in (("group", "group"), ("order", "order")):
            clause = sel.args.get(key)
            if clause is not None:
                for e in clause.expressions:
                    if self.positional_or_taint(e, taint, ctes, out_chain, names):
                        self.uses.append((label, e))
                        implicit = True
        for key in ("limit", "offset"):
            clause = sel.args.get(key)
            if clause is not None and self.taint(clause, ctes, out_chain):
                implicit = True
        for wdef in sel.args.get("windows") or ():
            if self.taint(wdef, ctes, out_chain):
                implicit = True
        distinct = sel.args.get("distinct")
        if distinct is not None and distinct.args.get("on"):
            if any(self.positional_or_taint(e, taint, ctes, out_chain, names) for e in distinct.args["on"]):
                implicit = True
        if self.row_order:
            implicit = True
        self.row_order = outer_flag
        if implicit:
            taint = [True] * len(taint)
            open_taint = open_taint or open_
        if distinct is not None and any(taint):
            taint = [True] * len(taint)
        return Rel(names, taint, open_, open_taint)

    def positional_or_taint(
        self, e: exp.Expression, out_taint: list[bool], ctes: dict[str, Rel], chain: list[Scope], out_names: list[str | None] | None = None
    ) -> bool:
        """ORDER BY, GROUP BY, DISTINCT ON: целое число — номер колонки результата; простое имя — и входная колонка, и имя результата."""
        inner = e.this if isinstance(e, exp.Ordered) else e
        if isinstance(inner, exp.Column) and not inner.table and out_names is not None and not isinstance(inner.this, exp.Star):
            by_alias = any(t for n, t in zip(out_names, out_taint, strict=True) if n == inner.name.lower())
            if by_alias:
                return True  # PG в ORDER BY берёт имя результата, в GROUP BY — входную колонку: учитываем оба толкования
        if isinstance(inner, exp.Literal) and not inner.is_string:
            try:
                idx = int(inner.this) - 1
            except ValueError:
                raise Unknown("column number") from None
            if not 0 <= idx < len(out_taint):
                raise Unknown("column number out of range")
            return out_taint[idx]
        return self.taint(e, ctes, chain)

    def cond(self, label: str, expr: exp.Expression, ctes: dict[str, Rel], chain: list[Scope]) -> bool:
        """Трогает ли условие скрытое. Запоминает по сравнениям, для правила 4."""
        any_t = False
        for part in _conjuncts(expr):
            if self.taint(part, ctes, chain):
                any_t = True
                self.no_sub = True
                try:
                    direct = self.taint(part, ctes, chain)
                finally:
                    self.no_sub = False
                if direct:
                    self.uses.append((label, part))
        return any_t

    # --- источники ---

    def source(self, node: exp.Expression, ctes: dict[str, Rel], chain: list[Scope]) -> tuple[str, Rel]:
        alias_node = node.args.get("alias")
        alias_cols = [c.name.lower() for c in alias_node.columns] if alias_node is not None and alias_node.columns else None
        alias = (node.alias or "").lower()
        if isinstance(node, exp.Table):
            if node.args.get("joins"):
                raise Unknown("joins in table")
            if not isinstance(node.this, exp.Identifier):
                rel = Rel([], [], True, self._args_taint(node, ctes, chain))
                return alias or "", _rename(rel, alias_cols)
            name = node.name.lower()
            if not node.db and name in ctes:
                rel = ctes[name]
            else:
                rel = self.base(node)
            return alias or name, _rename(rel, alias_cols)
        if isinstance(node, exp.Subquery):
            inner = node.this
            if isinstance(inner, exp.Table) and inner.args.get("joins"):  # (t join o on ...) j
                rels: list[Rel] = []
                implicit = False
                sub_scope = Scope()
                sub_chain = [sub_scope, *chain]
                first_alias, first = self.source(_strip(inner), ctes, sub_chain)
                sub_scope.rels.append((first_alias, first))
                rels.append(first)
                for j in inner.args["joins"]:
                    if str(j.args.get("method") or "").upper() == "NATURAL":
                        raise Unknown("natural")
                    a, r = self.source(j.this, ctes, sub_chain)
                    sub_scope.rels.append((a, r))
                    rels.append(r)
                    if j.args.get("on") is not None and self.cond("join", j.args["on"], ctes, sub_chain):
                        implicit = True
                    if j.args.get("using"):
                        raise Unknown("using in group")
                names: list[str | None] = []
                taint: list[bool] = []
                for r in rels:
                    if r.open:
                        raise Unknown("open in group")
                    names += r.names
                    taint += r.taint
                if implicit:
                    taint = [True] * len(taint)
                return alias, _rename(Rel(names, taint), alias_cols)
            rel = self.query(inner, ctes, chain[1:] if False else chain)
            return alias, _rename(rel, alias_cols)
        if isinstance(node, exp.Lateral):
            inner = node.this
            if not isinstance(inner, exp.Subquery):
                raise Unknown("lateral")
            rel = self.query(inner.this, ctes, chain)
            lat_alias = node.args.get("alias")
            cols = [c.name.lower() for c in lat_alias.columns] if lat_alias is not None and lat_alias.columns else None
            return (node.alias or "").lower(), _rename(rel, cols)
        if isinstance(node, exp.Unnest):
            taint = self._args_taint(node, ctes, chain)
            return alias, _rename(Rel([], [], True, taint), alias_cols)
        if isinstance(node, exp.Values):
            width = len(node.expressions[0].expressions) if node.expressions else 0
            cols_taint = [False] * width
            for row in node.expressions:
                if len(row.expressions) != width:
                    raise Unknown("values")
                for i, e in enumerate(row.expressions):
                    cols_taint[i] = cols_taint[i] or self.taint(e, ctes, chain)
            names = alias_cols or [f"column{i + 1}" for i in range(width)]
            return alias, Rel(list(names), cols_taint)
        raise Unknown(type(node).__name__)

    def _args_taint(self, node: exp.Expression, ctes: dict[str, Rel], chain: list[Scope]) -> bool:
        return any(self.taint(c, ctes, chain) for c in node.iter_expressions() if not isinstance(c, exp.TableAlias))

    def base(self, t: exp.Table) -> Rel:
        hidden = _hidden_of(t, self.env)
        key = _table_key(t)
        cols = self.tcols.get(key) or self.tcols.get(t.name.lower())
        if cols is None:
            if hidden:
                raise Unknown(f"no column list for {key}")
            return Rel([], [], True, False)
        return Rel([c.lower() for c in cols], [c.lower() in hidden for c in cols])

    # --- выражения ---

    def taint(self, e: exp.Expression, ctes: dict[str, Rel], chain: list[Scope]) -> bool:
        if isinstance(e, exp.Column):
            return self.column(e, chain)
        if isinstance(e, (exp.Select, exp.SetOperation, exp.Subquery)) and self.no_sub:
            return False
        if isinstance(e, (exp.Select, exp.SetOperation)):
            return self.query(e, ctes, chain).any()
        if isinstance(e, exp.Subquery):
            if isinstance(e.this, _QUERY):
                return self.query(e.this, ctes, chain).any()
            raise Unknown("subquery in expression")
        if isinstance(e, (exp.Star, exp.Literal, exp.Null, exp.Boolean)):
            return False
        if isinstance(e, (exp.Lambda, exp.Table, exp.Lateral)):
            raise Unknown(type(e).__name__)
        if isinstance(e, exp.Window):
            spec_taint = any(self.taint(c, ctes, chain) for c in [*(e.args.get("partition_by") or []), *((e.args.get("order").expressions) if e.args.get("order") else [])])
            if spec_taint:
                self.row_order = True
        result = False
        for child in e.iter_expressions():
            if self.taint(child, ctes, chain):
                result = True
        return result

    def column(self, col: exp.Column, chain: list[Scope]) -> bool:
        if isinstance(col.this, exp.Star):  # t.* внутри функции: строка целиком
            q = col.table.lower()
            for scope in chain:
                for alias, rel in scope.rels:
                    if alias == q:
                        return rel.any()
            raise Unknown("t.* not resolved")
        name, q = col.name.lower(), col.table.lower()
        for scope in chain:
            found = False
            result = False
            for alias, rel in scope.rels:
                if q and alias != q:
                    continue
                if name in rel.names:
                    found = True
                    result = result or rel.taint[rel.names.index(name)]
            if found:
                return result
            if not q:  # строка целиком: имя совпало с псевдонимом источника (раньше, чем «может быть в неизвестной части»)
                for alias, rel in scope.rels:
                    if alias == name:
                        return rel.any()
            opened = [rel for alias, rel in scope.rels if rel.open and (not q or alias == q)]
            if opened:  # колонка может быть в той части, ширина которой неизвестна
                return any(r.open_taint for r in opened)
        raise Unknown(f"column {name} not resolved")


def _strip(t: exp.Table) -> exp.Table:
    c = t.copy()
    c.set("joins", None)
    return c


def _conjuncts(e: exp.Expression) -> list[exp.Expression]:
    if isinstance(e, exp.And):
        return _conjuncts(e.left) + _conjuncts(e.right)
    if isinstance(e, exp.Paren):
        return _conjuncts(e.this)
    return [e]


def _rename(rel: Rel, cols: list[str] | None) -> Rel:
    if not cols:
        return rel
    if rel.open and not rel.names:  # функция или unnest со списком имён: ширина задана списком, скрытость одна на все
        return Rel(list(cols), [rel.open_taint] * len(cols), True, rel.open_taint)
    names: list[str | None] = list(rel.names)
    for i, c in enumerate(cols):
        if i < len(names):
            names[i] = c
    return Rel(names, list(rel.taint), rel.open, rel.open_taint)


# --- публичный вход ------------------------------------------------------------------------------------------------------


def hidden_positions(
    sql: str, env: Mapping[str, set[str]], n: int, dialect: str = "postgres", table_columns: Columns | None = None
) -> set[int]:
    """Номера (с нуля) колонок результата из `n`, которые нельзя показывать модели."""
    if not env:
        return set()
    everything = set(range(n))
    tree = _parse(sql, dialect)
    if tree is None:
        return everything
    env = {k: set(v) for k, v in env.items()}
    if not _touches_hidden_table(tree, env):
        return set()
    names = _all_hidden_names(env)
    if not all(_known(n) for n in tree.walk()):
        return everything
    try:
        an = Analyzer(env, {k.lower(): v for k, v in (table_columns or {}).items()}, names)
        rel = an.query(tree, {}, [])
    except Unknown:
        return everything
    except Exception:  # noqa: BLE001 - любая неожиданность скрывает результат целиком
        return everything
    if rel.open or len(rel.taint) != n:
        return everything
    return {i for i, t in enumerate(rel.taint) if t}


def agent_needs_human(sql: str, env: Mapping[str, set[str]], dialect: str = "postgres", table_columns: Columns | None = None) -> str | None:
    """Правило 4: скрытая колонка в WHERE, HAVING, JOIN, GROUP BY, ORDER BY у запроса агента. Равенство двух колонок можно."""
    if not env:
        return None
    tree = _parse(sql, dialect)
    if tree is None:
        return None  # не разобрался: запрос остановит защита
    env = {k: set(v) for k, v in env.items()}
    if not _touches_hidden_table(tree, env):
        return None
    names = _all_hidden_names(env)
    if not all(_known(n) for n in tree.walk()):
        return T("s_hidden_unproven")
    an = Analyzer(env, {k.lower(): v for k, v in (table_columns or {}).items()}, names)
    try:
        an.query(tree, {}, [])
    except Exception:  # noqa: BLE001
        return T("s_hidden_unproven")
    for label, part in an.uses:
        if label in ("join", "where", "having", "qualify") and _column_equality(part):
            continue
        place = {"where": "WHERE", "having": "HAVING", "join": "JOIN", "group": "GROUP BY", "order": "ORDER BY", "qualify": "QUALIFY"}[label]
        return T("s_hidden_in_condition", place=place)
    return None


def _column_equality(e: exp.Expression) -> bool:
    return isinstance(e, (exp.EQ, exp.NullSafeEQ)) and isinstance(e.left, exp.Column) and isinstance(e.right, exp.Column)


def apply(columns: list[str], positions: set[int]) -> list[str]:
    """Имена скрытых колонок результата по номерам."""
    return [c for i, c in enumerate(columns) if i in positions]
