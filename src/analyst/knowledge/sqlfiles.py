"""Чтение папки ``.sql``: соединения, отборы и агрегаты со ссылкой на файл.

Это довод, а не истина: запрос мог быть ошибочным. Здесь только разбор текста, к базе ничего не ходит.
Нечитаемые файлы перечисляются с причиной.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import sqlglot
from sqlglot import exp

_PARAM = re.compile(r"\{\{[^}]*\}\}")


@dataclass(frozen=True, slots=True)
class JoinUse:
    table_a: str
    cols_a: tuple[str, ...]
    table_b: str
    cols_b: tuple[str, ...]


@dataclass(slots=True)
class SqlEvidence:
    files_total: int = 0
    files_read: int = 0
    unreadable: list[tuple[str, str]] = field(default_factory=list)  # (файл, причина)
    joins: dict[JoinUse, set[str]] = field(default_factory=lambda: defaultdict(set))
    filters: dict[tuple[str, str], set[str]] = field(default_factory=lambda: defaultdict(set))  # (таблица, условие)
    aggregates: dict[tuple[str, str, str], set[str]] = field(default_factory=lambda: defaultdict(set))  # (таблица, колонка, функция)
    table_files: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    filter_cols: dict[tuple[str, str], set[str]] = field(default_factory=lambda: defaultdict(set))  # колонки в отборе
    period_filters: dict[tuple[str, str], set[str]] = field(default_factory=lambda: defaultdict(set))  # (таблица, колонка) -> файлы
    scaled: dict[tuple[str, str, float], set[str]] = field(default_factory=lambda: defaultdict(set))  # sum(col)/100: множитель

    def joins_between(self, a: str, b: str) -> list[tuple[JoinUse, set[str]]]:
        return [(j, f) for j, f in self.joins.items() if {j.table_a, j.table_b} == {a, b} or (a == b and j.table_a == j.table_b == a)]


def read_sql_dir(folder: Path, tables: dict[str, set[str]]) -> SqlEvidence:
    """``tables`` — известные таблицы: полное имя -> имена колонок (нижний регистр)."""
    ev = SqlEvidence()
    bare: dict[str, list[str]] = defaultdict(list)
    for full in tables:
        bare[full.rsplit(".", 1)[-1]].append(full)
    for path in sorted(Path(folder).rglob("*.sql")):
        ev.files_total += 1
        rel = path.relative_to(folder).as_posix()
        text = _read_text(path)
        if text is None:
            ev.unreadable.append((rel, "не удалось прочитать файл как текст"))
            continue
        statements, errors = _parse(text)
        if not statements:
            ev.unreadable.append((rel, errors[0] if errors else "нет ни одного запроса"))
            continue
        for err in errors:
            ev.unreadable.append((rel, "часть файла не разобрана: " + err))
        ev.files_read += 1
        for stmt in statements:
            _scan(stmt, rel, tables, bare, ev)
    return ev


def _read_text(path: Path) -> str | None:
    raw = path.read_bytes()
    if b"\x00" in raw[:4096]:
        return None  # двоичный файл или UTF-16
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _parse(text: str) -> tuple[list[exp.Expression], list[str]]:
    text = _PARAM.sub("__p__", text)
    try:
        return [s for s in sqlglot.parse(text, dialect="postgres") if s is not None], []
    except sqlglot.errors.SqlglotError:
        pass
    out: list[exp.Expression] = []
    errors: list[str] = []
    for part in _split(text):
        if not part.strip():
            continue
        try:
            out.extend(s for s in sqlglot.parse(part, dialect="postgres") if s is not None)
        except sqlglot.errors.SqlglotError as e:
            errors.append(str(e).splitlines()[0][:150])
    return out, errors


def _split(text: str) -> Iterable[str]:
    """Режет по «;» вне кавычек и комментариев."""
    buf, i, n, q = [], 0, len(text), ""
    while i < n:
        c = text[i]
        if q:
            buf.append(c)
            if c == q:
                q = ""
        elif c in "'\"":
            q = c
            buf.append(c)
        elif text.startswith("--", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            buf.append(text[i:j])
            i = j
            continue
        elif c == ";":
            yield "".join(buf)
            buf = []
        else:
            buf.append(c)
        i += 1
    yield "".join(buf)


def _resolve(name: str, schema: str, tables: dict[str, set[str]], bare: dict[str, list[str]]) -> str | None:
    name, schema = name.lower(), schema.lower()
    if schema and f"{schema}.{name}" in tables:
        return f"{schema}.{name}"
    c = bare.get(name, [])
    return c[0] if len(c) == 1 else None


def _scan(stmt: exp.Expression, rel: str, tables: dict[str, set[str]], bare: dict[str, list[str]], ev: SqlEvidence) -> None:
    for select in stmt.find_all(exp.Select):
        cte_names = {c.alias_or_name.lower() for c in stmt.find_all(exp.CTE)}
        alias: dict[str, str | None] = {}
        for t in select.find_all(exp.Table):
            if _owner(t) is not select:
                continue
            nm = t.name.lower()
            full = None if (nm in cte_names and not t.db) else _resolve(nm, t.db, tables, bare)
            alias[(t.alias_or_name or nm).lower()] = full
            if full:
                ev.table_files[full].add(rel)
        real = [v for v in alias.values() if v]

        def table_of(col: exp.Column) -> str | None:
            q = col.table.lower()
            if q:
                return alias.get(q)
            if len(alias) == 1:
                return next(iter(alias.values()))
            owners = [t for t in real if col.name.lower() in tables.get(t, set())]
            return owners[0] if len(owners) == 1 and len(set(real)) == len(real) else None

        # соединения: равенства колонок двух разных таблиц в ON и WHERE
        pairs: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        conds: list[exp.Expression] = []
        for j in select.args.get("joins") or ():
            on = j.args.get("on")
            if on is not None:
                conds.append(on)
        where = select.args.get("where")
        if where is not None:
            conds.append(where.this)
        for cond in conds:
            for eq in cond.find_all(exp.EQ):
                a, b = eq.left, eq.right
                if isinstance(a, exp.Column) and isinstance(b, exp.Column):
                    ta, tb = table_of(a), table_of(b)
                    if ta and tb and (ta, a.name.lower()) != (tb, b.name.lower()):
                        pairs[(ta, tb)].append((a.name.lower(), b.name.lower()))
        for (ta, tb), cols in pairs.items():
            ca = tuple(c[0] for c in cols)
            cb = tuple(c[1] for c in cols)
            if (ta, ca) > (tb, cb):
                ta, ca, tb, cb = tb, cb, ta, ca
            ev.joins[JoinUse(ta, ca, tb, cb)].add(rel)

        # отборы: простые условия по одной таблице с константами
        if where is not None:
            for pred in _conjuncts(where.this):
                cols = [c for c in pred.find_all(exp.Column) if c.name != "__p__"]
                if isinstance(pred, (exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between)) and len(cols) == 1:
                    t_ = table_of(cols[0])
                    if t_:
                        ev.period_filters[(t_, cols[0].name.lower())].add(rel)
                if not cols or pred.find(exp.Subquery) or any(isinstance(n, exp.Identifier) and n.name == "__p__" for n in pred.walk()):
                    continue
                owners = {table_of(c) for c in cols}
                if len(owners) != 1 or None in owners:
                    continue
                if any(c.table for c in cols) and len({c.table for c in cols}) != 1:
                    continue
                if not pred.find(exp.Literal, exp.Boolean, exp.Null):
                    continue
                if "__p__" in pred.sql():
                    continue
                stripped = pred.copy()
                for c in stripped.find_all(exp.Column):
                    c.set("table", None)
                owner = owners.pop()
                cond = stripped.sql(dialect="postgres")
                ev.filters[(owner, cond)].add(rel)
                ev.filter_cols[(owner, cond)] |= {c.name.lower() for c in cols}

        # агрегаты
        for agg in select.find_all(exp.Sum, exp.Avg, exp.Min, exp.Max):
            inner = agg.this
            factor = _factor(agg)
            if factor is not None:
                for c in agg.find_all(exp.Column):
                    t_ = table_of(c)
                    if t_:
                        ev.scaled[(t_, c.name.lower(), factor)].add(rel)
            if isinstance(inner, exp.Distinct):
                inner = inner.expressions[0] if inner.expressions else None
            if isinstance(inner, exp.Column):
                t = table_of(inner)
                if t:
                    ev.aggregates[(t, inner.name.lower(), type(agg).__name__.lower())].add(rel)


def _owner(node: exp.Expression) -> exp.Expression | None:
    p = node.parent
    while p is not None and not isinstance(p, exp.Select):
        p = p.parent
    return p


def _conjuncts(e: exp.Expression) -> list[exp.Expression]:
    if isinstance(e, exp.And):
        return _conjuncts(e.left) + _conjuncts(e.right)
    if isinstance(e, exp.Paren):
        return _conjuncts(e.this)
    return [e]


def _factor(agg: exp.Expression) -> float | None:
    """Постоянный множитель при сумме: ``sum(x) / 100.0``, ``sum(x / 100)``, ``sum(x) * 0.01``. Возвращает, на что умножают."""
    node: exp.Expression = agg
    while isinstance(node.parent, exp.Paren):
        node = node.parent
    par = node.parent

    def lit(e: exp.Expression | None) -> float | None:
        if isinstance(e, exp.Cast):
            e = e.this
        if isinstance(e, exp.Literal) and not e.is_string:
            try:
                return float(e.name)
            except ValueError:
                return None
        return None

    if isinstance(par, exp.Div) and par.this is node and (v := lit(par.expression)) and v != 0:
        return round(1 / v, 10)
    if isinstance(par, exp.Mul):
        other = par.expression if par.this is node else par.this
        if (v := lit(other)) is not None and v != 1:
            return v
    inner = agg.this
    if isinstance(inner, exp.Div) and (v := lit(inner.expression)) and v != 0:
        return round(1 / v, 10)
    if isinstance(inner, exp.Mul):
        v = lit(inner.expression) if lit(inner.expression) is not None else lit(inner.this)
        if v is not None and v != 1:
            return v
    return None
