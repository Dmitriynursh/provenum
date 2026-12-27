"""Фильтры дашборда: условие на строки таблицы до группировки.

Условие добавляется к каждому чтению таблицы в запросе плитки и во всех шагах цепочки: чтение заменяется подзапросом
`(select колонки from таблица where условие) as псевдоним`. Так смысл запроса не меняется ни при каком соединении (внутреннее, левое,
правое, полное), ни в подзапросах, `with`, `union`, `exists` и `in`. Запрос переписывается только разбором sqlglot, значения человека идут
параметрами (`{{__flt…}}`), в текст они не попадают. Не уверены, что смысл сохранён, — запрос остаётся прежним, а плитка получает
`applied = false` и причину.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.scope import Scope, ScopeType, traverse_scope

from analyst.checks.model import PARAM_PREFIX, PARAM_RE, PARAM_SUFFIX, restore_params
from analyst.service.errors import ServiceError
from analyst.service.i18n import T
from analyst.text.svc_ru import FALSE_WORDS, TRUE_WORDS

PICK = "pick"
MAX_VALUES = 200
PREFIX = "__flt"
EXTRA_ARGS = {"sample", "pivots", "joins", "hint", "only", "version", "laterals", "when", "format", "ordinality", "partition", "with", "pattern", "changes", "rows_from", "indexed"}


@dataclass(frozen=True, slots=True)
class Cond:
    fid: str  # id фильтра или «pick»
    source: str
    table: str  # строчными: «схема.таблица» у базы, имя таблицы у файла
    column: str
    values: tuple[Any, ...]  # у «range» — (с, до): начало входит, конец нет
    label: str = ""
    op: str = "in"  # in — одно из значений; range — отрезок (дата с шагом из щелчка)


@dataclass(slots=True)
class Rewritten:
    sql: str
    params: dict[str, Any]  # имя -> значение (типизируется позже по колонке)
    hits: dict[str, int] = field(default_factory=dict)  # id фильтра -> сколько чтений таблицы условие получило
    problems: dict[str, str] = field(default_factory=dict)  # id фильтра -> ключ причины
    conds: dict[str, list[Cond]] = field(default_factory=dict)
    owners: dict[str, Cond] = field(default_factory=dict)  # имя параметра -> условие, которому он принадлежит
    optional: dict[str, Any] = field(default_factory=dict)  # id фильтра -> какие колонки результата зависят от «пустой» стороны соединения (Optional_)


# --- хранение ---------------------------------------------------------------------------------------------------------------


def _bad(why: str, **p: Any) -> ServiceError:
    return ServiceError("bad_request", T(why, **p))


def _cell_ok(v: Any) -> bool:
    if v is None or isinstance(v, bool | str | int):
        return True
    return isinstance(v, float) and v == v and v not in (float("inf"), float("-inf"))


def check_filters(root: Any, filters: Any) -> list[dict[str, Any]]:
    """Фильтры для записи в файл. Скрытую колонку выбрать нельзя: по значениям отбора по ней можно угадать скрытое."""
    if not isinstance(filters, list) or len(filters) > 30:
        raise _bad("s_flt_bad")
    hidden = hidden_columns(root)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for f in filters:
        if not isinstance(f, dict) or set(f) - {"id", "label", "targets", "values"}:
            raise _bad("s_flt_bad")
        fid, label = f.get("id"), f.get("label")
        if not isinstance(fid, str) or not fid.strip() or fid == PICK or fid in seen or not isinstance(label, str) or not label.strip() or len(label) > 80:
            raise _bad("s_flt_bad")
        seen.add(fid)
        targets = f.get("targets")
        if not isinstance(targets, list) or not targets or len(targets) > 20:
            raise _bad("s_flt_targets", label=label)
        keep = []
        for t in targets:
            if not isinstance(t, dict) or set(t) != {"source", "table", "column"} or not all(isinstance(t[k], str) and t[k] for k in t):
                raise _bad("s_flt_targets", label=label)
            if (t["source"].lower(), t["table"].lower(), t["column"].lower()) in hidden:
                raise _bad("s_flt_hidden", label=label)
            keep.append({"source": t["source"], "table": t["table"], "column": t["column"]})
        values = f.get("values")
        if not isinstance(values, list) or len(values) > MAX_VALUES:
            raise _bad("s_flt_values", label=label, n=MAX_VALUES)
        if not all(_cell_ok(v) for v in values):
            raise _bad("s_flt_values", label=label, n=MAX_VALUES)
        out.append({"id": fid.strip(), "label": label.strip(), "targets": keep, "values": list(values)})
    return out


def hidden_columns(root: Any) -> set[tuple[str, str, str]]:
    """(источник, таблица, колонка) строчными: скрытые человеком колонки базы и файлов."""
    from analyst.service import projects as pj
    from analyst.service import sources as sv

    out: set[tuple[str, str, str]] = set()
    for e in sv.entries(pj.load_doc(root)):
        for h in e.get("hidden") or ():
            parts = str(h).lower().rsplit(".", 1)
            if len(parts) != 2:
                continue
            table, col = parts
            if e.get("type") == "file":
                out.add(("local", table.removeprefix("main."), col))
            else:
                out.add((str(e["id"]).lower(), table, col))
    return out


def conds_of(dash: dict[str, Any], live_picks: list[Cond] | None = None) -> list[Cond]:
    """Действующие условия: фильтры с непустым списком значений и временные отборы щелчком."""
    out: list[Cond] = []
    for f in dash.get("filters") or []:
        vals = tuple(f.get("values") or ())
        if not vals:
            continue  # пустой список — фильтр не действует
        for t in f.get("targets") or ():
            out.append(Cond(f["id"], str(t["source"]).lower(), str(t["table"]).lower(), str(t["column"]).lower(), vals, str(f.get("label") or f["id"])))
    out.extend(live_picks or [])
    return out


# --- переписывание ----------------------------------------------------------------------------------------------------------


def match_table(node: exp.Table, dialect: str, known: set[str], steps: set[str]) -> str | None:
    """Ключ таблицы (строчными) среди известных условиям таблиц; None — не та таблица."""
    if not isinstance(node.this, exp.Identifier):
        return None
    name = node.name.lower()
    db = node.args.get("db")
    catalog = node.args.get("catalog")
    if catalog is not None:
        return None
    if dialect == "duckdb":
        if db is not None and db.name.lower() != "main":
            return None
        if name in steps:
            return None  # результат шага, а не таблица источника
        return name if name in known else None
    if db is not None:
        key = f"{db.name.lower()}.{name}"
        return key if key in known else None
    key = f"public.{name}"
    return key if key in known else (name if name in known else None)


def _placeholder(name: str) -> exp.Expression:
    return exp.Literal.string(f"{PARAM_PREFIX}{name}{PARAM_SUFFIX}")


def _condition(col: exp.Expression, values: tuple[Any, ...], names: list[str], op: str = "in") -> exp.Expression:
    ph = [_placeholder(n) for n in names]
    if op == "range":
        return exp.Paren(this=exp.And(this=exp.GTE(this=col.copy(), expression=ph[0]), expression=exp.LT(this=col.copy(), expression=ph[1])))
    has_null = any(v is None for v in values)
    inn = exp.In(this=col.copy(), expressions=ph) if ph else None
    isnull = exp.Is(this=col.copy(), expression=exp.Null()) if has_null else None
    if inn is not None and isnull is not None:
        return exp.Paren(this=exp.Or(this=inn, expression=isnull))
    return inn if inn is not None else isnull  # type: ignore[return-value]


def _position(node: exp.Expression) -> tuple[exp.Select | None, int]:
    if not isinstance(node, exp.Table | exp.Subquery) and isinstance(node.parent, exp.Subquery):
        node = node.parent  # производная таблица: в области источников лежит её select, а в from — подзапрос с псевдонимом
    par = node.parent
    if isinstance(par, exp.From) and isinstance(par.parent, exp.Select):
        return par.parent, 0
    if isinstance(par, exp.Join) and isinstance(par.parent, exp.Select):
        for i, j in enumerate(par.parent.args.get("joins") or []):
            if j is par:
                return par.parent, i + 1
    return None, -1


def _nullable(node: exp.Expression) -> bool:
    """Чтение стоит на стороне, которую внешнее соединение может заполнить пустыми (правая у LEFT, левая у RIGHT, обе у FULL, цепочки учтены).
    Не удалось определить место — считаем, что может."""
    sel, p = _position(node)
    if sel is None:
        return True
    sides = [str(j.args.get("side") or "").upper() for j in sel.args.get("joins") or []]
    if p >= 1 and sides[p - 1] in ("LEFT", "FULL"):
        return True
    return any(x in ("RIGHT", "FULL") for x in sides[p:])


def _negated(node: exp.Expression) -> bool:
    """Чтение лежит внутри отрицания (NOT EXISTS, NOT IN, <> ALL) или в правой части EXCEPT: фильтр увеличил бы число."""
    child, par = node, node.parent
    while par is not None:
        if isinstance(par, exp.Not | exp.All):
            return True
        if isinstance(par, exp.Except) and par.args.get("expression") is child:
            return True
        child, par = par, par.parent
    return False


def _groups(sel: exp.Expression) -> bool:
    if not isinstance(sel, exp.Select):
        return False
    return bool(sel.args.get("group")) or any(isinstance(n, exp.AggFunc) for p in sel.expressions for n in p.walk())


def _uses(scopes: list[Scope]) -> dict[int, list[tuple[exp.Expression, Scope]]]:
    """Где результат select используется как источник: id(select) -> [(узел в from или join, область внешнего select)]; ветка объединения — само объединение."""
    out: dict[int, list[tuple[exp.Expression, Scope]]] = {}
    for sc in scopes:
        for node, source in sc.selected_sources.values():
            if isinstance(source, Scope):
                out.setdefault(id(source.expression), []).append((node, sc))
        if sc.scope_type is ScopeType.SET_OPERATION and sc.parent is not None:  # ветка объединения: выше стоит само объединение
            out.setdefault(id(sc.expression), []).append((sc.parent.expression, sc.parent))
    return out


def _risky(scope: Scope, uses: dict[int, list[tuple[exp.Expression, Scope]]], depth: int = 0) -> bool:
    """Отобранные строки вложенного select (без группировки и агрегата) выше стоят на «пустой» стороне внешнего соединения."""
    if depth > 10:
        return True
    sel = scope.expression
    if _groups(sel):
        return False  # условие до группировки, это верно
    for node, outer in uses.get(id(sel), []):
        if node is outer.expression:  # ветка объединения: смотрим, где используется само объединение
            if _risky(outer, uses, depth + 1):
                return True
            continue
        if _nullable(node) or _negated(node) or _risky(outer, uses, depth + 1):
            return True
    return False


@dataclass(frozen=True)
class Optional_:
    """Колонки, которые внешнее соединение может заполнить пустыми: псевдонимы источника и имена (None — любая его колонка).
    `counted` — имена, посчитанные из таких колонок: у строки без пары в них 0 или пусто."""

    aliases: frozenset[str] | set[str]
    names: frozenset[str] | set[str] | None
    counted: frozenset[str] | set[str] = frozenset()

    def has(self, col: exp.Expression) -> bool:
        return isinstance(col, exp.Column) and (not col.table or col.table.lower() in self.aliases) and (self.names is None or col.name.lower() in self.names)

    def inside(self, node: exp.Expression) -> bool:
        return any(self.has(c) for c in node.find_all(exp.Column))

    def total(self, node: exp.Expression) -> bool:
        """В выражении есть величина, посчитанная по таким колонкам: агрегат или уже посчитанная колонка вложенного запроса."""
        if any(self.inside(a) for a in node.find_all(exp.AggFunc)):
            return True
        return any(self.has(c) and c.name.lower() in self.counted for c in node.find_all(exp.Column))


def _tests_missing(part: exp.Expression, opt: Optional_, totals: bool) -> bool:
    """Выражение отличает строку без пары: `is null`, `coalesce` в условии, `count(*)` вместе с `count(колонка)`; `totals` — и сравнение итога с нулём."""
    for n in part.find_all(exp.Is, exp.NullSafeEQ, exp.NullSafeNEQ):
        if (isinstance(n.expression, exp.Null) or isinstance(n.this, exp.Null)) and opt.inside(n):
            return True
    conds = [i.this for i in part.find_all(exp.If)] + [f.expression for f in part.find_all(exp.Filter)]
    if isinstance(part, exp.Where | exp.Having):
        conds.append(part.this)
    if any(opt.inside(c) for cond in conds if cond is not None for c in cond.find_all(exp.Coalesce)):
        return True
    counts = list(part.find_all(exp.Count))
    if len(counts) > 1 and any(opt.inside(c) for c in counts) and any(not opt.inside(c) for c in counts):
        return True  # «всех минус с парой»
    if totals:
        for n in part.find_all(exp.EQ, exp.LT, exp.LTE, exp.GT, exp.GTE, exp.NEQ, exp.In, exp.Between):
            if not opt.total(n):
                continue
            if isinstance(n, exp.GT | exp.GTE) and opt.total(n.this) and isinstance(n.expression, exp.Literal) and (isinstance(n, exp.GT) or n.expression.name.strip("0.") != ""):
                continue  # «больше стольких-то»: строка без пары сюда и так не попадает
            return True
    return False


def _seeks_missing(sel: exp.Expression, opt: Optional_, uses: dict[int, list[tuple[exp.Expression, Scope]]], depth: int = 0) -> tuple[bool, Optional_]:
    """(ищет ли запрос строки без пары здесь или выше, какие колонки верхнего запроса зависят от такой стороны)."""
    if depth > 10:
        return True, opt
    if isinstance(sel, exp.Select):
        nested = depth > 0 or bool(opt.counted)
        parts = [(p, nested) for p in sel.expressions] + [(sel.args[k], True) for k in ("having", "qualify") if sel.args.get(k)]
        parts += [(sel.args["where"], nested)] if sel.args.get("where") else []
        parts += [(j.args["on"], nested) for j in sel.args.get("joins") or [] if j.args.get("on") is not None]
        if any(_tests_missing(p, opt, t) for p, t in parts):
            return True, opt
        names: set[str] | None = set()
        counted: set[str] = set()
        for p in sel.expressions:
            if isinstance(p, exp.Star) or (isinstance(p, exp.Column) and isinstance(p.this, exp.Star)):
                names = None
                counted |= set(opt.counted)
            elif opt.inside(p):
                if names is not None:
                    names.add(p.alias_or_name.lower())
                if opt.total(p):
                    counted.add(p.alias_or_name.lower())
    else:  # объединение: колонки сопоставляются по месту, поэтому считаем зависимой любую
        names, counted = None, set(opt.counted)
    top = Optional_(frozenset(), names, frozenset(counted))
    if names is not None and not names:
        return False, top
    for node, outer in uses.get(id(sel), []):
        if node is outer.expression:
            bad, top = _seeks_missing(outer.expression, Optional_(frozenset(), None, frozenset(counted)), uses, depth + 1)
        else:
            holder = node.parent if isinstance(node.parent, exp.Subquery) and not isinstance(node, exp.Table | exp.Subquery) else node  # псевдоним стоит у скобок
            bad, top = _seeks_missing(outer.expression, Optional_(frozenset({(holder.alias_or_name or "").lower()}), names, frozenset(counted)), uses, depth + 1)
        if bad:
            return True, top
    return False, top


def step_seeks_missing(sql: str, dialect: str, name: str, opt: Optional_) -> tuple[bool, Optional_]:
    """То же для следующего шага, который читает результат шага `name` как таблицу. Не разобралось — считаем, что ищет."""
    text = PARAM_RE.sub(lambda m: f"'{PARAM_PREFIX}{m.group(1)}{PARAM_SUFFIX}'", sql)
    try:
        tree = parse_one(text, read=dialect)
        if isinstance(tree, exp.Subquery):
            tree = tree.unnest()
        scopes = traverse_scope(tree)
        uses = _uses(scopes)
        names: set[str] | None = set()
        counted: set[str] = set()
        for sc in scopes:
            for src in sc.sources.values():
                if isinstance(src, exp.Table) and src.name.lower() == name and src.args.get("db") is None:
                    bad, top = _seeks_missing(sc.expression, Optional_(frozenset({(src.alias_or_name or "").lower()}), opt.names, opt.counted or frozenset({""})), uses)
                    if bad:
                        return True, top
                    names = None if names is None or top.names is None else names | set(top.names)
                    counted |= set(top.counted)
        return False, Optional_(frozenset(), names, frozenset(counted))
    except Exception:  # noqa: BLE001
        return True, opt


def _outer_problem(node: exp.Table, mine: list[Cond], sel: exp.Expression, scope: Scope, uses: dict[int, list[tuple[exp.Expression, Scope]]]) -> str | None:
    """Ключ причины отказа для чтения таблицы под внешним соединением, отрицанием и т. п.; None — условие можно ставить."""
    if _negated(node):
        return "s_flt_why_unsure"
    nullable = _nullable(node)
    if nullable:
        if any(None in c.values for c in mine):
            return "s_flt_why_unsure"  # «нет пары» и «пустое значение» не различить
        if _seeks_missing(sel, Optional_({(node.alias_or_name or "").lower()}, None), uses)[0]:
            return "s_flt_why_unsure"  # запрос ищет или считает строки без пары: условие убрало бы именно их
    if _risky(scope, uses):
        return "s_flt_why_unsure"
    return None


def top_groups(sql: str, dialect: str) -> bool:
    """Верхний select группирует или считает агрегат; не разобралось — нет."""
    text = PARAM_RE.sub(lambda m: f"'{PARAM_PREFIX}{m.group(1)}{PARAM_SUFFIX}'", sql)
    try:
        return _groups(parse_one(text, read=dialect))
    except Exception:  # noqa: BLE001
        return False


def table_use_risky(sql: str, dialect: str, name: str) -> bool:
    """Чтение результата шага `name` (как таблицы) стоит на «пустой» стороне, в отрицании или выше такой стороны без группировки. Не разобралось — да."""
    text = PARAM_RE.sub(lambda m: f"'{PARAM_PREFIX}{m.group(1)}{PARAM_SUFFIX}'", sql)
    try:
        tree = parse_one(text, read=dialect)
        if isinstance(tree, exp.Subquery):
            tree = tree.unnest()
        scopes = traverse_scope(tree)
        uses = _uses(scopes)
        for sc in scopes:
            for src in sc.sources.values():
                if isinstance(src, exp.Table) and src.name.lower() == name and src.args.get("db") is None:
                    if _nullable(src) or _negated(src) or _risky(sc, uses):
                        return True
        return False
    except Exception:  # noqa: BLE001
        return True


def rewrite(sql: str, dialect: str, conds: list[Cond], steps: set[str], columns_of: Callable[[str], list[str] | None] | None = None) -> Rewritten:
    """Переписанный запрос. Фильтр, который нельзя применить честно, попадает в `problems` и в текст не входит (все чтения этого фильтра остаются прежними)."""
    res = Rewritten(sql=sql, params={})
    if not conds:
        return res
    ids = list(dict.fromkeys(c.fid for c in conds))
    known = {c.table for c in conds}

    def fail(why: str, only: set[str] | None = None) -> Rewritten:
        for i in ids:
            if only is None or i in only:
                res.problems.setdefault(i, why)
        res.sql = sql
        res.params = {}
        res.hits = {}
        res.optional = {}
        return res

    names: list[str] = []

    def sub(m: Any) -> str:
        names.append(m.group(1))
        return f"'{PARAM_PREFIX}{m.group(1)}{PARAM_SUFFIX}'"

    text = PARAM_RE.sub(lambda m: sub(m), sql)
    if "{{" in text or "}}" in text:
        return fail("s_flt_why_parse")
    try:
        tree = parse_one(text, read=dialect)
    except (SqlglotError, ValueError):
        return fail("s_flt_why_parse")
    if tree is None:
        return fail("s_flt_why_parse")
    if isinstance(tree, exp.Subquery):
        tree = tree.unnest()
    if not isinstance(tree, exp.Select | exp.SetOperation):
        return fail("s_flt_why_parse")
    try:
        base = tree.sql(dialect=dialect)
        if parse_one(base, read=dialect).sql(dialect=dialect) != base:
            return fail("s_flt_why_unsure")  # разбор и запись не возвращают тот же запрос: смысл не гарантирован
        scopes = traverse_scope(tree)
    except Exception:  # noqa: BLE001 - любой сбой разбора: честный отказ
        return fail("s_flt_why_parse")
    if any(isinstance(c.args.get("db"), exp.Identifier) for c in tree.find_all(exp.Column)):
        qualified = {c.table for c in conds}
        # колонки, названные вместе со схемой, после замены чтения подзапросом не находятся
        return fail("s_flt_why_unsure", set(ids)) if qualified else res
    todo: list[tuple[exp.Table, list[Cond]]] = []
    where_of: dict[int, Scope] = {}
    seen: set[int] = set()
    for scope in scopes:
        for src in scope.sources.values():
            if not isinstance(src, exp.Table) or id(src) in seen:
                continue
            seen.add(id(src))
            key = match_table(src, dialect, known, steps)
            if key is None:
                continue
            mine = [c for c in conds if c.table == key]
            if mine:
                todo.append((src, mine))
                where_of[id(src)] = scope
    # чтение, которое нельзя заменить, отменяет весь фильтр: половина чтений с условием дала бы смесь
    block: dict[str, str] = {}
    for node, mine in todo:
        extra = [k for k, v in node.args.items() if v and k not in ("this", "db", "catalog", "alias")]
        alias = node.args.get("alias")
        if extra or (alias is not None and alias.args.get("columns")):
            for c in mine:
                block[c.fid] = "s_flt_why_unsure"
    uses = _uses(scopes)
    outer: dict[int, exp.Select | None] = {}  # чтение на стороне, которую внешнее соединение пополняет пустыми: условие дублируется в where этого select
    for node, mine in todo:
        scope = where_of[id(node)]
        sel = scope.expression
        bad = _outer_problem(node, mine, sel, scope, uses)
        if bad:
            for c in mine:
                block[c.fid] = bad
        elif _nullable(node):
            outer[id(node)] = sel
            _bad, top = _seeks_missing(sel, Optional_({(node.alias_or_name or "").lower()}, None), uses)
            for c in mine:
                was = res.optional.get(c.fid)
                res.optional[c.fid] = top if was is None else Optional_(frozenset(), None if was.names is None or top.names is None else set(was.names) | set(top.names), set(was.counted) | set(top.counted))
    if block:
        res.problems.update(block)
        mine_ids = set(block)
        todo = [(n, [c for c in m if c.fid not in mine_ids]) for n, m in todo]
        todo = [(n, m) for n, m in todo if m]
    counter = 0
    for node, mine in todo:
        key = match_table(node, dialect, known, steps) or ""
        cols = columns_of(key) if columns_of else None
        base_table = node.copy()
        base_table.set("alias", None)
        proj = [exp.column(exp.to_identifier(c, quoted=True)) for c in cols] if cols else [exp.Star()]
        where: exp.Expression | None = None
        for c in mine:
            col = exp.column(exp.to_identifier(c.column, quoted=True))
            vnames = []
            for v in c.values:
                if v is None:
                    continue
                counter += 1
                pname = f"{PREFIX}{counter}"
                res.params[pname] = v
                res.owners[pname] = c
                vnames.append(pname)
            cond = _condition(col, c.values, vnames, c.op)
            where = cond if where is None else exp.And(this=where, expression=cond)
            res.hits[c.fid] = res.hits.get(c.fid, 0) + 1
            res.conds.setdefault(c.fid, []).append(c)
        select = exp.select(*proj).from_(base_table).where(where)
        alias = node.args.get("alias")
        alias_id = alias.this.copy() if alias is not None else exp.to_identifier(node.name, quoted=bool(node.this.args.get("quoted")))
        sub = exp.Subquery(this=select, alias=exp.TableAlias(this=alias_id))
        if id(node) in outer:  # левая, правая и полная стороны: остаются только строки, где условие выполнено
            for c in mine:
                names2 = []
                for v in c.values:
                    if v is None:
                        continue
                    counter += 1
                    pname = f"{PREFIX}{counter}"
                    res.params[pname] = v
                    res.owners[pname] = c
                    names2.append(pname)
                qcol = exp.column(exp.to_identifier(c.column, quoted=True), table=alias_id.copy())
                outer[id(node)].where(_condition(qcol, c.values, names2, c.op), append=True, copy=False)
        node.replace(sub)
    if not todo:
        res.sql = sql
        return res
    res.sql = restore_params(tree.sql(dialect=dialect))
    return res


# --- значения -----------------------------------------------------------------------------------------------------------------


def typed(value: Any, family: str | None) -> Any:
    """Значение по семейству типа колонки (`knowledge.schema.family`): целое — int, число — Decimal, дата — date. Не подходит — отказ с причиной."""
    if value is None:
        return None
    t = family or "text"
    try:
        if t == "int":
            d = Decimal(str(value))
            if d != d.to_integral_value():
                raise ValueError
            return int(d)
        if t == "num":
            return Decimal(str(value))
        if t == "float":
            return float(value)
        if t == "date":
            return date.fromisoformat(str(value)[:10])
        if t == "ts":
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if t == "bool":
            if isinstance(value, bool):
                return value
            low = str(value).lower()
            if low in TRUE_WORDS:
                return True
            if low in FALSE_WORDS:
                return False
            raise ValueError
    except (ValueError, InvalidOperation):
        raise ServiceError("bad_request", T("s_flt_value_type", value=str(value)[:40])) from None
    return str(value)


def read_tables(sql: str, dialect: str, steps: set[str]) -> set[str] | None:
    """Таблицы источника, которые запрос читает (псевдонимы и `with` не в счёт), в виде «схема.имя» или «имя» строчными. None — не разобралось."""
    text = PARAM_RE.sub(lambda m: f"'{PARAM_PREFIX}{m.group(1)}{PARAM_SUFFIX}'", sql)
    try:
        tree = parse_one(text, read=dialect)
        if isinstance(tree, exp.Subquery):
            tree = tree.unnest()
        if not isinstance(tree, exp.Select | exp.SetOperation):
            return None
        out: set[str] = set()
        for scope in traverse_scope(tree):
            for src in scope.sources.values():
                if isinstance(src, exp.Table) and isinstance(src.this, exp.Identifier):
                    name = src.name.lower()
                    db = src.args.get("db")
                    if dialect == "duckdb" and (name in steps or (db is not None and db.name.lower() != "main")):
                        continue
                    out.add(f"{db.name.lower()}.{name}" if db is not None and dialect != "duckdb" else name)
        return out
    except Exception:  # noqa: BLE001
        return None
