"""ShapeClassifier: можно ли показать результат модели на уровне 2 (ТЗ 3.8, «итоги»).

Это граница утечки данных. Правило: **перечисляется разрешённое**, а не опасное. `AGGREGATE` ставится, только когда
запрос целиком укладывается в узкую грамматику и данные доказали размеры групп. Всё остальное, любой сбой и любое
сомнение — `ROWS`.

Грамматика
- Аргумент `SUM`/`AVG`: колонки-меры (числовые, не ключи и не идентификаторы), числовые литералы, `+ - *`, деление
  только на ненулевой литерал и не у целых, `COALESCE(выражение, литерал)`, `CASE` по тем же правилам, приведение к
  числовому типу. Функций нет. Не больше трёх ссылок на колонки. `DISTINCT` запрещён.
- `COUNT`: `*` или колонка, `COUNT(DISTINCT колонка)`. `MIN`/`MAX` — только над колонкой типа «дата».
  Другие агрегаты (`array_agg`, `string_agg`, `bool_or`, процентили, оконные) — строки.
- Вывод, `HAVING`, `ORDER BY`: разрезы из `GROUP BY`, агрегаты, литералы, арифметика и сравнения над ними, `CASE`, из
  функций только `round`, `abs`, `floor`, `ceil`, `coalesce`, `nullif`, `date_trunc`, `extract`, `to_char`, `lower`,
  `upper`, `trim`. Скалярный подзапрос — только такой же итог без группировки (проверяется отдельно).
- Разрез (`GROUP BY`): колонки, литералы, сравнения, арифметика и те же функции. Подзапросов нет.
- Никаких `WITH`, `DISTINCT`, `UNION`, подзапросов в `FROM`, окон, `ROLLUP`.

Данные (запросом проверки, ответ — два числа)
- В каждой группе не меньше 5 различных ключей **каждой таблицы запроса, похожей на учёт событий** (есть колонка
  даты и числовая колонка-мера; справочник без мер не требуется; тип неясен — требуется). Если таких таблиц нет —
  ключа первой таблицы. Нет ключа в знаниях — строки. Группа — после тех же отборов, соединений и `HAVING`.
- Для каждого `FILTER` и `CASE`: записей, где условие истинно, и где ложно или неопределено, — 0 или не меньше 5.
- Для каждого агрегата — записей с **ненулевым вкладом** (`аргумент IS NOT NULL AND аргумент <> 0`; для `COUNT(колонка)`
  — непустых) 0 или не меньше 5. Это второй рубеж, не зависящий от грамматики.
- Условие 4 ТЗ (скрытые колонки): на этапе 0 их нет, не проверяется.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.data_checks import Budget, expand_group, run_probe
from analyst.checks.know import KnowledgeIndex
from analyst.checks.model import (
    Model,
    ParseFailure,
    conjuncts_nnf,
    parse_sql,
    restore_params,
    unwrap_column,
    walk_level,
)
from analyst.contracts import CheckRequest, Executor, FactKind, FactStatus, Knowledge, Query, Shape
from analyst.text import M

MIN_GROUP = 5
_DIALECT = "postgres"
_NUMERIC_TYPE = re.compile(
    r"\b(int|integer|smallint|bigint|int2|int4|int8|serial|bigserial)\b|numeric|decimal|float|double|real|money",
    re.IGNORECASE,
)
_NONINTEGER_TYPE = re.compile(r"numeric|decimal|float|double|real|money", re.IGNORECASE)
_ID_NAME = re.compile(r"(^id$)|(_id$)|(^id_)|(_sk$)|(_bk$)|(_fk$)|uuid|guid", re.IGNORECASE)
YEAR_NAME = re.compile(r"(^|_)(year|yr|god|год)($|_)|^год", re.I)  # номер года — подпись, а не величина
_REFERENCE_ROLES = {"справочник", "reference", "dimension", "dim", "lookup"}
_FUNC_NAMES = {
    "date_trunc", "date_part", "to_char", "round", "lower", "upper", "trim", "coalesce", "nullif",
    "abs", "floor", "ceil", "ceiling", "extract",
}
_ALLOWED_FUNCS = (
    exp.Round, exp.Abs, exp.Floor, exp.Ceil, exp.Coalesce, exp.Nullif, exp.TimestampTrunc, exp.DateTrunc,
    exp.Extract, exp.TimeToStr, exp.Lower, exp.Upper, exp.Trim,
)
_COMPARE = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE)
_ARITH = (exp.Add, exp.Sub, exp.Mul, exp.Div)
_MAX_MEASURE_REFS = 3
_MULTIPLIER_NAME = re.compile(r"rate|курс|коэф|coef|factor|multipl|fx|conversion|koef", re.IGNORECASE)
_SMALL_DICTIONARY_ROWS = 20
_TRUSTED = (FactStatus.VERIFIED, FactStatus.CONFIRMED)
_SAFE_FUNCS = (
    *_ALLOWED_FUNCS, exp.Case, exp.If, exp.Cast, exp.TryCast, exp.CurrentDate, exp.Length, exp.Substring,
    exp.And, exp.Or, exp.Not, exp.Exists,
)
_SAFE_AGGS = (exp.Sum, exp.Count, exp.Avg, exp.Min, exp.Max)
_MODEL_TEXT = {
    "form": "shape_model_form",
    "size": "shape_model_size",
    "check": "shape_model_check",
    "parse": "shape_model_parse",
}


@dataclass
class ShapeVerdict:
    """`reason` — полный текст для человека и журнала; `model_reason` — короткий общий для модели:
    в нём нет имён таблиц и колонок, знаний и значений."""

    shape: Shape
    reason: Any  # сообщение каталога текстов с тегом вида в начале
    kind: str = "form"
    fail: str = ""  # при kind="check": connection, timeout, budget, denied, sql, no_probe, internal

    def __post_init__(self) -> None:
        # Тег в начале полного текста: журнал хранит именно его, замер считает виды причин по тегу.
        tag = f"check/{self.fail}" if self.kind == "check" and self.fail else self.kind
        if self.kind != "ok" and not self.reason.startswith("["):
            self.reason = M("shape_tagged", tag=tag, text=self.reason)

    @property
    def model_reason(self) -> str:
        key = _MODEL_TEXT.get(self.kind)
        return M(key) if key else ""


@dataclass
class _Plan:
    sel: exp.Select
    scope: Scope
    required: list[tuple[str, str, list[str]]]  # (алиас, таблица, колонки ключа)
    group: list[exp.Expression]
    conditions: list[exp.Expression] = field(default_factory=list)  # две стороны
    contributions: list[exp.Expression] = field(default_factory=list)  # булевы: вклад не нулевой
    subplans: list[_Plan] = field(default_factory=list)
    need: set[str] = field(default_factory=set)  # алиасы таблиц, чья значимая колонка стоит в агрегате, разрезе, HAVING
    multipliers: list[tuple[str, str]] = field(default_factory=list)  # (алиас, таблица): множитель из справочника
    flatten: list[dict[str, Any]] = field(default_factory=list)  # подзапросы в WHERE/ON, чьи меры должны считаться


class _Reject(Exception):
    """Отказ показывать результат как итоги; первый аргумент — сообщение каталога текстов."""

    @property
    def message(self) -> Any:
        return self.args[0]


def _norm(node: exp.Expression) -> str:
    return node.sql(dialect=_DIALECT).lower()


def _is_num_literal(node: exp.Expression) -> bool:
    return isinstance(node, exp.Literal) and not node.is_string


def _unparen(node: exp.Expression) -> exp.Expression:
    while isinstance(node, exp.Paren):
        node = node.this
    return node


class _Builder:
    def __init__(self, m: Model, kn: KnowledgeIndex) -> None:
        self.m = m
        self.kn = kn
        self.ids = self._identifier_columns()

    # --- справочные признаки -------------------------------------------------------------

    def _identifier_columns(self) -> set[tuple[str, str]]:
        ids: set[tuple[str, str]] = set()
        for table in self.kn.tables:
            for fact in self.kn.facts(table):
                if fact.kind in (FactKind.KEY, FactKind.GRAIN):
                    for c in fact.data.get("columns") or []:
                        ids.add((table, str(c).lower()))
                elif fact.kind is FactKind.RELATION:
                    for c in fact.data.get("from") or []:
                        ids.add((table, str(c).lower()))
                    target = str(fact.data.get("to", "")).lower()
                    for c in fact.data.get("to_columns") or []:
                        ids.add((target, str(c).lower()))
        return ids

    def keys(self, table: str):
        """Ключи, на которые можно опираться: только проверенные данными или подтверждённые человеком."""
        return [k for k in self.m.keys_of(table) if k.fact.status in _TRUSTED]

    def is_identifier(self, table: str, column: str) -> bool:
        return (table, column) in self.ids or bool(_ID_NAME.search(column))

    def is_code(self, table: str, column: str) -> bool:
        """Код (вид, состояние, группа): smallint или колонка с фактом «код» — это разрез, а не мера."""
        if re.search(r"\b(smallint|int2)\b", self.kn.column_type(table, column), re.IGNORECASE):
            return True
        return any(
            str(f.data.get("column", "")).lower() == column for f in self.kn.facts(table, FactKind.CODE)
        )

    def is_measure(self, table: str, column: str) -> bool:
        ctype = self.kn.column_type(table, column)
        return (
            bool(_NUMERIC_TYPE.search(ctype))
            and not self.is_identifier(table, column)
            and not self.is_code(table, column)
        )

    def event_like(self, table: str) -> bool:
        for fact in self.kn.facts(table, FactKind.TABLE):
            role = str(fact.data.get("role", "")).lower()
            if role:
                return role not in _REFERENCE_ROLES
        cols = self.kn.columns.get(table)
        if not cols:
            return True  # тип неясен — требуем
        has_date = any(re.search(r"date|time", c.type, re.IGNORECASE) for c in cols.values())
        has_measure = any(self.is_measure(table, name) for name in cols)
        return has_date and has_measure

    # --- колонки -------------------------------------------------------------------------

    def column_info(self, col: exp.Column, scope: Scope) -> tuple[str, str]:
        if isinstance(col.this, exp.Star):
            raise _Reject(M("rj_star"))
        origin = self.m.resolve(col, scope)
        if origin is None or origin.table is None or origin.column is None:
            raise _Reject(M("rj_unbound", col=col.sql()))
        return origin.table, origin.column

    # --- аргумент SUM/AVG -----------------------------------------------------------------

    def need_alias(self, col: exp.Column, scope: Scope) -> str:
        origin = self.m.resolve(col, scope)
        if origin is None or origin.table is None:
            raise _Reject(M("rj_unbound", col=col.sql()))
        return origin.steps[0].alias

    def arith(self, node: exp.Expression, scope: Scope, refs: list[int], multiplier_ok: bool = False) -> bool:
        """Проверяет выражение-меру. Возвращает, есть ли в нём нецелое (для деления)."""
        node = _unparen(node)
        if isinstance(node, exp.Column):
            table, column = self.column_info(node, scope)
            if not self.is_measure(table, column):
                raise _Reject(M("rj_not_measure", table=table, column=column))
            alias = self.need_alias(node, scope)
            if multiplier_ok and _MULTIPLIER_NAME.search(column) and not self.event_like(table):
                self._current.multipliers.append((alias, table))
            else:
                self._current.need.add(alias)
            refs[0] += 1
            if refs[0] > _MAX_MEASURE_REFS:
                raise _Reject(M("rj_many_cols"))
            return bool(_NONINTEGER_TYPE.search(self.kn.column_type(table, column)))
        if _is_num_literal(node):
            return "." in node.this
        if isinstance(node, exp.Neg):
            return self.arith(node.this, scope, refs)
        if isinstance(node, exp.Mul):
            a = self.arith(node.left, scope, refs, multiplier_ok=True)
            b = self.arith(node.right, scope, refs, multiplier_ok=True)
            return a or b
        if isinstance(node, (exp.Add, exp.Sub)):
            a = self.arith(node.left, scope, refs)
            b = self.arith(node.right, scope, refs)
            return a or b
        if isinstance(node, exp.Div):
            right = _unparen(node.right)
            if not _is_num_literal(right) or float(right.this) == 0:
                raise _Reject(M("rj_div"))
            left_nonint = self.arith(node.left, scope, refs)
            if "." not in right.this and not left_nonint:
                raise _Reject(M("rj_intdiv"))
            return True
        if isinstance(node, (exp.Cast, exp.TryCast)):
            if not re.search(r"decimal|numeric|float|double|real", node.args["to"].sql(dialect=_DIALECT), re.I):
                raise _Reject(M("rj_cast"))
            return self.arith(node.this, scope, refs) or True
        if isinstance(node, exp.Coalesce):
            others = node.expressions
            if len(others) != 1 or not _is_num_literal(_unparen(others[0])):
                raise _Reject(M("rj_coalesce"))
            return self.arith(node.this, scope, refs)
        if isinstance(node, exp.Case):
            return self.case_value(node, scope, refs)
        raise _Reject(M("rj_node_arg", node=type(node).__name__))

    def case_value(self, node: exp.Case, scope: Scope, refs: list[int]) -> bool:
        operand = node.args.get("this")
        nonint = False
        plan_conditions = self._current.conditions
        for branch in node.args.get("ifs") or []:
            cond = branch.this
            if operand is not None:  # CASE x WHEN v THEN … — то же, что WHEN x = v
                cond = exp.EQ(this=operand.copy(), expression=branch.this.copy())
            self.condition(cond, scope)
            plan_conditions.append(cond)
            nonint |= self._branch_value(branch.args["true"], scope, refs)
        default = node.args.get("default")
        if default is not None:
            nonint |= self._branch_value(default, scope, refs)
        return nonint

    def _branch_value(self, node: exp.Expression, scope: Scope, refs: list[int]) -> bool:
        node = _unparen(node)
        if isinstance(node, exp.Null):
            return False
        return self.arith(node, scope, refs)

    def condition(self, node: exp.Expression, scope: Scope) -> None:
        """Условие FILTER/CASE: сравнения колонок с литералами, IN, BETWEEN, IS NULL, AND/OR/NOT."""
        node = _unparen(node)
        if isinstance(node, (exp.And, exp.Or)):
            self.condition(node.left, scope)
            self.condition(node.right, scope)
            return
        if isinstance(node, exp.Not):
            self.condition(node.this, scope)
            return
        if isinstance(node, _COMPARE):
            self.cond_operand(node.left, scope)
            self.cond_operand(node.right, scope)
            return
        if isinstance(node, exp.Between):
            for part in (node.this, node.args["low"], node.args["high"]):
                self.cond_operand(part, scope)
            return
        if isinstance(node, exp.In):
            if node.args.get("query") is not None:
                raise _Reject(M("rj_sub_in_agg"))
            self.cond_operand(node.this, scope)
            for v in node.expressions:
                self.cond_operand(v, scope)
            return
        if isinstance(node, exp.Is):
            self.cond_operand(node.this, scope)
            return
        if isinstance(node, (exp.Like, exp.ILike)):
            self.cond_operand(node.this, scope)
            self.cond_operand(node.expression, scope)
            return
        raise _Reject(M("rj_cond_in_agg", node=type(node).__name__))

    def cond_operand(self, node: exp.Expression, scope: Scope) -> None:
        node = _unparen(node)
        if isinstance(node, exp.Column):
            table, column = self.column_info(node, scope)
            if self.is_measure(table, column):
                self._current.need.add(self.need_alias(node, scope))
            return
        if isinstance(node, (exp.Literal, exp.Null, exp.Boolean)):
            return
        if isinstance(node, (exp.Cast, exp.TryCast)):
            self.cond_operand(node.this, scope)
            return
        if isinstance(node, exp.Neg):
            self.cond_operand(node.this, scope)
            return
        raise _Reject(M("rj_node_cond", node=type(node).__name__))

    # --- агрегаты --------------------------------------------------------------------------

    def aggregate(self, node: exp.Expression, scope: Scope) -> None:
        plan = self._current
        if isinstance(node, exp.Filter):
            inner = node.this
            if not isinstance(inner, (exp.Sum, exp.Count, exp.Avg)):
                raise _Reject(M("rj_filter"))
            cond = node.args["expression"].this
            self.condition(cond, scope)
            plan.conditions.append(cond)
            self.aggregate(inner, scope)
            return
        if isinstance(node, (exp.Min, exp.Max)):
            arg = node.this
            if not isinstance(arg, exp.Column):
                raise _Reject(M("rj_minmax_col"))
            table, column = self.column_info(arg, scope)
            if not re.search(r"date|time", self.kn.column_type(table, column), re.I):
                raise _Reject(M("rj_minmax_date"))
            self._current.need.add(self.need_alias(arg, scope))
            return
        if isinstance(node, exp.Count):
            arg = node.this
            if isinstance(arg, exp.Star):
                return
            if isinstance(arg, exp.Distinct):
                if len(arg.expressions) != 1 or not isinstance(arg.expressions[0], exp.Column):
                    raise _Reject(M("rj_count_distinct"))
                col = arg.expressions[0]
            elif isinstance(arg, exp.Column):
                col = arg
            else:
                raise _Reject(M("rj_count_expr"))
            self.column_info(col, scope)
            plan.contributions.append(exp.Not(this=exp.Is(this=col.copy(), expression=exp.Null())))
            return
        if isinstance(node, (exp.Sum, exp.Avg)):
            arg = node.this
            if isinstance(arg, exp.Distinct):
                raise _Reject(M("rj_sum_distinct"))
            self.arith(arg, scope, [0])
            e = arg.copy()
            plan.contributions.append(
                exp.And(
                    this=exp.Not(this=exp.Is(this=e.copy(), expression=exp.Null())),
                    expression=exp.NEQ(this=e.copy(), expression=exp.Literal.number(0)),
                )
            )
            return
        raise _Reject(M("rj_agg", node=node.key))

    # --- вывод, HAVING, ORDER BY ----------------------------------------------------------

    def group_level(self, node: exp.Expression, scope: Scope, group_sql: set[str], group_cols: set[Any]) -> None:
        node = _unparen(node)
        if isinstance(node, exp.Alias):
            return self.group_level(node.this, scope, group_sql, group_cols)
        if isinstance(node, exp.Ordered):
            return self.group_level(node.this, scope, group_sql, group_cols)
        if isinstance(node, exp.Filter) or isinstance(node, exp.AggFunc):
            return self.aggregate(node, scope)
        if isinstance(node, (exp.Literal, exp.Null, exp.Boolean)):
            return None
        if _norm(node) in group_sql:
            return None
        if isinstance(node, exp.Column):
            if isinstance(node.this, exp.Star):
                raise _Reject(M("rj_star_out"))
            o = self.m.resolve(node, scope)
            if o is not None and (o.leaf_key, o.column or "") in group_cols:
                return None
            raise _Reject(M("rj_col_loose", node=node.name))
        if isinstance(node, exp.Subquery):
            return self.scalar_subquery(node)
        if isinstance(node, (exp.Window, exp.WithinGroup)):
            raise _Reject(M("rj_window"))
        if isinstance(node, exp.Anonymous):
            if node.name.lower() not in _FUNC_NAMES:
                raise _Reject(M("rj_func", node=node.name))
        elif isinstance(node, exp.Func) and not isinstance(
            node, (*_ALLOWED_FUNCS, exp.Case, exp.If, exp.Cast, exp.TryCast, exp.Not, exp.Neg, exp.And, exp.Or)
        ):
            raise _Reject(M("rj_func_type", node=type(node).__name__))
        allowed = (
            *_ARITH, *_COMPARE, exp.And, exp.Or, exp.Not, exp.Neg, exp.Case, exp.If, exp.Cast, exp.TryCast,
            exp.Is, exp.Between, exp.In, exp.Mod, exp.Anonymous, *_ALLOWED_FUNCS, exp.DataType, exp.Var,
            exp.Interval,
        )
        if not isinstance(node, allowed):
            raise _Reject(M("rj_node_out", node=type(node).__name__))
        if isinstance(node, exp.In) and node.args.get("query") is not None:
            raise _Reject(M("rj_sub_in"))
        for child in node.iter_expressions():
            self.group_level(child, scope, group_sql, group_cols)
        return None

    def dimension(self, node: exp.Expression, scope: Scope) -> None:
        node = _unparen(node)
        if isinstance(node, exp.Column):
            table, column = self.column_info(node, scope)
            if self.is_measure(table, column):  # числовая не-ключевая колонка в разрезе
                self._current.need.add(self.need_alias(node, scope))
            return
        if isinstance(node, (exp.Literal, exp.Null, exp.Boolean, exp.DataType, exp.Var, exp.Interval)):
            return
        if isinstance(node, exp.Anonymous):
            if node.name.lower() not in _FUNC_NAMES:
                raise _Reject(M("rj_func_group", node=node.name))
        elif not isinstance(
            node,
            (*_ARITH, *_COMPARE, *_ALLOWED_FUNCS, exp.And, exp.Or, exp.Not, exp.Neg, exp.Case, exp.If, exp.Cast,
             exp.TryCast, exp.Is, exp.Between, exp.In, exp.Mod),
        ):
            raise _Reject(M("rj_node_group", node=type(node).__name__))
        if isinstance(node, exp.In) and node.args.get("query") is not None:
            raise _Reject(M("rj_sub_group"))
        for child in node.iter_expressions():
            self.dimension(child, scope)

    # --- план -----------------------------------------------------------------------------

    def required_entry(self, alias: str, table: str) -> tuple[str, str, list[str]]:
        keys = sorted(self.keys(table), key=lambda k: (len(k.columns), sorted(k.columns)))
        if not keys:
            raise _Reject(M("rj_nokey", table=table))
        return alias, table, sorted(keys[0].columns)

    def check_functions(self, sel: exp.Expression) -> None:
        """Список разрешённых функций для всего запроса: в отборах, соединениях и подзапросах тоже.
        Непостоянные (`random`, `clock_timestamp`, `nextval`, `txid_*`) в список не входят."""
        for node in sel.walk():
            if isinstance(node, exp.TableSample):
                raise _Reject(M("rj_sample"))
            if not isinstance(node, exp.Func):
                continue
            if isinstance(node, exp.AggFunc):
                if not isinstance(node, _SAFE_AGGS):
                    raise _Reject(M("rj_agg", node=node.key))
            elif isinstance(node, exp.Anonymous):
                if node.name.lower() not in _FUNC_NAMES | {"length", "substring"}:
                    raise _Reject(M("rj_func", node=node.name))
            elif not isinstance(node, _SAFE_FUNCS):
                raise _Reject(M("rj_func_type", node=type(node).__name__))

    def scan_where_measures(self, sel: exp.Select, scope: Scope, plan: _Plan) -> None:
        """Мера любой таблицы в WHERE или ON (вне подзапросов) делает таблицу значимой."""
        parts: list[exp.Expression] = []
        where = sel.args.get("where")
        if where is not None:
            parts.append(where.this)
        for join in sel.args.get("joins") or []:
            if join.args.get("on") is not None:
                parts.append(join.args["on"])
        for part in parts:
            for node, _w in walk_level(part):
                if isinstance(node, exp.Column) and not isinstance(node.this, exp.Star):
                    table, column = self.column_info(node, scope)
                    if self.is_measure(table, column):
                        plan.need.add(self.need_alias(node, scope))

    @staticmethod
    def _where_selects(sel: exp.Select) -> list[exp.Select]:
        out = []
        for q in sel.find_all(exp.Select):
            if q is sel or q.parent_select is not sel:
                continue
            if q.find_ancestor(exp.Where, exp.Join) is None:
                continue
            out.append(q)
        return out

    def where_subqueries(self, sel: exp.Select, scope: Scope, plan: _Plan) -> None:
        """Подзапросы в WHERE и ON: коррелированный EXISTS, IN по ключу, сравнение с итогом. Прочее — отказ.
        Если в подзапросе стоит мера какой-то таблицы, эта таблица должна участвовать в каждой группе внешнего
        запроса не меньше чем 5 разными ключами: подзапрос «разворачивается» в соединение при подсчёте."""
        m = self.m
        for pos, q in enumerate(self._where_selects(sel)):
            if len(list(q.find_all(exp.Select))) > 1:
                raise _Reject(M("rj_sub_nested"))
            wrapper = q.parent
            subs = [s for s in m.scopes if s.expression is q]
            if isinstance(wrapper, exp.Exists):
                if not subs or not self._correlated(subs[0]):
                    raise _Reject(M("rj_exists"))
                node = wrapper
                extra = None
            elif isinstance(wrapper, exp.Subquery) and isinstance(wrapper.parent, exp.In):
                proj = q.expressions[0] if len(q.expressions) == 1 else None
                if (
                    not subs
                    or not isinstance(proj, exp.Column)
                    or q.args.get("limit")
                    or q.args.get("group")
                    or q.args.get("distinct")
                ):
                    raise _Reject(M("rj_in_onecol"))
                table, column = self.column_info(proj, subs[0])
                if not self.is_identifier(table, column):
                    raise _Reject(M("rj_in_notkey"))
                node = wrapper.parent
                extra = node.this
            elif isinstance(wrapper, exp.Subquery):
                self._current_parent = plan
                plan.subplans.append(self.build(q, depth=self._depth + 1, scalar=True))
                self._current = plan
                continue
            else:
                raise _Reject(M("rj_sub_shape"))
            self._register_flatten(q, subs[0], pos, node, extra, plan)

    def _register_flatten(
        self, q: exp.Select, sub: Scope, pos: int, node: exp.Expression, extra: exp.Expression | None, plan: _Plan
    ) -> None:
        m = self.m
        need_aliases: set[str] = set()
        for n, _w in walk_level(q):
            if isinstance(n, exp.Column) and not isinstance(n.this, exp.Star):
                o = m.resolve(n, sub)
                if o is not None and o.steps[0].scope_key == id(q) and o.table and o.column:
                    if self.is_measure(o.table, o.column):
                        need_aliases.add(o.steps[0].alias)
        if not need_aliases:
            return
        parent = node.parent
        while isinstance(parent, exp.Paren):
            parent = parent.parent
        if not isinstance(parent, (exp.And, exp.Where)) and not (
            isinstance(parent, exp.Join) or isinstance(node.parent, exp.Join)
        ):
            raise _Reject(M("rj_sub_notsimple"))
        srcs = m.sources(sub)
        for alias, (tnode, source) in srcs.items():
            if not isinstance(tnode, exp.Table) or isinstance(source, Scope):
                raise _Reject(M("rj_sub_notables"))
        rename = {alias: f"sq{pos}_{alias}" for alias in srcs}
        for n, _w in walk_level(q):
            if isinstance(n, exp.Column) and not isinstance(n.this, exp.Star):
                o = m.resolve(n, sub)
                if o is None:
                    raise _Reject(M("rj_sub_unbound"))
                alias = o.steps[0].alias
                n.meta["flat_alias"] = rename[alias] if o.steps[0].scope_key == id(q) else alias
        copy = q.copy()
        for n, _w in walk_level(copy):
            if isinstance(n, exp.Column) and "flat_alias" in n.meta:
                n.set("table", exp.to_identifier(n.meta["flat_alias"]))
        for tbl in [copy.args["from_"].this, *[j.this for j in copy.args.get("joins") or []]]:
            if isinstance(tbl, exp.Table):
                old = (tbl.alias or tbl.name).lower()
                tbl.set("alias", exp.TableAlias(this=exp.to_identifier(rename.get(old, old))))
        entries = []
        for alias in sorted(need_aliases):
            tnode, _ = srcs[alias]
            table = m.physical_name(tnode)
            if table is None:
                raise _Reject(M("rj_sub_table"))
            entries.append((rename[alias], table, self.required_entry(rename[alias], table)[2]))
        plan.flatten.append({"pos": pos, "kind": "in" if extra is not None else "exists", "sub": copy,
                             "extra": extra.copy() if extra is not None else None, "required": entries})

    def _correlated(self, sub: Scope) -> bool:
        """Связь настоящая, если условие сравнивает колонку внешней таблицы с колонкой внутренней."""
        sel = sub.expression
        if not isinstance(sel, exp.Select):
            return False
        nodes: list[exp.Expression] = []
        where = sel.args.get("where")
        if where is not None:
            nodes += [n for n, neg in conjuncts_nnf(where.this) if not neg]
        for join in sel.args.get("joins") or []:
            nodes += [n for n, neg in conjuncts_nnf(join.args.get("on")) if not neg]
        for n in nodes:
            if not isinstance(n, _COMPARE):
                continue
            lc, _ = unwrap_column(n.left)
            rc, _ = unwrap_column(n.right)
            if lc is None or rc is None:
                continue
            lo, ro = self.m.resolve(lc, sub), self.m.resolve(rc, sub)
            if lo is None or ro is None:
                continue
            inner_l = lo.steps[0].scope_key == id(sel)
            inner_r = ro.steps[0].scope_key == id(sel)
            if inner_l != inner_r:
                return True
        return False

    def scalar_subquery(self, node: exp.Subquery) -> None:
        sel = node.this
        if self._depth >= 1 or not isinstance(sel, exp.Select):
            raise _Reject(M("rj_sub_deep"))
        sub = self.build(sel, depth=self._depth + 1, scalar=True)
        self._current_parent.subplans.append(sub)

    def build(self, sel: exp.Select, depth: int = 0, scalar: bool = False) -> _Plan:
        m = self.m
        if sel.args.get("with_") or sel.args.get("distinct"):
            raise _Reject(M("rj_with"))
        if sel.find(exp.Window) or sel.find(exp.WithinGroup):
            raise _Reject(M("rj_window"))
        self.check_functions(sel)
        scopes = [s for s in m.scopes if s.expression is sel]
        if not scopes:
            raise _Reject(M("rj_structure"))
        scope = scopes[0]
        sources = m.sources(scope)
        if not sources:
            raise _Reject(M("rj_nofrom"))
        for alias, (node, source) in sources.items():
            if not isinstance(node, exp.Table) or not isinstance(node.this, exp.Identifier) or isinstance(source, Scope):
                raise _Reject(M("rj_source", alias=alias))
        group = _group_with_aliases(m, sel, scope)
        if group is None:
            raise _Reject(M("rj_group"))
        if scalar and (group or len(sel.expressions) != 1):
            raise _Reject(M("rj_sub_out"))

        plan = _Plan(sel, scope, [], group)
        prev_plan, prev_parent, prev_depth = getattr(self, "_current", None), getattr(self, "_current_parent", None), getattr(self, "_depth", 0)
        self._current = plan
        self._current_parent = plan
        self._depth = depth
        try:
            for g in group:
                self.dimension(g, scope)
            group_sql = {_norm(g) for g in group}
            group_cols: set[Any] = set()
            for g in group:
                if isinstance(g, exp.Column):
                    o = m.resolve(g, scope)
                    if o is None:
                        raise _Reject(M("rj_group_unbound"))
                    group_cols.add((o.leaf_key, o.column or ""))
            has_agg = False
            for proj in sel.expressions:
                self.group_level(proj, scope, group_sql, group_cols)
                has_agg = has_agg or any(isinstance(n, exp.AggFunc) for n, _w in walk_level(proj))
            if not has_agg:
                raise _Reject(M("rj_noagg"))
            having = sel.args.get("having")
            if having is not None:
                self.group_level(having.this, scope, group_sql, group_cols)
            self.scan_where_measures(sel, scope, plan)
            self.where_subqueries(sel, scope, plan)
            order = sel.args.get("order")
            if order is not None:
                aliases = {p.alias.lower() for p in sel.expressions if isinstance(p, exp.Alias)}
                for o in order.expressions:
                    inner = _unparen(o.this if isinstance(o, exp.Ordered) else o)
                    if isinstance(inner, exp.Column) and not inner.table and inner.name.lower() in aliases:
                        continue  # псевдоним вывода: само выражение уже проверено в списке выбора
                    self.group_level(o, scope, group_sql, group_cols)
        finally:
            self._current, self._current_parent, self._depth = prev_plan, prev_parent, prev_depth
        by_alias: dict[str, str] = {}
        for alias, (node, _source) in sources.items():
            table = m.physical_name(node)
            if table is None:
                raise _Reject(M("rj_table_undef", alias=alias))
            by_alias[alias] = table
        picked = [a for a, t in by_alias.items() if self.event_like(t) or a in plan.need]
        if not picked:
            picked = [next(iter(by_alias))]
        out: list[tuple[str, str, list[str]]] = []
        for alias in picked:
            table = by_alias[alias]
            keys = sorted(self.keys(table), key=lambda k: (len(k.columns), sorted(k.columns)))
            if not keys:
                raise _Reject(M("rj_nokey", table=table))
            out.append((alias, table, sorted(keys[0].columns)))
        for spec in plan.flatten:
            out.extend(spec["required"])
        plan.multipliers = [(a, t) for a, t in plan.multipliers if a in by_alias]
        plan.required = out
        return plan


def _group_with_aliases(m: Model, sel: exp.Select, scope: Scope) -> list[exp.Expression] | None:
    base = expand_group(sel)
    if base is None:
        return None
    aliases = {
        p.alias.lower(): p.this
        for p in sel.expressions
        if isinstance(p, exp.Alias) and not isinstance(p.this, exp.Column)
    }
    out: list[exp.Expression] = []
    for g in base:
        if isinstance(g, exp.Column) and not g.table and g.name.lower() in aliases:
            has_input = any(
                (cols := m.source_columns(scope, a)) is None or g.name.lower() in cols
                for a in m.sources(scope)
            )
            if not has_input:
                out.append(aliases[g.name.lower()].copy())
                continue
        out.append(g)
    return out


def _key_expr(alias: str, cols: list[str]) -> exp.Expression:
    parts = [exp.column(c, table=alias) for c in cols]
    return parts[0] if len(parts) == 1 else exp.Tuple(expressions=parts)


def _shown_groups(sel: exp.Select, projections: list[exp.Expression]) -> tuple[Any, int] | None:
    """ORDER BY + LIMIT агента: показаны только первые группы, размер считается именно у них. Без порядка или
    если порядок не переписывается (псевдоним внутри выражения) — None: считаются все группы."""
    limit, order = sel.args.get("limit"), sel.args.get("order")
    if limit is None or order is None:
        return None
    aliases = {p.alias.lower(): p.this for p in projections if isinstance(p, exp.Alias)}
    items: list[exp.Expression] = []
    for o in order.expressions:
        node = o.copy()
        target = node.this if isinstance(node, exp.Ordered) else node
        inner = target
        while isinstance(inner, exp.Paren):
            inner = inner.this
        replacement: exp.Expression | None = None
        if isinstance(inner, exp.Literal) and not inner.is_string:
            idx = int(inner.this) - 1
            if not 0 <= idx < len(projections):
                return None
            p = projections[idx]
            replacement = (p.this if isinstance(p, exp.Alias) else p).copy()
        elif isinstance(inner, exp.Column) and not inner.table and inner.name.lower() in aliases:
            replacement = aliases[inner.name.lower()].copy()
        elif any(
            isinstance(c, exp.Column) and not c.table and c.name.lower() in aliases and c.name.lower() != "" and False
            for c in inner.find_all(exp.Column)
        ):
            return None
        if replacement is not None:
            if isinstance(node, exp.Ordered):
                node.set("this", replacement)
            else:
                node = replacement
        items.append(node)
    count = limit.args.get("expression") or limit.args.get("count")
    offset = sel.args.get("offset")
    try:
        n = int(count.this) if isinstance(count, exp.Literal) and not count.is_string else None
        off = int(offset.expression.this) if offset is not None else 0
    except (ValueError, AttributeError):
        n = None
        off = 0
    if n is None:
        return None  # предел не число (параметр): считаются все группы
    return exp.Order(expressions=items), n + off


def _apply_flatten(inner: exp.Select, original: exp.Select, spec: dict[str, Any]) -> None:
    """Подзапрос EXISTS / IN из WHERE превращается в соединение: считаются ключи его таблиц на группу."""
    picks = _Builder._where_selects(inner)
    q = picks[spec["pos"]]
    sub: exp.Select = spec["sub"]
    wrapper = q.parent if isinstance(q.parent, exp.Exists) else q.parent.parent
    wrapper.replace(exp.true())
    inner.append("joins", exp.Join(this=sub.args["from_"].this.copy(), kind="CROSS"))
    for join in sub.args.get("joins") or []:
        inner.append("joins", join.copy())
    conds: list[exp.Expression] = []
    if sub.args.get("where") is not None:
        conds.append(sub.args["where"].this.copy())
    if spec["extra"] is not None:
        conds.append(exp.EQ(this=spec["extra"].copy(), expression=sub.expressions[0].copy()))
    for c in conds:
        inner.where(c, copy=False)


def _count_sql(plan: _Plan, minimum: int) -> str:
    def counted(key: exp.Expression, where: exp.Expression | None) -> exp.Expression:
        agg: exp.Expression = exp.Count(this=exp.Distinct(expressions=[key.copy()]))
        if where is not None:
            agg = exp.Filter(this=agg, expression=exp.Where(this=where))
        return agg

    exprs: list[exp.Expression] = []
    tests: list[str] = []
    for i, (alias, _table, cols) in enumerate(plan.required):
        exprs.append(exp.alias_(counted(_key_expr(alias, cols), None), f"n{i}"))
        tests.append(f"n{i} >= {minimum}")
    first = plan.required[0]
    key = _key_expr(first[0], first[2])
    for i, cond in enumerate(plan.conditions):
        safe = exp.Coalesce(this=cond.copy(), expressions=[exp.false()])
        exprs.append(exp.alias_(counted(key, safe), f"m{i}"))
        exprs.append(exp.alias_(counted(key, exp.Not(this=safe.copy())), f"r{i}"))
        tests.append(f"(m{i} = 0 OR m{i} >= {minimum})")
        tests.append(f"(r{i} = 0 OR r{i} >= {minimum})")
    for i, contrib in enumerate(plan.contributions):
        exprs.append(exp.alias_(counted(key, contrib.copy()), f"z{i}"))
        tests.append(f"(z{i} = 0 OR z{i} >= {minimum})")
    inner = plan.sel.copy()
    for name in ("order", "limit", "offset", "distinct", "qualify", "locks", "sample", "windows"):
        inner.set(name, None)
    projections = list(plan.sel.expressions)
    inner.set("expressions", exprs)
    if plan.group:
        inner.set("group", exp.Group(expressions=[g.copy() for g in plan.group]))
    shown = _shown_groups(plan.sel, projections)
    if shown is not None:
        inner.set("order", shown[0])
    for spec in plan.flatten:
        _apply_flatten(inner, plan.sel, spec)
    # Показаны первые N групп по порядку агента; при равных значениях порядка могли попасть любые из них,
    # поэтому проверяются все группы, которые вообще могли попасть в показ: FETCH FIRST N+OFFSET … WITH TIES.
    tail = f" FETCH FIRST {shown[1]} ROWS WITH TIES" if shown is not None else ""
    sql = (
        f"SELECT COUNT(*) AS g, MIN(CASE WHEN {' AND '.join(tests)} THEN 1 ELSE 0 END) AS ok "
        f"FROM ({inner.sql(dialect=_DIALECT)}{tail}) t"
    )
    return restore_params(sql)


def _all_plans(plan: _Plan) -> list[_Plan]:
    out = [plan]
    for sub in plan.subplans:
        out.extend(_all_plans(sub))
    return out


class SqlShapeClassifier:
    """Реализует протокол ShapeClassifier. Любое сомнение — `ROWS`."""

    def __init__(self, min_group: int = MIN_GROUP, seconds: float = 30.0) -> None:
        self._min = min_group
        self._seconds = seconds

    async def classify(self, query: Query, knowledge: Knowledge, probe: Executor) -> Shape:
        return (await self.explain(query, knowledge, probe)).shape

    async def explain(self, query: Query, knowledge: Knowledge, probe: Executor) -> ShapeVerdict:
        request = CheckRequest(query, knowledge, probe=probe, seconds=self._seconds)
        budget = Budget(self._seconds)
        try:
            kn = KnowledgeIndex(knowledge)
            model = Model(parse_sql(query.sql), kn)
            tree = model.tree
            if not isinstance(tree, exp.Select):
                return ShapeVerdict(Shape.ROWS, M("sh_union"))
            if model.unparsed:
                return ShapeVerdict(Shape.ROWS, M("sh_unparsed", list=list(model.unparsed)))
            builder = _Builder(model, kn)
            plan = builder.build(tree)
            plans = _all_plans(plan)
            for p in plans:
                for alias, table in p.multipliers:
                    # множитель из маленького справочника (курс, коэффициент) не требует 5 записей; большой — требует
                    res = await run_probe(request, f"SELECT COUNT(*) AS c FROM {table}", budget)
                    if not res.ok:
                        return ShapeVerdict(
                            Shape.ROWS, M("sh_dict_size", reason=res.reason), "check", res.kind
                        )
                    small = res.ok and res.row is not None and int(res.row.get("c") or 10**9) <= _SMALL_DICTIONARY_ROWS
                    if not small and all(r[0] != alias for r in p.required):
                        p.required.append(builder.required_entry(alias, table))
            sqls = [_count_sql(p, self._min) for p in plans]
        except ParseFailure as exc:
            return ShapeVerdict(Shape.ROWS, exc.message, "parse")
        except _Reject as exc:
            return ShapeVerdict(Shape.ROWS, exc.message, "form")
        except Exception as exc:  # noqa: BLE001 - сомнение — строки
            return ShapeVerdict(Shape.ROWS, M("parse_structure", kind=type(exc).__name__), "form")
        for sql in sqls:
            res = await run_probe(request, sql, budget)
            if not res.ok or res.row is None:
                return ShapeVerdict(Shape.ROWS, M("sh_groups_size", reason=res.reason), "check", res.kind)
            groups, ok = res.row.get("g"), res.row.get("ok")
            if not groups or int(groups) < 1:
                return ShapeVerdict(Shape.ROWS, M("sh_nogroup"), "size")
            if ok is None or int(ok) != 1:
                return ShapeVerdict(Shape.ROWS, M("sh_small", n=self._min), "size")
        return ShapeVerdict(Shape.AGGREGATE, M("sh_ok"), "ok")
