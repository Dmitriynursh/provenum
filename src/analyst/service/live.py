"""Временный вид дашборда (`Live`): отбор щелчком и провал по дате. В файл не пишется, снимается уходом с дашборда.

Щелчок по значению графика превращается в условие на колонку таблицы (так же, как фильтр): колонка находится по происхождению колонки
результата. Посчитанное, `case`, выражение и подобное вывести нельзя — ошибка `cannot_pick` с причиной, на экране ничего не меняется.
Дата с доказанным шагом становится периодом `[начало, начало + шаг)`. Провал меняет шаг `date_trunc` на более мелкий и сужает период
плитки; шаг должен быть доказан (`dateStep`) и стоять в запросе самой плитки.

Результаты временного вида лежат отдельно (`.local/runs/_live`), их число ограничено, при открытии проекта папка очищается.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlglot import exp, parse_one
from sqlglot.optimizer.scope import Scope, build_scope

from analyst.checks.model import PARAM_PREFIX, PARAM_RE, PARAM_SUFFIX, restore_params
from analyst.service import analyses as an
from analyst.service import dashboards as dsh
from analyst.service import dfilter
from analyst.service.errors import ServiceError
from analyst.service.i18n import T

LIVE = "_live"
KEEP = 40  # сколько временных результатов хранится: старые удаляются
GRAINS = ("year", "quarter", "month", "week", "day")


def _err(code: str, key: str, **p: Any) -> ServiceError:
    return ServiceError(code, T(key, **p))


@dataclass
class Origin:
    source: str
    table: str
    column: str
    grain: str | None = None


@dataclass
class Variant:
    """Что временный вид меняет в плитке: условия отбора, провал (шаг, период)."""

    conds: list[dfilter.Cond] = field(default_factory=list)
    drill: dict[str, Any] | None = None
    sqls: dict[str, str] = field(default_factory=dict)  # шаг -> запрос с новым шагом даты
    override: dict[str, dict[str, Any]] = field(default_factory=dict)  # параметр -> новые даты

    @property
    def neutral(self) -> bool:
        return not self.conds and self.drill is None


@dataclass
class LiveCtx:
    variants: dict[str, Variant] = field(default_factory=dict)

    def of(self, tile_id: str) -> Variant | None:
        v = self.variants.get(tile_id)
        return None if v is None or v.neutral else v


# --- происхождение колонки ------------------------------------------------------------------------------------------------------


def _parse(sql: str, dialect: str) -> exp.Expression | None:
    text = PARAM_RE.sub(lambda m: f"'{PARAM_PREFIX}{m.group(1)}{PARAM_SUFFIX}'", sql)
    try:
        tree = parse_one(text, read=dialect)
    except Exception:  # noqa: BLE001
        return None
    return tree.unnest() if isinstance(tree, exp.Subquery) else tree


def _unwrap(node: exp.Expression) -> exp.Expression:
    while isinstance(node, exp.Alias | exp.Paren):
        node = node.this
    return node


def _projection(sel: exp.Select, name: str) -> tuple[exp.Expression | None, str | None]:
    """(выражение колонки `name`, имя звёздочки), если колонка берётся из `*` или `t.*`."""
    star: str | None = None
    for proj in sel.expressions:
        if isinstance(proj, exp.Star):
            star = ""
        elif isinstance(proj, exp.Column) and isinstance(proj.this, exp.Star):
            star = proj.table
        elif proj.alias_or_name.lower() == name.lower():
            return _unwrap(proj), None
    if star is not None:
        return exp.column(exp.to_identifier(name), table=exp.to_identifier(star) if star else None), None
    return None, None


def trace(sql: str, dialect: str, source: str, name: str, steps: dict[str, tuple[str, str]], depth: int = 0) -> Origin | str:
    """Таблица и колонка, из которой берётся колонка результата `name`; иначе ключ причины. `steps` — имя шага -> (запрос, источник)."""
    if depth > 8:
        return "s_pick_why_deep"
    tree = _parse(sql, dialect)
    if not isinstance(tree, exp.Select):
        return "s_pick_why_set" if tree is not None else "s_pick_why_parse"
    try:
        root = build_scope(tree)
    except Exception:  # noqa: BLE001
        root = None
    if root is None:
        return "s_pick_why_parse"
    return _trace_scope(root, dialect, source, name, steps, depth)


def _trace_scope(scope: Scope, dialect: str, source: str, name: str, steps: dict[str, tuple[str, str]], depth: int) -> Origin | str:
    sel = scope.expression
    if not isinstance(sel, exp.Select):
        return "s_pick_why_set"
    expr, _ = _projection(sel, name)
    if expr is None:
        return "s_pick_why_none"
    grain = None
    inner = expr
    while isinstance(inner, exp.Cast | exp.TryCast):
        inner = inner.this
    if isinstance(inner, exp.DateTrunc | exp.TimestampTrunc):
        unit = str(getattr(inner.args.get("unit"), "this", inner.args.get("unit")) or "").strip("'\" ").lower()
        arg = _unwrap(inner.this)
        if unit not in GRAINS or not isinstance(arg, exp.Column):
            return "s_pick_why_calc"
        grain, expr = unit, arg
    expr = _unwrap(expr)
    if not isinstance(expr, exp.Column) or isinstance(expr.this, exp.Star):
        return "s_pick_why_calc"  # выражение, агрегат или посчитанное значение
    qual = expr.table.lower() if expr.table else ""
    sources = {k.lower(): v for k, v in scope.sources.items()}
    if not qual:
        if len(sources) != 1:
            return "s_pick_why_ambiguous"
        qual = next(iter(sources))
    src = sources.get(qual)
    if src is None:
        return "s_pick_why_ambiguous"
    col = expr.name
    got: Origin | str
    if isinstance(src, Scope):
        got = _trace_scope(src, dialect, source, col, steps, depth + 1)
    else:
        tname = src.name.lower()
        db = src.args.get("db")
        if dialect == "duckdb" and tname in steps:
            ssql, ssrc = steps[tname]
            got = trace(ssql, "duckdb" if ssrc == "local" else "postgres", ssrc, col, steps, depth + 1)
        elif dialect == "duckdb":
            got = Origin("local", tname, col.lower()) if db is None or db.name.lower() == "main" else "s_pick_why_calc"
        else:
            got = Origin(source, f"{db.name.lower()}.{tname}" if db is not None else f"public.{tname}", col.lower())
    if isinstance(got, str):
        return got
    if grain is not None:
        if got.grain is not None:
            return "s_pick_why_calc"
        got = Origin(got.source, got.table, got.column, grain)
    return got


def next_start(day: date, grain: str) -> date:
    if grain == "day":
        return day + timedelta(days=1)
    if grain == "week":
        return day + timedelta(days=7)
    months = {"month": 1, "quarter": 3, "year": 12}[grain]
    m = day.month - 1 + months
    return date(day.year + m // 12, m % 12 + 1, 1)


def _as_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# --- щелчки и провал --------------------------------------------------------------------------------------------------------------


def _tile(dash: dict[str, Any], tid: str) -> dict[str, Any]:
    t = next((x for x in dash["tiles"] if x["id"] == tid and dsh.is_step(x)), None)
    if t is None:
        raise _err("not_found", "s_live_no_tile")
    return t


def _steps_of(root: Path, adoc: dict[str, Any]) -> dict[str, tuple[str, str]]:
    return {s["name"].lower(): (an.sql_of(root, adoc["id"], s), str(s.get("source") or "")) for s in adoc["steps"] if s.get("kind") == "sql"}


def origin_of_tile(root: Path, dash: dict[str, Any], tile: dict[str, Any], column: str) -> tuple[Origin | str, dict[str, Any] | None]:
    """(происхождение колонки результата плитки либо ключ причины, колонка результата)."""
    st = dsh.status(root, dash, tile)
    run = st["run"]
    if run is None or run.get("error"):
        return "s_pick_why_nodata", None
    col = next((c for c in run["columns"] if c["name"] == column), None)
    if col is None:
        return "s_pick_why_nocol", None
    if col.get("hidden"):
        return "s_pick_why_hidden", col
    step = st["step"]
    got = trace(an.sql_of(root, st["adoc"]["id"], step), an.step_dialect(step), str(step.get("source") or ""), column, _steps_of(root, st["adoc"]))
    if isinstance(got, Origin) and (got.source.lower(), got.table.removeprefix("main."), got.column) in dfilter.hidden_columns(root):
        return "s_pick_why_hidden", col
    if isinstance(got, Origin) and got.grain is not None and col.get("dateStep") != got.grain:
        return "s_pick_why_step", col  # шаг не доказан: по значениям не угадываем
    return got, col


def pick_conds(root: Path, dash: dict[str, Any], picks: list[dict[str, Any]]) -> list[tuple[str, dfilter.Cond]]:
    """Условия из щелчков: (плитка щелчка, условие). Вывести нельзя — `cannot_pick` с причиной."""
    merged: dict[tuple[str, str, str, str, str], tuple[str, list[Any]]] = {}
    out: list[tuple[str, dfilter.Cond]] = []
    for pk in picks:
        tile = _tile(dash, pk["tile"])
        got, _col = origin_of_tile(root, dash, tile, pk["column"])
        if isinstance(got, str):
            raise _err("cannot_pick", "s_pick_cannot", why=T(got))
        if got.grain is not None:
            d = _as_date(pk.get("value"))
            if d is None:
                raise _err("cannot_pick", "s_pick_cannot", why=T("s_pick_why_value"))
            key = (pk["tile"], got.source.lower(), got.table, got.column, "range")
            merged.setdefault(key, (pk["tile"], []))[1].append((d.isoformat(), next_start(d, got.grain).isoformat()))
        else:
            key = (pk["tile"], got.source.lower(), got.table, got.column, "in")
            merged.setdefault(key, (pk["tile"], []))[1].append(pk.get("value"))
    for (tid, src, table, column, op), (_t, vals) in merged.items():
        if op == "in":
            out.append((tid, dfilter.Cond(dfilter.PICK, src, table, column, tuple(dict.fromkeys(vals, None)), "", "in")))
        else:
            for lo, hi in dict.fromkeys(vals):
                out.append((tid, dfilter.Cond(dfilter.PICK, src, table, column, (lo, hi), "", "range")))
    return out


def drill_for(root: Path, dash: dict[str, Any], tile: dict[str, Any], ref: dict[str, Any]) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    """(запросы с новым шагом даты, новые даты параметров) для провала плитки."""
    grain = ref["grain"]
    start, end = _as_date(ref["start"]), _as_date(ref["end"])
    if grain not in GRAINS or start is None or end is None or end <= start:
        raise _err("cannot_drill", "s_drill_bad")
    st = dsh.status(root, dash, tile)
    run, step, adoc = st["run"], st["step"], st["adoc"]
    if run is None or run.get("error"):
        raise _err("cannot_drill", "s_drill_nodata")
    proven = {c["dateStep"] for c in run["columns"] if c.get("dateStep")}
    if len(proven) != 1:
        raise _err("cannot_drill", "s_drill_nostep")
    old = next(iter(proven))
    if old not in GRAINS or GRAINS.index(grain) <= GRAINS.index(old):
        raise _err("cannot_drill", "s_drill_finer", old=old, grain=grain)
    sql = an.sql_of(root, adoc["id"], step)
    dialect = an.step_dialect(step)
    tree = _parse(sql, dialect)
    if tree is None:
        raise _err("cannot_drill", "s_drill_parse")
    n = 0
    for node in tree.find_all(exp.DateTrunc, exp.TimestampTrunc):
        unit = str(getattr(node.args.get("unit"), "this", node.args.get("unit")) or "").strip("'\" ").lower()
        if unit == old:
            node.set("unit", exp.Literal.string(grain) if isinstance(node.args.get("unit"), exp.Literal) else exp.var(grain))
            n += 1
    if n == 0:
        raise _err("cannot_drill", "s_drill_not_here")  # шаг даты задан не запросом этой плитки
    new_sql = restore_params(tree.sql(dialect=dialect))
    params = dsh.effective_params(dash, tile, adoc)
    chain, _g = dsh.chain_steps(root, adoc, step)
    over: dict[str, dict[str, Any]] = {}
    for name in dsh.chain_used(root, adoc, chain):
        p = params.get(name)
        if p and p.get("type") == "date_range":
            lo = max(date.fromisoformat(str(p["start"])), start)
            hi = min(date.fromisoformat(str(p["end"])), end)
            if hi <= lo:
                raise _err("cannot_drill", "s_drill_outside")
            over[name] = {**p, "start": lo.isoformat(), "end": hi.isoformat()}
    if not over:
        raise _err("cannot_drill", "s_drill_noperiod")  # период не задан параметром: сужать нечего
    return {step["id"]: new_sql}, over


def build(root: Path, dash: dict[str, Any], live: dict[str, Any] | None) -> LiveCtx:
    ctx = LiveCtx()
    if not live:
        return ctx
    for tid, cond in pick_conds(root, dash, list(live.get("picks") or [])):
        for t in dash["tiles"]:
            if t["id"] != tid and dsh.is_step(t):  # щелчок отбирает остальные плитки, не свою
                ctx.variants.setdefault(t["id"], Variant()).conds.append(cond)
    for tid, ref in (live.get("drill") or {}).items():
        tile = _tile(dash, tid)
        sqls, over = drill_for(root, dash, tile, ref)
        v = ctx.variants.setdefault(tid, Variant())
        v.drill, v.sqls, v.override = {"grain": ref["grain"], "start": ref["start"], "end": ref["end"]}, sqls, over
    return ctx


# --- хранение временных результатов -------------------------------------------------------------------------------------------------


def live_key(fp: str) -> tuple[str, str]:
    return LIVE, f"c_{fp}"


def trim(root: Path, keep: int = KEEP, fresh: set[str] | None = None) -> None:
    """Временных результатов не больше `keep`: старые удаляются вместе с файлами данных. `fresh` — то, что посчитано или понадобилось сейчас: не удаляется."""
    base = root / ".local" / "runs" / LIVE
    if not base.is_dir():
        return
    files = sorted(base.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files[keep:]:
        if p.stem not in (fresh or ()):
            _drop(root, p)


def _drop(root: Path, p: Path) -> None:
    try:
        run = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        run = {}
    if run.get("executorRef") and run.get("sourceId"):
        (root / ".local" / "results" / str(run["sourceId"]) / f"{run['executorRef']}.parquet").unlink(missing_ok=True)
    idx = root / ".local" / "runs" / "index.json"
    if run.get("ref") and idx.is_file():
        try:
            data = json.loads(idx.read_text(encoding="utf-8"))
            if data.pop(run["ref"], None) is not None:
                idx.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except (OSError, ValueError):
            pass
    p.unlink(missing_ok=True)


def cleanup(root: Path) -> None:
    """При открытии проекта временных результатов не остаётся."""
    base = root / ".local" / "runs" / LIVE
    if not base.is_dir():
        return
    for p in base.glob("*.json"):
        _drop(root, p)
    shutil.rmtree(base, ignore_errors=True)
