"""result.pivot, result.bins, result.waterfall: расчёты по всем строкам результата без потери точности (Decimal).

Итоги сводной считаются только когда доказано, что их можно складывать: величина — сумма или число строк (`ResultColumn.additive`),
в результате нет других колонок, кроме названных в сводной, нет колонки валюты в строках или столбцах, результат не обрезан и
показан весь. Иначе `totals: null` и `totalsReason` готовой фразой.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any

from analyst.service import analyses as an
from analyst.service import columns as colsvc
from analyst.service import results as rs
from analyst.service.errors import ServiceError
from analyst.service.i18n import T
from analyst.text.svc_ru import UNIT_COLUMN_NAME
from analyst.service.util import cell

MAX_ROWS = 200
MAX_COLS = 50
NUMERIC = ("integer", "decimal", "float")


def _bad(key: str, **p: Any) -> ServiceError:
    return ServiceError("bad_request", T(key, **p))


def _load(root: Path, ref: str) -> tuple[dict[str, Any], Any]:
    aid, sid = an.locate(root, ref)
    run = an.read_run(root, aid, sid)
    if run is None or run.get("ref") != ref or run.get("error"):
        raise ServiceError("not_found", T("s_results_011"), T("s_results_012"))
    return run, rs._table(rs.parquet_path(root, run))  # noqa: SLF001


def _cols(run: dict[str, Any], names: list[str]) -> dict[str, dict[str, Any]]:
    by = {c["name"]: c for c in run["columns"]}
    for n in names:
        if n not in by:
            raise _bad("s_results_013", column=n)
        if by[n].get("hidden"):
            raise _bad("s_pv_hidden", column=n)  # значения скрытых колонок не отдаются
    return by


def dec(v: Any) -> Decimal | None:
    """Точное число из значения ячейки; не число (в том числе NaN и бесконечность) — None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(repr(v)) if isinstance(v, float) else Decimal(str(v))
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def _key(v: Any) -> Any:
    return cell(v)


def pivot(root: Path, ref: str, rows: list[str], cols: list[str], value: str) -> dict[str, Any]:
    run, table = _load(root, ref)
    if not rows or len(set(rows) | set(cols)) != len(rows) + len(cols) or value in rows or value in cols:
        raise _bad("s_pv_shape")
    by = _cols(run, [*rows, *cols, value])
    vcol = by[value]
    tz = colsvc.run_tz(root, run)
    data = colsvc.read(table, [*rows, *cols, value], tz, "window", colsvc.run_kinds(run))
    n = table.num_rows
    rk, ck, vals = data[: len(rows)], data[len(rows) : len(rows) + len(cols)], data[-1]
    row_keys: dict[tuple[Any, ...], int] = {}
    col_keys: dict[tuple[Any, ...], int] = {}
    cellmap: dict[tuple[int, int], list[int]] = {}
    for i in range(n):
        r = tuple(_key(c[i]) for c in rk)
        c_ = tuple(_key(c[i]) for c in ck)
        ri = row_keys.setdefault(r, len(row_keys))
        ci = col_keys.setdefault(c_, len(col_keys))
        cellmap.setdefault((ri, ci), []).append(i)
    more = len(row_keys) > MAX_ROWS or len(col_keys) > MAX_COLS
    r_list = list(row_keys)[:MAX_ROWS]
    c_list = list(col_keys)[:MAX_COLS]
    numeric = vcol["type"] in NUMERIC
    out_cells: list[list[Any]] = [[None] * len(c_list) for _ in r_list]
    at: list[list[int | None]] = [[None] * len(c_list) for _ in r_list]
    unit_cols = unit_columns(run)
    ukeys = [n for n in unit_cols if n not in (*rows, *cols)]
    units = colsvc.read(table, ukeys, tz, "window", colsvc.run_kinds(run)) if ukeys else []
    for (ri, ci), idx in cellmap.items():
        if ri >= len(r_list) or ci >= len(c_list):
            continue
        if len(idx) == 1:
            out_cells[ri][ci] = cell(vals[idx[0]])
            at[ri][ci] = idx[0]
            continue
        # несколько строк результата в одной ячейке: складывать можно только сумму или число строк
        if not vcol.get("additive") or not numeric:
            raise _bad("s_pv_dups")
        if any(len({_key(u[i]) for i in idx}) > 1 for u in units):
            raise _bad("s_pv_units", columns=", ".join(ukeys))  # тенге и доллары не складываем
        parts = [p for p in (dec(vals[i]) for i in idx) if p is not None]
        with localcontext() as ctx:
            ctx.prec = 80
            out_cells[ri][ci] = cell(sum(parts, Decimal(0))) if parts else None
    totals: dict[str, Any] | None = None
    reason: str | None = None
    keys = group_keys(run)
    if more:
        reason = "s_pv_why_more"
    elif run.get("truncated"):
        reason = "s_pv_why_truncated"
    elif not vcol.get("additive") or not numeric:
        reason = "s_pv_why_not_sum"
    elif unit_cols:
        reason = "s_pv_why_units"
    elif keys is None or not set(keys) <= {*rows, *cols}:
        reason = "s_pv_why_keys"
    if reason is None:
        grid: list[list[Decimal]] = []
        for ri in range(len(r_list)):
            line = []
            for ci in range(len(c_list)):
                v = out_cells[ri][ci]
                d = dec(v) if v is not None else Decimal(0)
                line.append(d if d is not None else Decimal(0))
            grid.append(line)
        if any(out_cells[ri][ci] is not None and dec(out_cells[ri][ci]) is None for ri in range(len(r_list)) for ci in range(len(c_list))):
            reason = "s_pv_why_not_sum"
        else:
            with localcontext() as ctx:
                ctx.prec = 80
                totals = {"rows": [cell(sum(line, Decimal(0))) for line in grid], "cols": [cell(sum((grid[ri][ci] for ri in range(len(r_list))), Decimal(0))) for ci in range(len(c_list))],
                          "grand": cell(sum((sum(line, Decimal(0)) for line in grid), Decimal(0)))}
    out: dict[str, Any] = {"rows": [list(r) for r in r_list], "cols": [list(c) for c in c_list], "cells": out_cells, "at": at, "totals": totals, "more": more}
    if totals is None:
        out["totalsReason"] = str(T(reason or "s_pv_why_not_sum"))
    return out


_UNIT_NAME = re.compile(UNIT_COLUMN_NAME, re.I)


def unit_columns(run: dict[str, Any]) -> list[str]:
    """Колонки валюты или единицы: доказанные знаниями, а если таких нет — текстовые с говорящим названием (так же судит окно, `mixedUnits`)."""
    known = [c["name"] for c in run["columns"] if c.get("unitKey")]
    return known or [c["name"] for c in run["columns"] if c["type"] == "text" and _UNIT_NAME.search(c["name"])]


def group_keys(run: dict[str, Any]) -> list[str] | None:
    """Колонки результата, по которым запрос группирует; None — запрос не разобрался или группировки нет (ключи не доказаны)."""
    from sqlglot import exp, parse_one

    from analyst.checks.model import PARAM_PREFIX, PARAM_RE, PARAM_SUFFIX
    from analyst.service import rows_svc

    dialect = "duckdb" if run.get("sourceId") == "local" else "postgres"
    try:
        tree = parse_one(PARAM_RE.sub(lambda m: f"'{PARAM_PREFIX}{m.group(1)}{PARAM_SUFFIX}'", run["sql"]), read=dialect)
        if not isinstance(tree, exp.Select) or not tree.args.get("group"):
            return None
        return [tree.expressions[i].alias_or_name for _, i in rows_svc._group_exprs(tree, dialect)]  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return None


def auto_bins(n: int) -> int:
    """Число отрезков по правилу Стёрджеса, не меньше 5 и не больше 50."""
    return max(5, min(50, math.ceil(math.log2(max(n, 1))) + 1))


def bins(root: Path, ref: str, column: str, want: int | None) -> dict[str, Any]:
    run, table = _load(root, ref)
    by = _cols(run, [column])
    if by[column]["type"] not in NUMERIC or by[column].get("nonFinite"):
        raise _bad("s_pv_bins_type", column=column)
    if want is not None and (isinstance(want, bool) or not 5 <= want <= 50):
        raise _bad("s_look_bins")
    raw = table.column(column).to_pylist()
    vals = [dec(v) for v in raw]
    present = [v for v in vals if v is not None]
    nulls = len(raw) - len(present)
    out: dict[str, Any] = {"nulls": nulls, "total": len(raw), "truncated": bool(run.get("truncated"))}
    if not present:
        return {"edges": [], "counts": [], **out}
    lo, hi = min(present), max(present)
    k = want or auto_bins(len(present))
    with localcontext() as ctx:
        ctx.prec = 120
        start, step, n = nice_grid(lo, hi, k, by[column]["type"] == "integer")
        counts = [0] * n
        for v in present:
            counts[min(int((v - start) // step), n - 1)] += 1  # правая граница входит только в последний отрезок
        edges = [start + step * i for i in range(n + 1)]
    return {"edges": [_fmt(e) for e in edges], "counts": counts, **out}


def nice_grid(lo: Decimal, hi: Decimal, k: int, integer: bool) -> tuple[Decimal, Decimal, int]:
    """Круглые границы: шаг из ряда 1, 2, 2,5, 5 × 10^k, при котором отрезков ближе всего к желаемому числу `k`.
    Первая граница кратна шагу и не больше наименьшего значения, последняя не меньше наибольшего. У целых шаг не меньше 1 и целый."""
    with localcontext() as ctx:
        ctx.prec = 120
        return _grid(lo, hi, k, integer)


def _grid(lo: Decimal, hi: Decimal, k: int, integer: bool) -> tuple[Decimal, Decimal, int]:
    raw = (hi - lo) / k if hi > lo else (abs(lo) or Decimal(1))
    e0 = raw.adjusted()
    best: tuple[int, Decimal, Decimal, Decimal, int] | None = None
    for e in range(e0 - 3, e0 + 4):
        for m in (Decimal(1), Decimal(2), Decimal("2.5"), Decimal(5)):
            step = m.scaleb(e)
            if integer and (step < 1 or step != step.to_integral_value()):
                continue
            start = (lo / step).to_integral_value(rounding=ROUND_FLOOR) * step  # Decimal // округляет к нулю, а нужен пол
            end = (hi / step).to_integral_value(rounding=ROUND_CEILING) * step
            if end <= start:
                end = start + step  # одно значение: один отрезок шириной в шаг
            n = int((end - start) / step)
            if not 1 <= n <= 50:
                continue
            key = (abs(n - k), -step)
            if best is None or key < (best[0], -best[1]):
                best = (abs(n - k), step, start, end, n)
    assert best is not None
    return best[2], best[1], best[4]


def _fmt(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return s


def waterfall(root: Path, ref: str, x: str, value: str, total: str | None) -> dict[str, Any]:
    """Слагаемые `value` по `x`; строка с подписью `total` — готовый итог, программа сверяет, что слагаемые дают его. Нет такой строки — итог считает служба."""
    run, table = _load(root, ref)
    by = _cols(run, [x, value])
    if by[value]["type"] not in NUMERIC:
        raise _bad("s_pv_bins_type", column=value)
    data = colsvc.read(table, [x, value], colsvc.run_tz(root, run), "window", colsvc.run_kinds(run))
    steps: list[dict[str, Any]] = []
    stated: Decimal | None = None
    stated_at: int | None = None
    for i in range(table.num_rows):
        label, v = cell(data[0][i]), dec(data[1][i])
        if v is None:
            raise _bad("s_pv_wf_null")
        if total is not None and str(label) == total:
            if stated is not None:
                raise _bad("s_pv_wf_dups")
            stated, stated_at = v, i
            continue
        steps.append({"label": label, "value": cell(v), "at": i})
    with localcontext() as ctx:
        ctx.prec = 80
        got = sum((Decimal(str(s["value"])) for s in steps), Decimal(0))
    out: dict[str, Any] = {"steps": steps, "more": False, "truncated": bool(run.get("truncated"))}
    if stated is not None:
        diff = stated - got
        out.update(total=cell(stated), totalFrom="data", totalAt=stated_at, check={"expected": cell(stated), "sum": cell(got), "diff": cell(diff), "ok": diff == 0})
    else:
        out.update(total=cell(got), totalFrom="computed", check=None)
        if run.get("truncated"):
            out["note"] = str(T("s_pv_wf_truncated"))
    return out
