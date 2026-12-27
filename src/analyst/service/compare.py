"""Сравнение числа плитки: с прошлым периодом, прошлым годом и планом.

Здесь хранение и проверка настройки (`Tile.compare`); расчёт — ниже, он идёт при `dashboard.refresh` и хранится с отпечатком.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from analyst.service import analyses as an
from analyst.service.errors import ServiceError
from analyst.service.i18n import T
from analyst.service.look import dec

WITH = ("previous", "year", "plan")


def _bad(key: str, **p: Any) -> ServiceError:
    return ServiceError("bad_request", T(key, **p))


def check_compare(root: Path, cmp: Any) -> dict[str, Any]:
    """Настройка сравнения для записи. План — число десятичной строкой или значение шага (одна строка, одна колонка)."""
    if not isinstance(cmp, dict) or set(cmp) - {"with", "plan"} or cmp.get("with") not in WITH:
        raise _bad("s_cmp_bad")
    if cmp["with"] != "plan":
        if "plan" in cmp:
            raise _bad("s_cmp_bad")
        return {"with": cmp["with"]}
    plan = cmp.get("plan")
    if not isinstance(plan, dict):
        raise _bad("s_cmp_plan")
    if set(plan) == {"value"}:
        dec(plan["value"], "compare.plan.value")
        return {"with": "plan", "plan": {"value": plan["value"].strip()}}
    if set(plan) == {"analysisId", "stepId", "column"} and all(isinstance(plan[k], str) and plan[k] for k in plan):
        adoc = an.load(root, plan["analysisId"])
        st = next((s for s in adoc["steps"] if s["id"] == plan["stepId"]), None)
        if st is None or st.get("kind") != "sql":
            raise ServiceError("not_found", T("s_cmp_plan_step"))
        return {"with": "plan", "plan": {k: plan[k] for k in ("analysisId", "stepId", "column")}}
    raise _bad("s_cmp_plan")


# --- расчёт ---------------------------------------------------------------------------------------------------------------------

import json  # noqa: E402
from calendar import monthrange  # noqa: E402
from datetime import date, timedelta  # noqa: E402
from decimal import Decimal, InvalidOperation, localcontext  # noqa: E402

from analyst.service import dashboards as dsh  # noqa: E402
from analyst.service import knowledge_svc as ks  # noqa: E402
from analyst.service import presets  # noqa: E402
from analyst.service import results as rs  # noqa: E402
from analyst.service.files import write_json_atomic  # noqa: E402
from analyst.service.util import cell, now  # noqa: E402

KEEP_RECORDS = 12


def shift_year(d: date) -> date:
    """Та же дата год назад; 29 февраля — 28 февраля."""
    return date(d.year - 1, d.month, min(d.day, monthrange(d.year - 1, d.month)[1]))


def months_of(s: date, e: date) -> int | None:
    """Сколько полных календарных месяцев в периоде [s, e); None — период не из целых месяцев."""
    if s.day != 1 or e.day != 1 or e <= s:
        return None
    return (e.year - s.year) * 12 + e.month - s.month


def comparison_period(kind: str, s: date, e: date, until: date | None) -> tuple[date, date, int | None] | str:
    """(начало, конец, partialDays) периода сравнения или ключ причины.
    Календарные месяцы сдвигаются на столько же месяцев, иначе период сдвигается на столько же дней; год — те же даты год назад.
    Данные кончаются раньше конца периода: берётся столько же дней от начала."""
    full = (e - s).days
    partial: int | None = None
    if until is not None and until + timedelta(days=1) < e:
        partial = (until - s).days + 1
        if partial <= 0:
            return "s_cmp_why_nodata"
    if kind == "year":
        cs, ce = shift_year(s), shift_year(e)
    else:
        k = months_of(s, e)
        cs = presets.add_months(s, -k) if k else s - timedelta(days=full)
        ce = s
    if partial is not None:
        ce = cs + timedelta(days=partial)
    return cs, ce, partial


def _path(root: Path, did: str, tid: str) -> Path:
    return root / ".local" / "dashboards" / f"{did}__{tid}.cmp.json"


def _records(root: Path, did: str, tid: str) -> dict[str, Any]:
    try:
        return dict(json.loads(_path(root, did, tid).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def _save(root: Path, did: str, tid: str, fp: str, rec: dict[str, Any]) -> None:
    allrec = _records(root, did, tid)
    allrec[fp] = rec
    if len(allrec) > KEEP_RECORDS:  # хранятся самые свежие записи
        for k in sorted(allrec, key=lambda k: allrec[k].get("at", ""))[: len(allrec) - KEEP_RECORDS]:
            allrec.pop(k, None)
    write_json_atomic(_path(root, did, tid), allrec)


def _number_column(chart: dict[str, Any], run: dict[str, Any]) -> str | None:
    ys = [y for y in chart.get("y") or [] if any(c["name"] == y for c in run["columns"])]
    if ys:
        return ys[0]
    return next((c["name"] for c in run["columns"] if c["type"] in ("integer", "decimal", "float")), None)


def _dec(v: Any) -> Decimal | None:
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(repr(v)) if isinstance(v, float) else Decimal(str(v))
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def _first(root: Path, run: dict[str, Any], column: str) -> tuple[Any, int]:
    table = rs._table(rs.parquet_path(root, run))  # noqa: SLF001
    return (table.column(column)[0].as_py() if table.num_rows == 1 else None), table.num_rows


async def refresh_tile(ctx: Any, root: Path, pdoc: dict[str, Any], dash: dict[str, Any], tile: dict[str, Any], adoc: dict[str, Any], step: dict[str, Any],
                       chain: list[dict[str, Any]], g: dict[str, list[str]], variant: Any, fps: dict[str, str], computed: set[str]) -> None:
    """Считает число сравнения и записывает с отпечатком плитки. Фильтры, отбор и провал действуют и на него."""
    cfg = tile["compare"]
    rec: dict[str, Any] = {"cfg": cfg, "at": now()}
    tile_fp = fps[step["id"]]
    if cfg["with"] == "plan":
        rec.update(_plan_record(root, cfg["plan"]))
        _save(root, dash["id"], tile["id"], tile_fp, rec)
        return
    params = dsh.effective_params(dash, tile, adoc, variant.override if variant else None)
    used = dsh.chain_used(root, adoc, chain)
    names = [n for n in used if (params.get(n) or {}).get("type") == "date_range"]
    if len(names) != 1:
        rec["reason"] = "s_cmp_why_period" if not names else "s_cmp_why_periods"
        _save(root, dash["id"], tile["id"], tile_fp, rec)
        return
    name = names[0]
    p = params[name]
    s, e = date.fromisoformat(str(p["start"])), date.fromisoformat(str(p["end"]))
    until_s = ks.data_until(root, step.get("source")) or ks.data_until(root)
    until = date.fromisoformat(until_s[:10]) if until_s else None
    got = comparison_period(cfg["with"], s, e, until)
    if isinstance(got, str):
        rec["reason"] = got
        _save(root, dash["id"], tile["id"], tile_fp, rec)
        return
    cs, ce, partial = got
    from analyst.service.live import Variant

    v2 = Variant(conds=list(variant.conds) if variant else [], drill=variant.drill if variant else None, sqls=dict(variant.sqls) if variant else {},
                 override={**(variant.override if variant else {}), name: {**p, "start": cs.isoformat(), "end": ce.isoformat()}})
    plan2, fps2, keys2 = await dsh.compute_chain(ctx, root, pdoc, dash, tile, adoc, step, chain, g, v2, variant is not None, variant is None, computed)
    dsh.mark_chain(root, adoc, step, chain, keys2)
    rec.update(period={"start": cs.isoformat(), "end": ce.isoformat()}, key=list(keys2[step["id"]]), base={"start": s.isoformat(), "end": e.isoformat()})
    if partial is not None:
        rec["partialDays"] = partial
    _save(root, dash["id"], tile["id"], tile_fp, rec)


def _plan_record(root: Path, plan: dict[str, Any]) -> dict[str, Any]:
    """План: число человека или значение шага (одна строка, одна колонка). Запоминается то, что прочитано при расчёте."""
    if "value" in plan:
        return {"planValue": plan["value"]}
    run = an.read_run(root, plan["analysisId"], plan["stepId"])
    if run is None or run.get("error"):
        return {"reason": "s_cmp_why_plan_nodata"}
    if int(run["rows"]) != 1 or len(run["columns"]) != 1 or run["columns"][0]["name"] != plan["column"]:
        return {"reason": "s_cmp_why_plan_shape"}
    col = run["columns"][0]
    value, _n = _first(root, run, col["name"])
    d = _dec(value)
    if d is None:
        return {"reason": "s_cmp_why_plan_value"}
    return {"planValue": format(d, "f"), "planUnit": col.get("unit"), "planRef": run["ref"], "planState": an.number_state(root, plan["analysisId"], plan["stepId"], run)["state"]}


# --- вид ----------------------------------------------------------------------------------------------------------------------------


def _norm_unit(u: Any) -> str | None:
    return str(u).strip().lower() if u else None


def _is_share(unit: str | None) -> bool:
    from analyst.text.svc_ru import SHARE_UNITS

    return unit in SHARE_UNITS


def _fmt(value: Decimal, unit: str | None) -> str:
    from analyst.service.util import fmt_value

    return fmt_value(value) + (f" {unit}" if unit else "")


def _label(cfg: dict[str, Any], rec: dict[str, Any] | None) -> str:
    from analyst.service.util import date_format

    if cfg["with"] == "plan":
        return str(T("s_cmp_label_plan"))
    per = (rec or {}).get("period")
    if not per:
        return str(T("s_cmp_label_year" if cfg["with"] == "year" else "s_cmp_label_prev"))
    s, e = date.fromisoformat(per["start"]), date.fromisoformat(per["end"])
    fmt = date_format()
    base = (rec or {}).get("base") or {}
    if cfg["with"] == "previous" and not (rec or {}).get("partialDays") and months_of(s, e) == 1:
        text = str(T("s_cmp_label_month", month=T(f"s_cmp_month_{s.month}"), year=s.year))
    elif cfg["with"] == "year":
        text = str(T("s_cmp_label_year_dates", start=s.strftime(fmt), end=(e - timedelta(days=1)).strftime(fmt)))
    else:
        text = str(T("s_cmp_label_dates", start=s.strftime(fmt), end=(e - timedelta(days=1)).strftime(fmt)))
    if (rec or {}).get("partialDays"):
        text += " " + str(T("s_cmp_label_partial", days=int(rec["partialDays"])))
    return text


def view(root: Path, dash: dict[str, Any], tile: dict[str, Any], st: dict[str, Any], chart: dict[str, Any]) -> dict[str, Any]:
    """`Tile.comparison`: число сравнения из записи, посчитанной при обновлении, с разностью и процентом по числу плитки сейчас."""
    cfg = tile["compare"]
    rec = _records(root, dash["id"], tile["id"]).get(st["fp"])
    out: dict[str, Any] = {"with": cfg["with"], "label": _label(cfg, rec if rec and rec.get("cfg") == cfg else None), "base": None, "display": "", "delta": None,
                           "deltaDisplay": None, "percent": None, "state": "not_checked"}

    def stop(key: str, state: str = "not_checked") -> dict[str, Any]:
        out["reason"], out["state"] = str(T(key)), state
        return out

    if rec is None or rec.get("cfg") != cfg:
        return stop("s_cmp_not_computed")
    if rec.get("reason"):
        return stop(rec["reason"])
    run = st["run"]
    if run is None or run.get("error"):
        return stop("s_cmp_why_cur_nodata")
    if chart.get("type") not in ("number", "line"):
        return stop("s_cmp_why_kind")
    column = _number_column(chart, run)
    if column is None:
        return stop("s_cmp_why_cur_value")
    col = next(c for c in run["columns"] if c["name"] == column)
    unit = col.get("unit") or None
    if chart.get("type") == "line":
        return _line(root, rec, cfg, st, chart, run, column, unit, out)
    cur_raw, n = _first(root, run, column)
    if n != 1:
        return stop("s_cmp_why_rows")
    cur = _dec(cur_raw)
    if cur is None:
        return stop("s_cmp_why_cur_value")
    if cfg["with"] == "plan":
        base, base_unit, ref = _dec(rec.get("planValue")), rec.get("planUnit"), rec.get("planRef")
        if "plan" in cfg and "analysisId" in cfg["plan"] and _norm_unit(base_unit) != _norm_unit(unit):
            return stop("s_cmp_why_units")  # единицы разные: считать разность нельзя
        if "analysisId" in cfg.get("plan", {}):
            prun = an.read_run(root, cfg["plan"]["analysisId"], cfg["plan"]["stepId"])
            if prun is None or prun.get("ref") != ref:
                return stop("s_cmp_not_computed")
        state = rec.get("planState") or "clean"
    else:
        brun = an.read_run(root, *rec["key"])
        if brun is None or brun.get("error"):
            return stop("s_cmp_not_computed")
        braw, bn = _first(root, brun, column)
        if bn != 1:
            return stop("s_cmp_why_rows")
        if braw is None:
            return stop("s_cmp_why_no_base")
        base, ref = _dec(braw), brun["ref"]
        state = an.number_state(root, rec["key"][0], rec["key"][1], brun)["state"]
    if base is None:
        return stop("s_cmp_why_base_value")
    return _numbers(out, cur, base, unit, ref, rec, state)


def _numbers(out: dict[str, Any], cur: Decimal, base: Decimal, unit: str | None, ref: str | None, rec: dict[str, Any], state: str) -> dict[str, Any]:
    delta = cur - base
    out.update(base=cell(base), display=_fmt(base, unit), delta=format(delta, "f"), state=state)
    if ref:
        out["ref"] = ref
    if rec.get("period"):
        out["period"] = rec["period"]
    if rec.get("partialDays"):
        out["partialDays"] = int(rec["partialDays"])
    sign = "+" if delta > 0 else ""
    share = _is_share(_norm_unit(unit))
    if unit == "%" or share:  # доли и проценты: разница в процентных пунктах, процента от процента нет
        pp = delta * 100 if share else delta
        out["deltaDisplay"] = f"{sign if pp > 0 else ''}{_fmt(pp, None)} {T('s_cmp_pp')}"
        out["reason"] = str(T("s_cmp_why_share"))
        return out
    out["deltaDisplay"] = f"{sign}{_fmt(delta, unit)}"
    if base == 0:
        out["reason"] = str(T("s_cmp_why_zero"))
    elif (cur < 0) != (base < 0) and cur != 0:
        out["reason"] = str(T("s_cmp_why_sign"))
    else:
        with localcontext() as c:
            c.prec = 60
            pct = (delta / abs(base) * 100).quantize(Decimal("0.000001"))
        out["percent"] = format(pct.normalize() if pct == pct.to_integral_value() else pct, "f")
    return out


def _line(root: Path, rec: dict[str, Any], cfg: dict[str, Any], st: dict[str, Any], chart: dict[str, Any], run: dict[str, Any], column: str, unit: str | None,
          out: dict[str, Any]) -> dict[str, Any]:
    """Для линии: значения прошлого периода по местам нынешнего (даты сдвигаются так же, как период)."""
    if cfg["with"] == "plan":
        out["reason"], out["state"] = str(T("s_cmp_why_kind")), "not_checked"
        return out
    brun = an.read_run(root, *rec["key"])
    x = chart.get("x") or next((c["name"] for c in run["columns"] if c["type"] in ("date", "datetime")), None)
    if brun is None or brun.get("error") or x is None or not any(c["name"] == x for c in brun["columns"]):
        out["reason"], out["state"] = str(T("s_cmp_not_computed")), "not_checked"
        return out
    cur_t, base_t = rs._table(rs.parquet_path(root, run)), rs._table(rs.parquet_path(root, brun))  # noqa: SLF001
    from analyst.service import columns as colsvc

    def read(table: Any, r: dict[str, Any], names: list[str]) -> list[list[Any]]:
        return colsvc.read(table, names, colsvc.run_tz(root, r), "window", colsvc.run_kinds(r))

    cx, cy = read(cur_t, run, [x, column])
    bx, by = read(base_t, brun, [x, column])
    sh = rec["period"]
    cur_start = date.fromisoformat(rec["base"]["start"])
    base_start = date.fromisoformat(sh["start"])
    months = months_of(cur_start, date.fromisoformat(rec["base"]["end"]))

    def at(v: Any) -> date | None:
        try:
            return date.fromisoformat(str(v)[:10])
        except ValueError:
            return None

    lookup = {at(v): y for v, y in zip(bx, by, strict=True) if at(v) is not None}
    pts: list[dict[str, Any]] = []
    for v in cx:
        d = at(v)
        if d is None:
            out["reason"], out["state"] = str(T("s_cmp_why_axis")), "not_checked"
            return out
        if cfg["with"] == "year":
            moved = shift_year(d)
        elif months:
            k = (cur_start.year - base_start.year) * 12 + cur_start.month - base_start.month
            moved = presets.add_months(date(d.year, d.month, 1), -k)
            moved = moved.replace(day=min(d.day, monthrange(moved.year, moved.month)[1]))
        else:
            moved = d - (cur_start - base_start)
        y = lookup.get(moved)
        pts.append({"x": cell(v), "y": cell(y) if y is not None else None})
    out.update(points=pts, period=sh, state=an.number_state(root, rec["key"][0], rec["key"][1], brun)["state"], ref=brun["ref"])
    if rec.get("partialDays"):
        out["partialDays"] = int(rec["partialDays"])
    out["reason"] = str(T("s_cmp_line_note"))
    return out
