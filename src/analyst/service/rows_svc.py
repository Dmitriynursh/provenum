"""result.rows: строки, из которых посчитано число.

Запрос числа разбирается sqlglot: тот же `from … join … where` без группировки плюс значения ключей группы строки результата.
Служба сверяет сумму или число полученных строк с числом (`check`). Запрос, в котором строки за числом не определяются
однозначно (подзапросы с группировкой, `having`, `distinct`, оконные функции, объединения, `with`, `limit`), — `cannot_open_rows` с причиной.
Скрытые колонки не отдаются, лимит строк и полное число строк возвращаются всегда.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
from sqlglot import exp, parse_one

from analyst.checks.model import PARAM_PREFIX, PARAM_RE, PARAM_SUFFIX, restore_params
from analyst.contracts import AnalystError, Author, Limits, Query
from analyst.service import analyses as an
from analyst.service import columns as colsvc
from analyst.service import dfilter, learn_svc
from analyst.service import projects as pj
from analyst.service import results as rs
from analyst.service import sources as sv
from analyst.service.errors import ServiceError, from_exception
from analyst.service.i18n import T
from analyst.service.rpc import Context
from analyst.service.util import cell

DEFAULT_LIMIT = 100
MAX_LIMIT = 500
MAX_COLUMNS = 30
KEYS = "__rk"


class No(Exception):
    def __init__(self, key: str, **p: Any) -> None:
        super().__init__(key)
        self.key, self.p = key, p


def _refuse(e: No) -> ServiceError:
    return ServiceError("cannot_open_rows", T("s_rows_cannot", why=T(e.key, **e.p)))


def _arg(node: exp.Expression, name: str) -> Any:
    """Часть запроса по имени: в новых sqlglot `from` и `with` называются `from_` и `with_`."""
    return node.args.get(name) or node.args.get(name + "_")


def _simple(sel: exp.Select) -> bool:
    return not (sel.args.get("group") or sel.args.get("having") or sel.args.get("distinct") or sel.args.get("limit") or sel.args.get("offset")
                or sel.args.get("qualify") or _arg(sel, "with") or sel.find(exp.Window, exp.AggFunc))


def _check_shape(tree: exp.Expression) -> exp.Select:
    if not isinstance(tree, exp.Select):
        raise No("s_rows_why_set")
    if _arg(tree, "with"):
        raise No("s_rows_why_with")
    if tree.args.get("distinct"):
        raise No("s_rows_why_distinct")
    if tree.args.get("having"):
        raise No("s_rows_why_having")
    if tree.args.get("limit") or tree.args.get("offset") or tree.args.get("qualify"):
        raise No("s_rows_why_limit")
    if any(isinstance(n, exp.Window) for n in tree.walk()):
        raise No("s_rows_why_window")
    group = tree.args.get("group")
    if group is not None and any(group.args.get(k) for k in ("grouping_sets", "rollup", "cube", "totals")):
        raise No("s_rows_why_sets")
    for sub in tree.find_all(exp.Select):
        if sub is not tree and not _simple(sub):
            raise No("s_rows_why_subquery")
    return tree


def _same(a: exp.Expression, b: exp.Expression, dialect: str) -> bool:
    return a.sql(dialect=dialect).lower() == b.sql(dialect=dialect).lower()


def _group_exprs(tree: exp.Select, dialect: str) -> list[tuple[exp.Expression, int]]:
    """Выражения группировки и номер выходной колонки, где их значение видно в результате."""
    projs = [p.this if isinstance(p, exp.Alias) else p for p in tree.expressions]
    names = [p.alias_or_name.lower() for p in tree.expressions]
    out: list[tuple[exp.Expression, int]] = []
    group = tree.args.get("group")
    for g in (group.expressions if group is not None else []):
        if isinstance(g, exp.Literal) and not g.is_string:
            i = int(g.this) - 1
            if not 0 <= i < len(projs):
                raise No("s_rows_why_key")
            out.append((projs[i], i))
            continue
        idx = next((i for i, p in enumerate(projs) if _same(p, g, dialect)), None)
        if idx is None and isinstance(g, exp.Column) and not g.table and g.name.lower() in names:
            idx = names.index(g.name.lower())
            g = projs[idx]
        if idx is None:
            raise No("s_rows_why_key")  # ключа группы нет среди колонок результата: значение для строки неизвестно
        out.append((g, idx))
    return out


def _value_check(proj: exp.Expression) -> tuple[str, exp.Expression] | None:
    """(вид, выражение) для сверки: сумма и число строк без `distinct` и `filter`."""
    node = proj.this if isinstance(proj, exp.Alias) else proj
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Sum):
        arg = node.this
        if isinstance(arg, exp.Distinct):
            return None
        return "sum", arg.copy()
    if isinstance(node, exp.Count):
        arg = node.this
        if isinstance(arg, exp.Distinct):
            return None
        return "count", (exp.Star() if isinstance(arg, exp.Star) else arg.copy())
    return None


_ENDLESS = object()


def _key_value(one: Any, name: str, tz: str) -> Any:
    """Значение ключа группы с настоящим типом. Время с поясом напрямую не читается (нет базы поясов, см. `columns`): берём его со смещением."""
    if not colsvc._is_tz_ts(one.column(name)):  # noqa: SLF001
        return one.column(name)[0].as_py()
    text = colsvc.iso_column(one.column(name), tz)[0]
    if text is None:
        return None
    return _ENDLESS if text.endswith("infinity") else datetime.fromisoformat(text)


def _num(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v))
    except Exception:  # noqa: BLE001
        return None


async def _run(ctx: Context, root: Path, pdoc: dict[str, Any], run: dict[str, Any], sql: str, params: dict[str, Any], limit: int) -> Any:
    if run["sourceId"] == "local":
        ex = await an.local_executor(ctx, root)
        limits = Limits(rows=limit)
    else:
        entry = sv.find(pdoc, run["sourceId"])
        ex = await sv.get_executor(ctx, root, pdoc, entry)
        lim = entry.get("limits") or sv.DEFAULT_LIMITS
        limits = Limits(seconds=float(lim["seconds"]), rows=limit)
    res = await ex.run(Query(sql, run["sourceId"], Author.USER, params), limits)
    try:
        return pq.read_table(res.path), res
    finally:
        ex.release(res.ref)


def _outputs(sel: exp.Select, alias: str) -> dict[str, str] | None:
    """Что отдаёт простой подзапрос: имя колонки -> колонка того, что он читает; None — всё как есть (`*`). Посчитанные колонки не называются:
    из чего они получены, а значит и нет ли там скрытого, здесь не доказать."""
    out: dict[str, str] = {}
    star = False
    for p in sel.expressions:
        node = p.this if isinstance(p, exp.Alias) else p
        if isinstance(node, exp.Star) or (isinstance(node, exp.Column) and isinstance(node.this, exp.Star)):
            star = True
            if (node if isinstance(node, exp.Star) else node.this).args.get("except_") or len(sel.expressions) > 1 or any(v for v in (node if isinstance(node, exp.Star) else node.this).args.values()):
                raise No("s_rows_why_subquery")  # звёздочка с исключениями или рядом с другими колонками
        elif isinstance(node, exp.Column) and (not node.table or node.table.lower() == alias.lower()):
            out[p.alias_or_name] = node.name
    return None if star else out


def _tables(tree: exp.Select, dialect: str) -> list[tuple[str, exp.Table, dict[str, str] | None]]:
    """(псевдоним, таблица, колонки) каждого чтения: настоящие таблицы и простые подзапросы над одной таблицей.
    Колонки подзапроса — имя наружу -> имя в таблице; None — таблица читается как есть."""
    out: list[tuple[str, exp.Table, dict[str, str] | None]] = []
    frm = _arg(tree, "from")
    for src in [frm.this if frm is not None else None, *[j.this for j in tree.args.get("joins") or []]]:
        node = src
        alias = src.alias_or_name if src is not None else ""
        names: dict[str, str] | None = None
        while isinstance(node, exp.Subquery):
            node = node.this
            if not isinstance(node, exp.Select) or not _simple(node) or _arg(node, "from") is None:
                raise No("s_rows_why_subquery")
            if node.args.get("joins"):
                raise No("s_rows_why_subquery")
            inner = _outputs(node, _arg(node, "from").this.alias_or_name)
            if inner is not None:
                low = {k.lower(): v for k, v in inner.items()}
                names = inner if names is None else {k: low[v.lower()] for k, v in names.items() if v.lower() in low}
            node = _arg(node, "from").this
        if not isinstance(node, exp.Table):
            raise No("s_rows_why_subquery")
        out.append((alias, node, names))
    return out


async def rows_behind(ctx: Context, root: Path, ref: str, column: str, row: int, limit: int | None) -> dict[str, Any]:
    limit = DEFAULT_LIMIT if limit is None else limit
    if isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise ServiceError("bad_request", T("s_rows_limit_bad", n=MAX_LIMIT))
    aid, sid = an.locate(root, ref)
    run = an.read_run(root, aid, sid)
    if run is None or run.get("ref") != ref or run.get("error"):
        raise ServiceError("not_found", T("s_results_011"), T("s_results_012"))
    cols = {c["name"]: c for c in run["columns"]}
    if column not in cols:
        raise ServiceError("bad_request", T("s_results_013", column=column))
    table = rs._table(rs.parquet_path(root, run))  # noqa: SLF001
    if not 0 <= row < table.num_rows:
        raise ServiceError("not_found", T("s_results_015"))
    pdoc = pj.load_doc(root)
    local = run["sourceId"] == "local"
    dialect = "duckdb" if local else "postgres"
    try:
        if cols[column].get("hidden"):
            raise No("s_rows_why_hidden")
        text = PARAM_RE.sub(lambda m: f"'{PARAM_PREFIX}{m.group(1)}{PARAM_SUFFIX}'", run["sql"])
        try:
            tree = parse_one(text, read=dialect)
        except Exception:  # noqa: BLE001
            raise No("s_rows_why_parse") from None
        tree = _check_shape(tree.unnest() if isinstance(tree, exp.Subquery) else tree)
        names = [p.alias_or_name for p in tree.expressions]
        if column not in names:
            raise No("s_rows_why_star")  # колонка берётся из звёздочки: её выражение не известно
        proj = tree.expressions[names.index(column)]
        keys = _group_exprs(tree, dialect)
        agg = _value_check(proj)
        has_agg = any(isinstance(n, exp.AggFunc) for n in tree.expressions[names.index(column)].walk())
        if not keys and not has_agg:
            raise No("s_rows_why_plain")
        if not has_agg and not any(i == names.index(column) for _, i in keys):
            raise No("s_rows_why_calc")
        sources = _tables(tree, dialect)
        steps = {s["name"].lower() for s in (an.load(root, aid).get("steps") if not aid.startswith("_") else [])}
        chain = run.get("chain")
        if chain:
            steps |= {s["name"].lower() for s in an.load(root, chain["analysis"])["steps"]}
        if local and any(t.name.lower() in steps for _, t, _n in sources):
            raise No("s_rows_why_step")
    except No as e:
        raise _refuse(e) from None

    # значения ключей строки результата: как лежат в файле, с настоящими типами (дата — date, число — Decimal)
    params = an.params_from_run(run)
    conds: list[exp.Expression] = []
    for i, (g, idx) in enumerate(keys, 1):
        out_name = names[idx]
        value = _key_value(table.slice(row, 1), out_name, colsvc.run_tz(root, run))
        if value is _ENDLESS:
            raise _refuse(No("s_rows_why_key"))
        if value is None:
            conds.append(exp.Is(this=g.copy(), expression=exp.Null()))
        else:
            pname = f"{KEYS}{i}"
            params[pname] = value
            conds.append(exp.EQ(this=g.copy(), expression=exp.Literal.string(f"{PARAM_PREFIX}{pname}{PARAM_SUFFIX}")))

    # колонки таблиц: читаемые и не скрытые (скрытые не отдаются никогда)
    hidden = dfilter.hidden_columns(root)
    cat = await learn_svc.catalog(ctx, root, pdoc, run["sourceId"], whole=True)
    low = {k.lower(): t for k, t in cat.items()}
    shown: list[tuple[str, str, str]] = []  # (псевдоним, колонка, имя в ответе)
    for alias, t, renamed in sources:
        key = f"main.{t.name.lower()}" if local else (f"{t.args['db'].name.lower()}.{t.name.lower()}" if t.args.get("db") else None)
        info = low.get(key) if key else next((v for k, v in low.items() if k.endswith("." + t.name.lower()) and k.startswith("public.")), None)
        if info is None:
            raise _refuse(No("s_rows_why_nocat"))
        tkey = info.name.lower().removeprefix("main.")
        allowed = {c.name.lower(): c.name for c in info.columns if c.readable and (run["sourceId"].lower(), tkey, c.name.lower()) not in hidden}
        # у подзапроса свои имена колонок: скрытость проверяется по настоящей колонке таблицы, а не по имени наружу
        for outer in (renamed if renamed is not None else allowed.values()):
            if (renamed[outer] if renamed is not None else outer).lower() in allowed:
                shown.append((alias, outer, outer if len(sources) == 1 else f"{alias}.{outer}"))
    if len(shown) > MAX_COLUMNS:
        refs = {(c.table.lower() or sources[0][0].lower(), c.name.lower()) for c in tree.find_all(exp.Column)} if len(sources) > 1 else {("", c.name.lower()) for c in tree.find_all(exp.Column)}
        shown = [s for s in shown if (s[0].lower() if len(sources) > 1 else "", s[1].lower()) in refs][:MAX_COLUMNS]
    if not shown:
        raise _refuse(No("s_rows_why_nocols"))

    def base() -> exp.Select:
        q = tree.copy()
        for k in ("group", "order", "having", "limit", "offset"):
            q.set(k, None)
        where = q.args["where"].this if q.args.get("where") else None
        for c in conds:
            where = c if where is None else exp.And(this=exp.Paren(this=where), expression=c)
        q.set("where", exp.Where(this=where) if where is not None else None)
        return q

    def sql_of(q: exp.Select) -> str:
        return restore_params(q.sql(dialect=dialect))

    main = base()
    main.set("expressions", [exp.alias_(exp.column(exp.to_identifier(c, quoted=True), table=exp.to_identifier(a) if a else None), n, quoted=True) for a, c, n in shown])
    main.set("limit", exp.Limit(expression=exp.Literal.number(limit)))
    count = base()
    items: list[exp.Expression] = [exp.alias_(exp.Count(this=exp.Star()), "n", quoted=False)]
    if agg is not None:
        items.append(exp.alias_(exp.Sum(this=agg[1]) if agg[0] == "sum" else exp.Count(this=agg[1]), "chk", quoted=False))
    count.set("expressions", items)
    try:
        data, res = await _run(ctx, root, pdoc, run, sql_of(main), params, limit)
        cnt, _ = await _run(ctx, root, pdoc, run, sql_of(count), params, 1)
    except AnalystError as exc:
        raise from_exception(exc) from None
    total = int(cnt.column("n")[0].as_py())
    kinds = {c.name: str(c.type).lower() for c in res.columns}
    vals = colsvc.read(data, data.column_names, colsvc.run_tz(root, run), "window", kinds)
    out_rows = [[cell(c[i]) for c in vals] for i in range(data.num_rows)]
    out_cols = [{"name": c.name, "type": an.column_type(c.type), "unit": None, "hidden": False} for c in res.columns]
    check: dict[str, Any] | None = None
    note: str | None = None
    if agg is None:
        note = str(T("s_rows_nocheck_kind"))
    else:
        number = table.column(column)[row].as_py()
        got = cnt.column("chk")[0].as_py()
        a, b = _num(number if number is not None else 0), _num(got if got is not None else 0)
        isfloat = isinstance(number, float) or isinstance(got, float)
        if a is None or b is None:
            note = str(T("s_rows_nocheck_value"))
        else:
            ok = (abs(a - b) <= abs(a) * Decimal("1e-9") + Decimal("1e-12")) if isfloat else a == b
            check = {"kind": agg[0], "number": str(cell(number)) if number is not None else "0", "rows": str(cell(got)) if got is not None else "0", "ok": bool(ok)}
    return {"columns": out_cols, "rows": out_rows, "more": total > limit, "total": total, "check": check, **({"checkNote": note} if note else {})}
