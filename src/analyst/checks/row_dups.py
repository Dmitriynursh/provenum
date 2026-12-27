"""Повторы строк целиком и «убирание повторов» (Ч-02): когда число завышено или занижено из-за повторов.

Виды находок:
- `raw`: SUM, COUNT, AVG, медиана и им подобные (в том числе оконные) считают по таблице, у которой в знаниях есть повторы строк
  (`duplicate_rows`), а повторы не убраны. Логика построена от СПИСКА ДОКАЗАННОГО: «повторы убраны» только в этих формах, всё прочее
  с повторами в таблице «не проверено» (или предупреждение, если неверность доказана самой формой):
  1. подзапрос или CTE `SELECT DISTINCT` (без ON) либо GROUP BY без агрегатов по набору колонок, покрывающему все колонки таблицы,
     её ключ из знаний или `key_after_dedup` (ключ после удаления повторов; в факте `duplicate_rows`, рядом
     `key_after_dedup_status`: `verified`; при `assumed` результат «не проверено» с причиной);
  2. `DISTINCT ON (набор)` с таким же набором;
  3. `row_number() OVER (PARTITION BY набор ...)` с таким же набором И отбор в запросе, который читает подзапрос (WHERE или QUALIFY,
     не под OR, без параметра), оставляет ровно одно значение: `= 1`, `<= 1`, `< 2`, `IN (1)`. `rank()` и `dense_rank()` повторы с
     одинаковым рангом не убирают и доказательством не являются; `row_number()` без такого отбора, с `<= 2` и подобным тоже.
  Остальные формы (окно по части колонок, INTERSECT и EXCEPT, отбор в другом уровне) доказательством не считаются.
- `subset`: подзапрос оставляет различные сочетания по части колонок без ключа записи (`SELECT DISTINCT month, amount`, `GROUP BY 1, 2`),
  а над ним считается сумма или среднее меры: разные записи с одинаковыми значениями склеены. Верно для любой таблицы.
- `distinct_measure`: `SUM(DISTINCT мера)`, `AVG(DISTINCT мера)`: то же внутри самого агрегата. `COUNT(DISTINCT колонка)` не трогаем.
- `overlap`: `UNION ALL` двух таблиц, которые в знаниях названы частями одного набора (`table_sibling`) и имеют `overlap_rows > 0`.

MIN и MAX повторами не меняются.
"""

from __future__ import annotations

from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.model import Model, walk_level
from analyst.knowledge import fields as F
from analyst.contracts import FactKind

_ROW_SENSITIVE = tuple(
    getattr(exp, n)
    for n in (
        "Sum", "Count", "Avg", "Median", "Quantile", "PercentileCont", "PercentileDisc", "Stddev", "StddevPop", "StddevSamp",
        "Variance", "VariancePop", "GroupConcat", "ArrayAgg", "ArrayConcatAgg", "JSONArrayAgg", "JSONObjectAgg", "ArrayUniqueAgg",
    )
    if hasattr(exp, n)
)
FIELD_SIBLING, FIELD_COPY_OF = F.SIBLING, F.COPY_OF  # поля факта таблицы: часть набора, копия (список имён общий с ядром: analyst.knowledge.fields)
_NUMERIC = ("int", "numeric", "decimal", "float", "double", "real", "money", "serial", "number")
_NONDETERMINISTIC = tuple(getattr(exp, n) for n in ("Window", "Rand", "Uuid", "Anonymous", "Subquery", "Select", "AggFunc") if hasattr(exp, n))


def _has_distinct(agg: exp.Expression) -> bool:
    inner = agg.this
    if isinstance(inner, exp.Order):
        inner = inner.this
    return isinstance(inner, exp.Distinct)


def _row_function(node: exp.Expression) -> bool:
    """Выражение считается из колонок самой строки: без оконных, случайных, неизвестных функций (nextval, gen_random_uuid,
    clock_timestamp), подзапросов и агрегатов."""
    return not any(isinstance(n, _NONDETERMINISTIC) for n in node.walk())


_RANKING = tuple(getattr(exp, n) for n in ("RowNumber", "Rank", "DenseRank") if hasattr(exp, n))


def label(agg: exp.Expression) -> str:
    return agg.sql(dialect="postgres")[:80]


def duplicate_fact(m: Model, table: str) -> Any:
    for fact in m.kn.facts(table, FactKind.TABLE):
        try:
            if int(fact.data.get(F.DUPLICATE_ROWS) or 0) > 0:
                return fact
        except (TypeError, ValueError):
            continue
    return None


def _all_columns(m: Model, table: str) -> set[str]:
    return set(m.kn.columns.get(table.lower(), {}))


def _is_measure(m: Model, table: str, column: str) -> bool | None:
    """Числовая колонка, не входящая в ключ. None — таблица незнакома, судить нечем."""
    if table.lower() not in m.kn.columns:
        return None
    keys = m.keys_of(table)
    key_cols = set().union(*(k.columns for k in keys)) if keys else set()
    if column.lower() in key_cols:
        return False
    ctype = m.kn.column_type(table, column).lower()
    return any(w in ctype for w in _NUMERIC)


def _base_tables(m: Model, scope: Scope) -> list[str]:
    out = []
    for _alias, (node, source) in m.sources(scope).items():
        if not isinstance(source, Scope) and isinstance(node, exp.Table):
            t = m.physical_name(node)
            if t:
                out.append(t)
    return out


def _branches(source: Scope) -> list[Scope]:
    return list(getattr(source, "set_operation_scopes", None) or getattr(source, "union_scopes", []) or [])


def _all_tables(m: Model, scope: Scope, seen: set[int] | None = None) -> list[str]:
    """Все настоящие таблицы под этим уровнем, на любой глубине."""
    seen = seen if seen is not None else set()
    if id(scope.expression) in seen:
        return []
    seen.add(id(scope.expression))
    out = _base_tables(m, scope) if isinstance(scope.expression, exp.Select) else []
    for _alias, (_node, source) in m.sources(scope).items():
        if isinstance(source, Scope):
            out += _all_tables(m, source, seen)
    for branch in _branches(scope):
        out += _all_tables(m, branch, seen)
    return out


def _cover(m: Model, table: str, names: set[str]) -> str:
    """"rows" — набор покрывает все колонки таблицы, "key" — её ключ или проверенный `key_after_dedup`, "assumed" — только
    предполагаемый `key_after_dedup`, "" — не покрывает. "*" в наборе: звёздочка над таблицей без описания колонок."""
    if "*" in names:
        return "rows"
    cols = _all_columns(m, table)
    if cols and cols <= names:
        return "rows"
    for k in m.keys_of(table):
        if k.columns <= names:
            return "key"
    fact = duplicate_fact(m, table)
    sets = (fact.data.get(F.KEY_AFTER_DEDUP) or []) if fact is not None else []
    if sets and isinstance(sets[0], str):
        sets = [sets]
    status = str(fact.data.get(F.KEY_AFTER_DEDUP_STATUS) or "assumed").lower() if fact is not None else ""
    for cols_set in sets:
        if {str(c).lower() for c in cols_set} <= names:
            return "key" if status == "verified" else "assumed"
    return ""


def _origin_name(m: Model, scope: Scope, col: exp.Expression) -> str:
    if not isinstance(col, exp.Column) or isinstance(col.this, exp.Star):
        return ""
    o = m.resolve(col, scope)
    return (o.column or col.name).lower() if o is not None and o.table else col.name.lower()


def _names_of(m: Model, scope: Scope, items: list[exp.Expression]) -> set[str]:
    return {_origin_name(m, scope, i.this if isinstance(i, exp.Alias) else i) for i in items}


def _star_names(m: Model, scope: Scope) -> set[str]:
    names: set[str] = set()
    for _alias, (node, source) in m.sources(scope).items():
        if isinstance(source, Scope):
            names |= _output_names(m, source)
        elif isinstance(node, exp.Table):
            t = m.physical_name(node)
            names |= _all_columns(m, t) if t and _all_columns(m, t) else {"*"}
    return names


def _output_names(m: Model, scope: Scope) -> set[str]:
    """Имена колонок вывода по происхождению (до переименований); "" — вычисляемое выражение, "*" — звёздочка без описания."""
    sel = scope.expression
    if not isinstance(sel, exp.Select):
        branches = _branches(scope)
        return _output_names(m, branches[0]) if branches else {"*"}
    names: set[str] = set()
    for p in sel.expressions:
        inner = p.this if isinstance(p, exp.Alias) else p
        if isinstance(inner, exp.Star) or (isinstance(inner, exp.Column) and isinstance(inner.this, exp.Star)):
            names |= _star_names(m, scope)
        else:
            names.add(_origin_name(m, scope, inner))
    return names


def _group_names(m: Model, scope: Scope) -> set[str]:
    sel = scope.expression
    names: set[str] = set()
    projections = list(sel.expressions)
    for g in sel.args["group"].expressions:
        if isinstance(g, exp.Literal) and not g.is_string:
            idx = int(g.this) - 1
            g = projections[idx] if 0 <= idx < len(projections) else g
            g = g.this if isinstance(g, exp.Alias) else g
        names.add(_origin_name(m, scope, g))
    return names


def _inside_window(node: exp.Expression, root: exp.Expression) -> bool:
    cur = node.parent
    while cur is not None and cur is not root:
        if isinstance(cur, exp.Window):
            return True
        cur = cur.parent
    return False


def describe(m: Model, scope: Scope) -> dict[str, Any]:
    """Что делает SELECT со строками. kind: aggregated | distinct | distinct_on | group | ranked | qualify | plain; `nd` — лишнее
    выражение вывода, не вычисляемое из колонок строки (окно, random(), неизвестная функция): каждая строка становится различной."""
    sel = scope.expression
    assert isinstance(sel, exp.Select)
    if any(isinstance(n, exp.AggFunc) and not _inside_window(n, sel) for p in sel.expressions for n, _w in walk_level(p)):
        return {"kind": "aggregated"}
    nd = False
    rankings = []
    hidden_rank = False
    for p in sel.expressions:
        inner = p.this if isinstance(p, exp.Alias) else p
        if isinstance(inner, exp.Window) and isinstance(inner.this, _RANKING):
            rankings.append((p.alias_or_name.lower(), inner))
        elif not isinstance(inner, (exp.Star, exp.Column)) and not _row_function(inner):
            nd = True
            hidden_rank = hidden_rank or any(isinstance(w, exp.Window) and isinstance(w.this, _RANKING) for w in inner.find_all(exp.Window))
    if sel.args.get("qualify") is not None:
        return {"kind": "qualify", "nd": nd, **_qualify_info(m, scope, sel)}
    distinct = sel.args.get("distinct")
    if distinct is not None and distinct.args.get("on") is None:
        return {"kind": "distinct", "nd": nd or bool(rankings), "names": _output_names(m, scope)}
    if distinct is not None:
        return {"kind": "distinct_on", "nd": nd, "names": _names_of(m, scope, list(distinct.args["on"]))}
    if sel.args.get("group"):
        return {"kind": "group", "nd": nd, "names": _group_names(m, scope)}
    if len(rankings) == 1 and not hidden_rank:
        alias, win = rankings[0]
        part = _names_of(m, scope, list(win.args.get("partition_by") or []))
        return {"kind": "ranked", "nd": nd, "alias": alias, "func": type(win.this).__name__, "names": part if part and "" not in part else set()}
    return {"kind": "plain", "nd": nd or bool(rankings), "hidden_rank": hidden_rank or len(rankings) > 1}


def _qualify_info(m: Model, scope: Scope, sel: exp.Select) -> dict[str, Any]:
    from analyst.checks.model import conjuncts

    parts = conjuncts(sel.args["qualify"].this)
    bad = {"one": False, "func": "", "names": set(), "understood": False}
    if len(parts) != 1:
        return bad
    node = parts[0]
    win = node.left if isinstance(getattr(node, "left", None), exp.Window) else None
    other = getattr(node, "right", None)
    if win is None or not isinstance(win.this, _RANKING) or not isinstance(other, exp.Literal) or other.is_string:
        return bad
    try:
        value = int(other.this)
    except ValueError:
        return bad
    one = (isinstance(node, exp.EQ) and value == 1) or (isinstance(node, exp.LTE) and value == 1) or (isinstance(node, exp.LT) and value == 2)
    part = _names_of(m, scope, list(win.args.get("partition_by") or []))
    return {"one": one, "func": type(win.this).__name__, "names": part if part and "" not in part else set(), "understood": True}


def _rank_filter(m: Model, consumer: Scope, alias: str, column: str) -> str:
    """Что отбор в запросе-читателе делает с номером: "one" (остаётся одно значение), "other" (отбор есть, не один),
    "none" (отбора нет), "unknown" (под OR, с параметром или в форме, которую не разбираем)."""
    from analyst.checks.model import param_name
    from analyst.checks.text_checks import _bound_value

    verdict = "none"
    for pred in m.preds(consumer):
        o = m.resolve(pred.col, consumer)
        if o is None or o.leaf.alias != alias or pred.col.name.lower() != column:
            continue
        if any(param_name(x) is not None for x in pred.others):
            return "unknown"
        if pred.op in ("=", "<=", "<", "in", "between") and _bound_value(pred) == 1:
            return "one"
        verdict = "other"
    for node, _outer in m.unrecognized(consumer):
        for c in node.find_all(exp.Column):
            o = m.resolve(c, consumer)
            if o is not None and o.leaf.alias == alias and c.name.lower() == column:
                return "unknown"
    return verdict


def _taint(evs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**e, "tainted": True} if e["kind"] == "raw" else e for e in evs]


def _dedupe(m: Model, evs: list[dict[str, Any]], names: set[str], how: str = "") -> list[dict[str, Any]]:
    """DISTINCT или GROUP BY по набору `names`: непомеченные строки таблиц становятся «убраны», «по части колонок» или «не доказано»."""
    out: list[dict[str, Any]] = []
    for e in evs:
        base_only = bool(names) and "" not in names and "*" not in names and names <= _all_columns(m, e["table"])
        if e["kind"] != "raw" or (e.get("tainted") and not base_only):
            out.append(e)  # помеченные строки (лишний номер, random) остаются различимыми, пока вывод их носит
            continue
        cover = _cover(m, e["table"], names)
        if cover in ("rows", "key"):
            out.append({"kind": "deduped", "table": e["table"], "by": "full_rows" if cover == "rows" else "full_key"})
        elif cover == "assumed":
            out.append({"kind": "unproven", "table": e["table"], "how": "assumed_key"})
        elif how:
            out.append({"kind": "unproven", "table": e["table"], "how": how})
        else:
            out.append({"kind": "subset", "table": e["table"], "cols": sorted(n for n in names if n and n != "*")})
    return out


def _unprove(evs: list[dict[str, Any]], how: str) -> list[dict[str, Any]]:
    return [{"kind": "unproven", "table": e["table"], "how": how} if e["kind"] == "raw" else e for e in evs]


def events(m: Model, scope: Scope, seen: set[int] | None = None, agg_level: bool = True) -> list[dict[str, Any]]:
    """События на пути строк к агрегату: raw (таблица как есть; tainted — строки уже различимы лишним выражением), deduped (повторы
    убраны полностью), subset, unproven, overlap."""
    seen = seen if seen is not None else set()
    if id(scope.expression) in seen:
        return []
    seen.add(id(scope.expression))
    out: list[dict[str, Any]] = []
    for alias, (node, source) in m.sources(scope).items():
        if isinstance(source, Scope):
            out += _source_events(m, source, seen, scope, alias, agg_level)
        elif isinstance(node, exp.Table):
            table = m.physical_name(node)
            if table:
                out.append({"kind": "raw", "table": table})
    return out


def _source_events(m: Model, source: Scope, seen: set[int], consumer: Scope, alias: str, agg_level: bool) -> list[dict[str, Any]]:
    expr = source.expression
    if isinstance(expr, exp.Select):
        d = describe(m, source)
        kind = d["kind"]
        if kind == "aggregated":
            return []
        inner = events(m, source, seen, False)
        if kind == "plain":
            if d["hidden_rank"]:
                return _unprove(inner, "ranking")  # номер внутри выражения (row_number() + 0): отбор по нему не доказан
            return _taint(inner) if d["nd"] else inner
        if kind == "distinct":
            return _taint(inner) if d["nd"] else _dedupe(m, inner, d["names"])
        if kind == "distinct_on":
            return _dedupe(m, inner, d["names"], "distinct_on")
        if kind == "group":
            return _dedupe(m, inner, d["names"])
        if kind == "qualify":
            return _qualify_events(m, inner, d)
        return _ranked_events(m, inner, consumer, alias, agg_level, d)
    if isinstance(expr, exp.SetOperation):
        branches = _branches(source)
        if isinstance(expr, exp.Union):
            out: list[dict[str, Any]] = []
            for branch in branches:
                evs = _source_events(m, branch, seen, consumer, alias, agg_level)
                if expr.args.get("distinct"):  # UNION: строки вывода различны, как у DISTINCT по колонкам ветви
                    evs = _dedupe(m, evs, _output_names(m, branch))
                out += evs
            out += _overlaps(m, branches, not expr.args.get("distinct"))
            return out
        out = []
        for branch in branches:
            out += _source_events(m, branch, seen, consumer, alias, agg_level)
        return _unprove(out, "set_operation")  # INTERSECT, EXCEPT: что останется, из текста не доказать
    return []


def _positional(evs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Отбор по номеру строки, не «один на запись»: повторы занимают места, и выбор зависит от них для любого агрегата."""
    return [{"kind": "rank_other", "table": e["table"]} for e in evs if e["kind"] in ("raw", "unproven", "subset")]


def _qualify_events(m: Model, inner: list[dict[str, Any]], d: dict[str, Any]) -> list[dict[str, Any]]:
    if not d["understood"]:
        return _unprove(inner, "qualify") + _positional(inner)
    if d["one"] and d["func"] == "RowNumber":
        return _dedupe(m, inner, d["names"], "qualify")
    return _taint(inner) + _positional(inner)  # rank() = 1 или отбор не «один»: повторы остаются


def _ranked_events(m: Model, inner: list[dict[str, Any]], consumer: Scope, alias: str, agg_level: bool, d: dict[str, Any]) -> list[dict[str, Any]]:
    verdict = _rank_filter(m, consumer, alias, d["alias"])
    row_number = d["func"] == "RowNumber"
    out: list[dict[str, Any]] = []
    for e in inner:
        if verdict in ("other", "unknown") or (verdict == "none" and not agg_level):
            out += _positional([e])  # номер может отбираться выше: выбор зависит от повторов
        if e["kind"] != "raw" or e.get("tainted"):
            out.append(e)
        elif row_number and verdict == "one":
            out += _dedupe(m, [e], d["names"], "ranking")
        elif agg_level and verdict != "unknown" and (not row_number or verdict in ("none", "other")):
            out.append({**e, "tainted": True})  # повторы не убраны: строки идут дальше как есть
        else:
            out.append({"kind": "unproven", "table": e["table"], "how": "ranking"})
    return out


def _links(m: Model, x: str, y: str, rejected: bool = False) -> list[tuple[str, Any]]:
    """Связи таблицы x с таблицей y из знаний: часть одного набора (`sibling`) или копия (`copy_of`) с числом совпавших строк
    `overlap_rows`. Таблицы называются полным именем «схема.таблица»; сравнение по имени без схемы тоже годится."""

    def bare(t: str) -> str:
        return t.lower().rsplit(".", 1)[-1]

    out: list[tuple[str, Any]] = []
    for fact in (m.kn.rejected(x, FactKind.TABLE) if rejected else m.kn.facts(x, FactKind.TABLE)):
        for field in (FIELD_SIBLING, FIELD_COPY_OF):
            other = fact.data.get(field)
            others = [other] if isinstance(other, str) else list(other or [])
            if bare(y) in {bare(str(o)) for o in others}:
                out.append((field, fact))
    return out


def _overlaps(m: Model, branches: list[Scope], union_all: bool) -> list[dict[str, Any]]:
    """Объединение таблиц, которые знания называют частями одного набора или копией, с одинаковыми строками (`overlap_rows`).
    Ответ человека `union_policy`: `distinct` (брать строки один раз) и без ответа: UNION ALL предупреждает; `all` (это разные записи):
    чисто с пометкой о решении; `no` (таблицы не складывать): предупреждает при любом объединении."""
    per_branch = [list(dict.fromkeys(_all_tables(m, b))) for b in branches]
    out: list[dict[str, Any]] = []
    for i, a in enumerate(per_branch):
        for b in per_branch[i + 1:]:
            for ta in a:
                for tb in b:
                    for x, y in ((ta, tb), (tb, ta)):
                        if union_all:
                            for _field, fact in _links(m, x, y, rejected=True):  # человек ответил «нет, это разные данные»
                                if int(fact.data.get(F.OVERLAP_ROWS) or 0) > 0:
                                    out.append({"kind": "overlap_different", "table": x, "other": y, "rows": int(fact.data[F.OVERLAP_ROWS]), "fact": fact.id})
                        for field, fact in _links(m, x, y):
                            policy = str(fact.data.get(F.UNION_POLICY) or "").lower()
                            try:
                                rows = int(fact.data.get(F.OVERLAP_ROWS) or 0)
                            except (TypeError, ValueError):
                                rows = 0
                            item = {"table": x, "other": y, "rows": rows, "fact": fact.id, "policy": policy, "link": field}
                            if policy == "no":
                                out.append({"kind": "overlap_no", **item})
                            elif rows > 0 and union_all and policy == "all":
                                out.append({"kind": "overlap_decided", **item})
                            elif rows > 0 and union_all:
                                out.append({"kind": "overlap", **item})
    return out


def _argument_columns(agg: exp.Expression) -> list[exp.Column]:
    return [c for c in agg.find_all(exp.Column) if not isinstance(c.this, exp.Star)]


def _measure_origins(m: Model, scope: Scope, agg: exp.Expression) -> list[tuple[str | None, str]]:
    """(таблица или None, колонка): колонки, из которых сложен аргумент агрегата. Через подзапрос таблица неизвестна (None):
    имя колонки берётся из выражения подзапроса и сопоставляется с таблицей события."""
    out: list[tuple[str | None, str]] = []
    for col in _argument_columns(agg):
        o = m.resolve(col, scope)
        if o is None:
            continue
        if o.table and o.column:
            out.append((o.table, o.column))
            continue
        last = o.leaf
        expr = m.projection_expr(last.scope, last.alias, last.column)
        if expr is not None:
            out += [(None, c.name) for c in expr.find_all(exp.Column) if not isinstance(c.this, exp.Star)]
        else:
            out.append((None, col.name))  # колонка из UNION и подобного: по имени
    return out


def find(m: Model) -> list[dict[str, Any]]:
    """Все находки по повторам: список словарей `{kind, aggregate, table, ...}`, kind: raw | answered | subset | subset_unknown |
    distinct_measure | unproven | decided | against_answer | overlap. Состояние по виду выбирает вызывающий."""
    found: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()

    def add(item: dict[str, Any]) -> None:
        key = (item["kind"], item["aggregate"], item["table"], str(item.get("cols") or item.get("how") or item.get("other") or ""))
        if key not in seen:
            seen.add(key)
            found.append(item)

    for scope in m.select_scopes:
        for agg, _win in walk_level(scope.expression):
            if isinstance(agg, exp.AggFunc):  # любой агрегат, и MIN, и COUNT(DISTINCT): отбор по номеру мог выбрать только повторы
                for ev in events(m, scope):
                    fact = duplicate_fact(m, ev["table"]) if ev["kind"] == "rank_other" else None
                    if fact is not None and str(fact.data.get(F.DUPLICATES_POLICY) or "").lower() != "count_all":
                        add({"kind": "unproven", "aggregate": label(agg), "table": ev["table"], "fact": fact.id, "how": "ranking",
                             "policy": "", "dup": int(fact.data[F.DUPLICATE_ROWS]), "rows": int(fact.data.get(F.ROWS) or 0)})
            if not isinstance(agg, _ROW_SENSITIVE):
                continue
            lab = label(agg)
            if _has_distinct(agg):
                if isinstance(agg, (exp.Sum, exp.Avg)):  # SUM/AVG(DISTINCT мера): одинаковые значения разных записей
                    for table, column in _measure_origins(m, scope, agg):
                        if table and _is_measure(m, table, column):
                            add({"kind": "distinct_measure", "aggregate": lab, "table": table, "column": column})
                continue
            measure_cols = _measure_origins(m, scope, agg) if isinstance(agg, (exp.Avg, exp.Sum)) else []
            for ev in events(m, scope):
                table = ev["table"]
                if ev["kind"] in ("overlap", "overlap_no", "overlap_decided", "overlap_different"):
                    add({**ev, "aggregate": lab})
                    continue
                fact = duplicate_fact(m, table)
                policy = str(fact.data.get(F.DUPLICATES_POLICY) or "").lower() if fact is not None else ""
                base = {"aggregate": lab, "table": table, "fact": fact.id if fact is not None else None, "policy": policy}
                if fact is not None:
                    base.update(dup=int(fact.data[F.DUPLICATE_ROWS]), rows=int(fact.data.get(F.ROWS) or 0))
                if ev["kind"] == "raw" and fact is not None:
                    add({**base, "kind": "decided" if policy == "count_all" else "answered" if policy == "count_once" else "raw"})
                elif ev["kind"] == "deduped" and fact is not None and ev["by"] == "full_rows" and policy == "count_all":
                    add({**base, "kind": "against_answer"})
                elif ev["kind"] == "unproven" and fact is not None and policy != "count_all":
                    add({**base, "kind": "unproven", "how": ev["how"]})
                elif ev["kind"] == "subset":
                    for t, c in measure_cols:
                        if t not in (None, table) or (t is None and _all_columns(m, table) and c.lower() not in _all_columns(m, table)):
                            continue
                        known = _is_measure(m, table, c)
                        if known is not False:
                            add({**base, "kind": "subset" if known else "subset_unknown", "cols": ev["cols"], "column": c})
                            break
    return found
