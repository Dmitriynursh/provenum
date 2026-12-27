"""Разбор SQL и разбор его структуры: параметры, области видимости, происхождение колонок,
отборы, связи между таблицами, уникальность стороны соединения.

Только текст и знания. К базе ничего отсюда не идёт.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from sqlglot import exp, parse
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, ScopeType, traverse_scope

from analyst.checks.know import KeyFact, KnowledgeIndex
from analyst.text import M

PARAM_RE = re.compile(r"\{\{\s*([^{}\s'\"]+?)\s*\}\}")
PARAM_PREFIX = "__analyst_param__"
PARAM_SUFFIX = "__"
_PLACEHOLDER_RE = re.compile(re.escape("'" + PARAM_PREFIX) + r"(.+?)" + PARAM_SUFFIX + "'")


class ParseFailure(Exception):
    """Запрос не разобрался. `message` — причина для человека (ключ каталога текстов и параметры)."""

    def __init__(self, message: str) -> None:
        super().__init__(str(message))
        self.message = message


# --- разбор ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Parsed:
    tree: exp.Expression
    param_names: tuple[str, ...]  # в порядке появления, с повторами


def parse_sql(sql: str) -> Parsed:
    """Параметры {{имя}} заменяются на строковый литерал с меткой: имя не теряется."""
    names: list[str] = []

    def sub(match: re.Match[str]) -> str:
        names.append(match.group(1))
        return f"'{PARAM_PREFIX}{match.group(1)}{PARAM_SUFFIX}'"

    text = PARAM_RE.sub(sub, sql)
    if "{{" in text or "}}" in text:
        raise ParseFailure(M("parse_braces"))
    try:
        statements = [s for s in parse(text, dialect="postgres") if s is not None]
    except SqlglotError as exc:
        first_line = str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__
        raise ParseFailure(M("parse_error", detail=first_line)) from exc
    if not statements:
        raise ParseFailure(M("parse_empty"))
    if len(statements) > 1:
        raise ParseFailure(M("parse_many", n=len(statements)))
    tree = statements[0]
    if isinstance(tree, exp.Subquery):
        tree = tree.unnest()
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        raise ParseFailure(M("parse_not_select"))
    return Parsed(tree, tuple(names))


def param_name(node: exp.Expression | None) -> str | None:
    """Имя параметра, если узел — подставленный вместо {{…}} литерал."""
    while isinstance(node, (exp.Paren, exp.Cast, exp.TryCast)):
        node = node.this
    if isinstance(node, exp.Literal) and node.is_string and node.this.startswith(PARAM_PREFIX):
        return node.this[len(PARAM_PREFIX) : -len(PARAM_SUFFIX)]
    return None


def params_in(node: exp.Expression) -> list[str]:
    names = []
    for lit in node.find_all(exp.Literal):
        name = param_name(lit)
        if name:
            names.append(name)
    return names


def restore_params(sql: str) -> str:
    return _PLACEHOLDER_RE.sub(lambda m: "{{" + m.group(1) + "}}", sql)


def walk_level(root: exp.Expression) -> Iterator[tuple[exp.Expression, exp.Window | None]]:
    """Узлы запроса без захода во вложенные запросы. Вторым — ближайшее окно-предок."""
    stack: list[tuple[exp.Expression, exp.Window | None]] = [(root, None)]
    while stack:
        node, win = stack.pop()
        yield node, win
        child_win = node if isinstance(node, exp.Window) else win
        for child in node.iter_expressions():
            if isinstance(child, (exp.Query, exp.With)):
                continue
            stack.append((child, child_win))


# --- происхождение колонок ------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    scope: Scope = field(compare=False)
    scope_key: int
    alias: str
    column: str


@dataclass(frozen=True)
class Origin:
    """Откуда колонка. steps — путь снаружи внутрь через подзапросы; table — настоящая
    таблица, если путь дошёл до неё без вычислений."""

    steps: tuple[Step, ...]
    table: str | None
    column: str | None

    @property
    def leaf(self) -> Step:
        return self.steps[-1]

    @property
    def leaf_key(self) -> tuple[int, str]:
        return (self.leaf.scope_key, self.leaf.alias)


def _key(scope: Scope) -> int:
    return id(scope.expression)


def conjuncts(expr: exp.Expression | None) -> list[exp.Expression]:
    if expr is None:
        return []
    while isinstance(expr, exp.Paren):
        expr = expr.this
    if isinstance(expr, exp.And):
        return conjuncts(expr.left) + conjuncts(expr.right)
    return [expr]


def conjuncts_nnf(expr: exp.Expression | None, negated: bool = False) -> list[tuple[exp.Expression, bool]]:
    """Конъюнкты с учётом NOT: (узел, под отрицанием ли). NOT (a OR b) раскрывается в NOT a AND NOT b."""
    if expr is None:
        return []
    while isinstance(expr, exp.Paren):
        expr = expr.this
    if isinstance(expr, exp.Not):
        return conjuncts_nnf(expr.this, not negated)
    if isinstance(expr, exp.And) and not negated:
        return conjuncts_nnf(expr.left) + conjuncts_nnf(expr.right)
    if isinstance(expr, exp.Or) and negated:
        return conjuncts_nnf(expr.left, True) + conjuncts_nnf(expr.right, True)
    return [(expr, negated)]


def is_const(node: exp.Expression) -> bool:
    if isinstance(node, (exp.Subquery, exp.Select)):
        return True
    return node.find(exp.Column) is None


def unwrap_column(node: exp.Expression) -> tuple[exp.Column | None, bool]:
    """Колонка под приведением типа, датой-функцией и т. п. Второе — была ли обёртка."""
    wrapped = False
    while True:
        if isinstance(node, exp.Column):
            return (None, wrapped) if isinstance(node.this, exp.Star) else (node, wrapped)
        if isinstance(node, exp.Paren):
            node = node.this
            continue
        if isinstance(node, (exp.Cast, exp.TryCast)):
            node, wrapped = node.this, True
            continue
        if isinstance(node, (exp.Add, exp.Sub)):
            left, right = node.left, node.right
            if is_const(right) and not is_const(left):
                node, wrapped = left, True
                continue
            if is_const(left) and not is_const(right):
                node, wrapped = right, True
                continue
            return None, wrapped
        if isinstance(node, exp.Func) and not isinstance(node, exp.AggFunc):
            cols = list(node.find_all(exp.Column))
            if len(cols) == 1 and node.find(exp.Query) is None:
                node, wrapped = cols[0], True
                continue
        return None, wrapped


_OPS = {
    exp.EQ: "=",
    exp.NEQ: "<>",
    exp.GT: ">",
    exp.GTE: ">=",
    exp.LT: "<",
    exp.LTE: "<=",
}
_NEGATE = {"=": "<>", "<>": "=", ">": "<=", ">=": "<", "<": ">=", "<=": ">"}
_FLIP = {">": "<", ">=": "<=", "<": ">", "<=": ">=", "=": "=", "<>": "<>"}


@dataclass
class Pred:
    scope: Scope
    node: exp.Expression
    col: exp.Column  # колонка без обёрток
    wrapped: bool
    op: str  # = <> > >= < <= between in in_query is like
    others: list[exp.Expression]
    in_join: bool  # из ON, а не из WHERE
    outer: bool = False  # из ON внешнего соединения: строки основной стороны не отбирает

    def params(self) -> list[str]:
        out: list[str] = []
        for other in self.others:
            out.extend(params_in(other))
        return out


@dataclass
class Uniq:
    """Уникальна ли сторона соединения по колонкам: True, False или None — не знаем."""

    state: bool | None
    facts: tuple[str, ...] = ()
    table: str | None = None
    note: str = ""


class Model:
    def __init__(self, parsed: Parsed, kn: KnowledgeIndex) -> None:
        self.parsed = parsed
        self.kn = kn
        self.tree = parsed.tree
        try:
            self.scopes: list[Scope] = list(traverse_scope(self.tree))
        except Exception as exc:  # noqa: BLE001 - любая ошибка оптимизатора = не разобрали
            raise ParseFailure(M("parse_structure", kind=type(exc).__name__)) from exc
        self.select_scopes = [s for s in self.scopes if isinstance(s.expression, exp.Select)]
        self._src: dict[int, dict[str, tuple[exp.Expression, object]]] = {}
        self._preds: dict[int, list[Pred]] = {}
        self._unrec: dict[int, list[tuple[exp.Expression, bool]]] = {}
        self._pins: dict[tuple[int, str], set[str]] | None = None
        self._edges: dict[int, dict[tuple[str, str], dict[str, set[str]]]] = {}
        self.used_facts: dict[str, object] = {}
        self.unparsed = self._find_unparsed()
        self.candidates: dict[str, list[dict]] = {}

    def _find_unparsed(self) -> list[str]:  # строки или сообщения каталога
        """Конструкции, которые проверки не разбирают: при них «чисто» невозможно."""
        found: list[str] = []
        tree = self.tree
        if tree.find(exp.Lateral):
            found.append("LATERAL")
        if any(j.args.get("method") == "NATURAL" for j in tree.find_all(exp.Join)):
            found.append("NATURAL JOIN")
        if tree.find(exp.Values) or tree.find(exp.Unnest):
            found.append(M("unp_values"))
        for table in tree.find_all(exp.Table):
            if not isinstance(table.this, exp.Identifier):
                found.append(M("unp_func"))
                break
        if tree.find(exp.GroupingSets) or tree.find(exp.Rollup) or tree.find(exp.Cube):
            found.append(M("unp_grouping"))
        with_ = tree.args.get("with_") or tree.args.get("with")
        if with_ is not None and with_.args.get("recursive"):
            found.append(M("unp_recursive"))
        return found

    def projection_expr(self, scope: Scope, alias: str, name: str) -> exp.Expression | None:
        """Выражение, которым подзапрос-источник строит колонку `name`; None — нет или звёздочка."""
        _node, source = self.sources(scope)[alias]
        if not isinstance(source, Scope) or source.is_set_operation:
            return None
        sel = source.expression
        if not isinstance(sel, exp.Select):
            return None
        for proj in sel.expressions:
            if not isinstance(proj, exp.Star) and proj.alias_or_name.lower() == name:
                target = proj.this if isinstance(proj, exp.Alias) else proj
                while isinstance(target, exp.Paren):
                    target = target.this
                return target
        return None

    # --- источники -------------------------------------------------------------------

    def sources(self, scope: Scope) -> dict[str, tuple[exp.Expression, object]]:
        key = _key(scope)
        if key not in self._src:
            self._src[key] = {n.lower(): v for n, v in scope.selected_sources.items()}
        return self._src[key]

    def physical_name(self, node: exp.Expression) -> str | None:
        if not isinstance(node, exp.Table) or not isinstance(node.this, exp.Identifier):
            return None
        db = node.args.get("db")
        return self.kn.table_name(db.name if db else "", node.name)

    def table_names(self) -> list[str]:
        """Настоящие таблицы запроса (без CTE) в порядке появления."""
        cte_names = {
            cte.alias_or_name.lower() for cte in self.tree.find_all(exp.CTE) if cte.alias_or_name
        }
        names: list[str] = []
        for table in self.tree.find_all(exp.Table):
            if not isinstance(table.this, exp.Identifier):
                continue
            if not table.args.get("db") and table.name.lower() in cte_names:
                continue
            name = self.physical_name(table)
            if name and name not in names:
                names.append(name)
        return names

    def source_columns(self, scope: Scope, alias: str) -> set[str] | None:
        """Имена колонок источника; None — неизвестно (нет в знаниях или есть звёздочка)."""
        node, source = self.sources(scope)[alias]
        if isinstance(source, Scope):
            if source.is_set_operation or not isinstance(source.expression, exp.Select):
                return None
            names: set[str] = set()
            for proj in source.expression.expressions:
                if isinstance(proj, exp.Star) or (
                    isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star)
                ):
                    return None
                names.add(proj.alias_or_name.lower())
            return names
        name = self.physical_name(node)
        return self.kn.column_names(name) if name else None

    def _pick_alias(self, scope: Scope, name: str) -> str | None:
        srcs = self.sources(scope)
        if not srcs:
            return None
        if len(srcs) == 1:
            return next(iter(srcs))
        has: list[str] = []
        unknown: list[str] = []
        for alias in srcs:
            cols = self.source_columns(scope, alias)
            if cols is None:
                unknown.append(alias)
            elif name in cols:
                has.append(alias)
        if len(has) == 1 and not unknown:
            return has[0]
        if not has and len(unknown) == 1:
            return unknown[0]
        return None

    def resolve(self, col: exp.Column, scope: Scope) -> Origin | None:
        if isinstance(col.this, exp.Star):
            return None
        name = col.name.lower()
        qual = col.table.lower() if col.table else ""
        current: Scope | None = scope
        while current is not None:
            if qual:
                alias = qual if qual in self.sources(current) else None
            else:
                alias = self._pick_alias(current, name)
            if alias is not None:
                return self.resolve_in(current, alias, name)
            current = current.parent if current.scope_type is ScopeType.SUBQUERY else None
        return None

    def resolve_in(self, scope: Scope, alias: str, name: str) -> Origin:
        step = Step(scope, _key(scope), alias, name)
        node, source = self.sources(scope)[alias]
        if not isinstance(source, Scope):
            table = self.physical_name(node)
            return Origin((step,), table, name if table else None)
        inner = source
        if inner.is_set_operation or not isinstance(inner.expression, exp.Select):
            return Origin((step,), None, None)
        sel = inner.expression
        if self.is_collapsing(inner):
            return Origin((step,), None, None)
        for proj in sel.expressions:
            if proj.alias_or_name.lower() == name and not isinstance(proj, exp.Star):
                target = proj.this if isinstance(proj, exp.Alias) else proj
                while isinstance(target, exp.Paren):
                    target = target.this
                if isinstance(target, exp.Column) and not isinstance(target.this, exp.Star):
                    deeper = self.resolve(target, inner)
                    if deeper:
                        return Origin((step, *deeper.steps), deeper.table, deeper.column)
                return Origin((step,), None, None)
        for proj in sel.expressions:
            star_table = ""
            if isinstance(proj, exp.Star):
                pass
            elif isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star):
                star_table = proj.table
            else:
                continue
            probe = exp.column(name, table=star_table or None)
            deeper = self.resolve(probe, inner)
            if deeper:
                return Origin((step, *deeper.steps), deeper.table, deeper.column)
        return Origin((step,), None, None)

    def is_collapsing(self, scope: Scope) -> bool:
        """Подзапрос схлопывает строки: GROUP BY, DISTINCT или итог без группировки."""
        sel = scope.expression
        if not isinstance(sel, exp.Select):
            return True
        if sel.args.get("group") or sel.args.get("distinct"):
            return True
        return any(isinstance(n, exp.AggFunc) and w is None for n, w in walk_level(sel))

    # --- отборы ----------------------------------------------------------------------

    def preds(self, scope: Scope) -> list[Pred]:
        key = _key(scope)
        if key in self._preds:
            return self._preds[key]
        sel = scope.expression
        out: list[Pred] = []
        unrec: list[tuple[exp.Expression, bool]] = []
        if isinstance(sel, exp.Select):
            where = sel.args.get("where")
            for node, neg in conjuncts_nnf(where.this if where else None):
                if not self._add_pred(out, scope, node, False, False, neg):
                    unrec.append((node, False))
            for join in sel.args.get("joins") or []:
                outer = str(join.args.get("side") or "").upper() in ("LEFT", "RIGHT", "FULL")
                for node, neg in conjuncts_nnf(join.args.get("on")):
                    if not self._add_pred(out, scope, node, True, outer, neg):
                        unrec.append((node, outer))
        self._preds[key] = out
        self._unrec[key] = unrec
        return out

    def unrecognized(self, scope: Scope) -> list[tuple[exp.Expression, bool]]:
        """Условия WHERE/ON, которые проверки не разбирают (OR, CASE, булева функция…). (узел, из ON внешнего)."""
        self.preds(scope)
        return self._unrec[_key(scope)]

    def pred_of(self, scope: Scope, node: exp.Expression) -> Pred | None:
        out: list[Pred] = []
        ok = False
        for n, neg in conjuncts_nnf(node):
            ok = self._add_pred(out, scope, n, False, False, neg)
        return out[0] if len(out) == 1 and ok else None

    def _add_pred(
        self, out: list[Pred], scope: Scope, node: exp.Expression, in_join: bool, outer: bool, neg: bool
    ) -> bool:
        """True, если условие разобрано (или заведомо не про значения колонок и констант)."""
        for cls, op in _OPS.items():
            if isinstance(node, cls):
                left, right = node.left, node.right
                lc, lw = unwrap_column(left)
                rc, rw = unwrap_column(right)
                if neg:
                    op = _NEGATE[op]
                if lc is not None and is_const(right):
                    out.append(Pred(scope, node, lc, lw, op, [right], in_join, outer))
                    return True
                if rc is not None and is_const(left):
                    out.append(Pred(scope, node, rc, rw, _FLIP[op], [left], in_join, outer))
                    return True
                # колонка с колонкой: соединение или сравнение строк, на отборы по константам не влияет
                return not neg and not is_const(left) and not is_const(right) and lc is not None and rc is not None
        if isinstance(node, exp.Between):
            col, wrapped = unwrap_column(node.this)
            low, high = node.args.get("low"), node.args.get("high")
            if col is not None and low is not None and high is not None:
                out.append(Pred(scope, node, col, wrapped, "not_between" if neg else "between", [low, high], in_join, outer))
                return True
        elif isinstance(node, exp.In):
            col, wrapped = unwrap_column(node.this)
            if col is None:
                return False
            if node.args.get("query") is not None:
                out.append(Pred(scope, node, col, wrapped, "not_in_query" if neg else "in_query", [], in_join, outer))
                return True
            values = list(node.expressions)
            if values and all(is_const(v) for v in values):
                out.append(Pred(scope, node, col, wrapped, "not_in" if neg else "in", values, in_join, outer))
                return True
        elif isinstance(node, exp.Is):
            col, wrapped = unwrap_column(node.this)
            if col is not None:
                out.append(Pred(scope, node, col, wrapped, "is_not" if neg else "is", [], in_join, outer))
                return True
        elif isinstance(node, (exp.Like, exp.ILike)):
            col, wrapped = unwrap_column(node.this)
            if col is not None:
                out.append(Pred(scope, node, col, wrapped, "not_like" if neg else "like", [node.expression], in_join, outer))
                return True
        elif isinstance(node, exp.Exists):
            return True
        return False

    def pins(self, scope: Scope, alias: str) -> set[str]:
        """Колонки источника, зафиксированные отбором на одно значение (в этом запросе)."""
        if self._pins is None:
            pins: dict[tuple[int, str], set[str]] = {}
            for sc in self.select_scopes:
                for pred in self.preds(sc):
                    single = pred.op == "=" or (pred.op == "in" and len(pred.others) == 1)
                    if not single:
                        continue
                    origin = self.resolve(pred.col, sc)
                    if origin is None:
                        continue
                    for step in origin.steps:
                        pins.setdefault((step.scope_key, step.alias), set()).add(step.column)
            self._pins = pins
        return self._pins.get((_key(scope), alias), set())

    # --- связи между источниками -----------------------------------------------------

    def edges(self, scope: Scope) -> dict[tuple[str, str], dict[str, set[str]]]:
        """Равенства колонок разных источников: (a, b) -> {a: колонки, b: колонки}."""
        key = _key(scope)
        if key in self._edges:
            return self._edges[key]
        result: dict[tuple[str, str], dict[str, set[str]]] = {}
        sel = scope.expression
        if not isinstance(sel, exp.Select):
            self._edges[key] = result
            return result

        def add(a: Origin, b: Origin) -> None:
            sa, sb = a.steps[0], b.steps[0]
            if sa.scope_key != key or sb.scope_key != key or sa.alias == sb.alias:
                return
            pair = tuple(sorted((sa.alias, sb.alias)))
            entry = result.setdefault(pair, {pair[0]: set(), pair[1]: set()})  # type: ignore[arg-type]
            entry[sa.alias].add(sa.column)
            entry[sb.alias].add(sb.column)

        nodes: list[exp.Expression] = []
        where = sel.args.get("where")
        nodes.extend(conjuncts(where.this if where else None))
        order = list(self.sources(scope))
        for join in sel.args.get("joins") or []:
            nodes.extend(conjuncts(join.args.get("on")))
            using = join.args.get("using")
            if using:
                joined = join.alias_or_name.lower()
                for ident in using:
                    cname = ident.name.lower()
                    other = next(
                        (
                            a
                            for a in order
                            if a != joined
                            and (cols := self.source_columns(scope, a)) is not None
                            and cname in cols
                        ),
                        None,
                    )
                    if other is not None and joined in self.sources(scope):
                        add(
                            Origin((Step(scope, key, other, cname),), None, None),
                            Origin((Step(scope, key, joined, cname),), None, None),
                        )
        for node in nodes:
            if not isinstance(node, exp.EQ):
                continue
            lc, _ = unwrap_column(node.left)
            rc, _ = unwrap_column(node.right)
            if lc is None or rc is None:
                continue
            lo, ro = self.resolve(lc, scope), self.resolve(rc, scope)
            if lo and ro:
                add(lo, ro)
        self._edges[key] = result
        return result

    def neighbours(self, scope: Scope, alias: str) -> dict[str, dict[str, set[str]]]:
        out: dict[str, dict[str, set[str]]] = {}
        for (a, b), entry in self.edges(scope).items():
            if alias == a:
                out[b] = entry
            elif alias == b:
                out[a] = entry
        return out

    # --- уникальность ----------------------------------------------------------------

    def keys_of(self, table: str) -> list[KeyFact]:
        return self.kn.keys(table)

    def unique_by(self, scope: Scope, alias: str, cols: set[str]) -> Uniq:
        node, source = self.sources(scope)[alias]
        if not isinstance(source, Scope):
            table = self.physical_name(node)
            if table is None:
                return Uniq(None, note="not_table")
            eff = cols | self.pins(scope, alias)
            res = self._table_unique(table, eff)
            if res.state is not True:
                from analyst.checks.temporal import period_unique  # лениво: temporal импортирует model

                verdict = period_unique(self, scope, alias, table, eff)
                if verdict is not None:
                    if verdict.state is True:
                        return Uniq(True, tuple(verdict.facts), table, "period_point")
                    return Uniq(verdict.state, tuple(verdict.facts), table, verdict.note)
            return res
        inner = source
        if inner.is_set_operation or not isinstance(inner.expression, exp.Select):
            return Uniq(None, note="union")
        sel = inner.expression
        eff = cols | self.pins(scope, alias)  # колонки свёртки, закреплённые константой в условии соединения, ключ тоже покрывают
        if sel.args.get("distinct") and not sel.args.get("group"):
            outputs = {p.alias_or_name.lower() for p in sel.expressions}
            return Uniq(outputs <= eff, note="distinct")
        if sel.args.get("group"):
            group_names = self._group_output_names(inner)
            if group_names is None:
                return Uniq(None, note="group_unmapped")
            return Uniq(group_names <= eff, note="group_by")
        one = self._one_per_partition(inner)
        if one is not None:
            return Uniq(one <= eff, note="one_per_partition")
        if self.is_collapsing(inner):
            return Uniq(True, note="single_row")
        if len(self.sources(inner)) != 1 or sel.args.get("joins"):
            return Uniq(None, note="join_inside")
        mapped: set[str] = set()
        leaf_scope: Scope | None = None
        leaf_alias = ""
        for col in cols:
            origin = self.resolve_in(scope, alias, col)
            if origin.table is None or len(origin.steps) < 2:
                continue
            mapped.add(origin.leaf.column)
            leaf_scope, leaf_alias = origin.leaf.scope, origin.leaf.alias
        if leaf_scope is None:
            # колонки соединения не вернулись к таблице — но закреплённые внутри могут покрыть ключ
            only_alias = next(iter(self.sources(inner)))
            return self.unique_by(inner, only_alias, set())
        return self.unique_by(leaf_scope, leaf_alias, mapped)

    def _one_per_partition(self, scope: Scope) -> set[str] | None:
        """Колонки, по которым подзапрос оставляет ровно одну строку: `DISTINCT ON (…)`, `QUALIFY row_number() … = 1`, отбор `rn = 1`
        над подзапросом с `row_number() OVER (PARTITION BY …) AS rn`. None — не такой подзапрос."""
        sel = scope.expression
        if not isinstance(sel, exp.Select):
            return None
        distinct = sel.args.get("distinct")
        if distinct is not None and distinct.args.get("on") is not None:
            return {e.name.lower() for e in distinct.args["on"] if isinstance(e, exp.Column)} or None
        qualify = sel.args.get("qualify")
        if qualify is not None:
            parts = conjuncts(qualify.this)
            if len(parts) == 1:
                return self._single_row_condition(parts[0], None)
            return None
        where = sel.args.get("where")
        srcs = self.sources(scope)
        if where is None or len(srcs) != 1 or sel.args.get("joins"):
            return None
        _alias, (_node, inner_scope) = next(iter(srcs.items()))
        if not isinstance(inner_scope, Scope) or not isinstance(inner_scope.expression, exp.Select):
            return None
        parts = conjuncts(where.this)
        if len(parts) != 1:
            return None
        return self._single_row_condition(parts[0], inner_scope.expression)

    @staticmethod
    def _single_row_condition(node: exp.Expression, inner: exp.Select | None) -> set[str] | None:
        """`row_number() OVER (PARTITION BY p) = 1` (прямо или через `rn`, определённый в `inner`): колонки разбиения."""
        left, right = getattr(node, "left", None), getattr(node, "right", None)
        if not isinstance(right, exp.Literal) or right.is_string:
            return None
        try:
            value = int(right.this)
        except ValueError:
            return None
        if not ((isinstance(node, exp.EQ) and value == 1) or (isinstance(node, exp.LTE) and value == 1) or (isinstance(node, exp.LT) and value == 2)):
            return None
        win = left if isinstance(left, exp.Window) else None
        if win is None and isinstance(left, exp.Column) and inner is not None:
            for p in inner.expressions:
                if isinstance(p, exp.Alias) and p.alias.lower() == left.name.lower() and isinstance(p.this, exp.Window):
                    win = p.this
        if win is None or not isinstance(win.this, exp.RowNumber):
            return None
        part = win.args.get("partition_by") or []
        if not part or not all(isinstance(e, exp.Column) for e in part):
            return None
        return {e.name.lower() for e in part}

    def _group_output_names(self, scope: Scope) -> set[str] | None:
        sel = scope.expression
        assert isinstance(sel, exp.Select)
        group = sel.args["group"]
        projections = list(sel.expressions)
        names: set[str] = set()
        for g in group.expressions:
            target: exp.Expression | None = g
            if isinstance(g, exp.Literal) and not g.is_string:
                idx = int(g.this) - 1
                if not 0 <= idx < len(projections):
                    return None
                names.add(projections[idx].alias_or_name.lower())
                continue
            gcol, _ = unwrap_column(target)
            if gcol is None or g is not gcol:
                return None
            matched = None
            for proj in projections:
                inner = proj.this if isinstance(proj, exp.Alias) else proj
                if isinstance(inner, exp.Column) and inner.name.lower() == gcol.name.lower():
                    matched = proj.alias_or_name.lower()
                    break
            if matched is None:
                for proj in projections:
                    if proj.alias_or_name.lower() == gcol.name.lower():
                        matched = proj.alias_or_name.lower()
                        break
            if matched is None:
                return None
            names.add(matched)
        return names

    def _table_unique(self, table: str, cols: set[str]) -> Uniq:
        keys = self.keys_of(table)
        for key in keys:
            if key.columns <= cols:
                return Uniq(True, (key.fact.id,), table)
        # связь «много к одному» к этой таблице тоже говорит об уникальности её колонок
        relations = self.kn.relations_to(table)
        for rel in relations:
            to_cols = {str(c).lower() for c in (rel.data.get("to_columns") or [])}
            rtype = str(rel.data.get("type", "")).lower()
            if to_cols and to_cols <= cols and rtype in ("many_to_one", "one_to_one"):
                return Uniq(True, (rel.id,), table)
        if keys:
            return Uniq(False, tuple(k.fact.id for k in keys), table, "key_wider")
        for rel in relations:
            to_cols = {str(c).lower() for c in (rel.data.get("to_columns") or [])}
            rtype = str(rel.data.get("type", "")).lower()
            if to_cols and to_cols <= cols and rtype in ("one_to_many", "many_to_many"):
                return Uniq(False, (rel.id,), table, "one_to_many")
        return Uniq(None, (), table, "no_key")
