"""Главное число для списков (карточки анализов и дашбордов): читает готовые результаты, к базе не обращается.

Анализ: первая ссылка на число в первом текстовом шаге, иначе число первого шага вида number, иначе нет. Дашборд: первая плитка number.
Показ и состояние те же, что у паспорта и шага; устаревшее никогда не clean. Ряд для мини-графика берётся только из готового результата
с датой и ТОЙ ЖЕ величиной (то же имя колонки и та же единица), не больше 24 точек по порядку времени; сомнение — ряда нет.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from analyst.checks.shape import YEAR_NAME
from analyst.service.i18n import unit_name
from analyst.service import analyses as an
from analyst.service import columns as colsvc
from analyst.service import knowledge_svc as ks
from analyst.service import results as rs
from analyst.service.util import fmt_value

SPARK_MAX = 24
NUMERIC = ("integer", "decimal", "float")
REF_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def _value(root: Path, run: dict[str, Any], column: str, row: int = 0) -> Any:
    table = rs._table(rs.parquet_path(root, run))  # noqa: SLF001
    if not 0 <= row < table.num_rows:
        raise IndexError(row)
    return colsvc.read(table.slice(row, 1), [column], colsvc.run_tz(root, run), "window", colsvc.run_kinds(run))[0][0]


def _column(run: dict[str, Any], name: str) -> dict[str, Any] | None:
    return next((c for c in run["columns"] if c["name"] == name), None)


def _number(v: Any) -> bool:
    return isinstance(v, int | float | Decimal) and not isinstance(v, bool)


def _display(value: Any, unit: str | None) -> str:
    return fmt_value(value) + (f" {unit_name(unit)}" if unit else "")


def guard_state(state: str, stale: bool) -> str:
    """Устаревшее число никогда не «чисто»: человек видит, что оно не пересчитано."""
    return "not_checked" if stale and state in ("clean", "accepted") else state


def _span_end(d: date, step: str) -> date:
    """Первый день после отрезка, который начинается в `d`."""
    if step == "week":
        return d + timedelta(days=7)
    m = d.month - 1 + {"month": 1, "quarter": 3, "year": 12}[step]
    return date(d.year + m // 12, m % 12 + 1, 1)


def _complete(root: Path, pts: list[tuple[Any, Any]], col: dict[str, Any], params: dict[str, Any]) -> list[tuple[Any, Any]]:
    """Без неполных отрезков в конце: неделя с одним днём данных выглядела бы обвалом. Шаг только доказанный (`dateStep`)."""
    step = col.get("dateStep")
    if step not in ("week", "month", "quarter", "year"):
        return pts
    ends = []
    if until := ks.data_until(root):
        ends.append(date.fromisoformat(until[:10]) + timedelta(days=1))
    for p in params.values():
        v = p.get("value") if isinstance(p, dict) and p.get("type") == "date_range" else None
        if isinstance(v, dict) and v.get("end"):
            ends.append(date.fromisoformat(str(v["end"])[:10]))  # конец периода не входит
    if not ends:
        return pts
    limit = min(ends)
    while pts and _span_end(pts[-1][0].date() if isinstance(pts[-1][0], datetime) else pts[-1][0], step) > limit:
        pts = pts[:-1]
    return pts


def _spark(root: Path, aid: str, steps: list[dict[str, Any]], column: str, unit: str | None, skip: str) -> list[float] | None:
    """Ряд той же величины по времени: другой шаг того же анализа с датой и колонкой того же имени и единицы."""
    for st in steps:
        if st["id"] == skip or st.get("kind") != "sql":
            continue
        run = an.read_run(root, aid, st["id"])
        if not run or run.get("error") or run.get("truncated"):
            continue
        col = _column(run, column)
        dates = [c for c in run["columns"] if c["type"] in ("date", "datetime")]
        if col is None or col["type"] not in NUMERIC or len(dates) != 1 or (col.get("unit") or None) != (unit or None):
            continue
        stale, _ = rs.stale_of(root, aid, st["id"])
        if stale or an.number_state(root, aid, st["id"], run)["state"] in ("blocked", "not_checked"):
            continue
        try:
            table = rs._table(rs.parquet_path(root, run))  # noqa: SLF001
            ds = table.column(dates[0]["name"]).to_pylist()
            vs = table.column(column).to_pylist()
        except Exception:  # noqa: BLE001
            continue
        pts = sorted((d, v) for d, v in zip(ds, vs, strict=True) if isinstance(d, date | datetime) and d is not None)
        if len({d for d, _ in pts}) != len(pts) or len(pts) < 2 or any(v is None or not _number(v) for _, v in pts):
            continue  # повтор даты или пропуск: ряд не однозначен
        pts = _complete(root, pts, dates[0], an.load(root, aid)["params"])
        if len(pts) < 2:
            continue
        return [float(v) for _, v in pts[-SPARK_MAX:]]
    return None


def of_analysis(root: Path, doc: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any] | None:
    """`steps` — готовые представления шагов (состояние и устаревание уже посчитаны)."""
    aid = doc["id"]
    by_id = {s["id"]: s for s in steps}
    first_text = next((s for s in doc["steps"] if s["kind"] == "text"), None)
    try:
        if first_text is not None:
            refs = first_text.get("refs") or {}
            for name in [*REF_RE.findall(first_text.get("text", "")), *refs]:
                r = refs.get(name)
                if not r or not _speaks(str(r.get("column") or "")):
                    continue
                got = _from_ref(root, aid, r, doc)
                if got is not None:
                    return got
                break  # первая ссылка не читается: другую вместо неё не подставляем
        for s in doc["steps"]:
            ch = s.get("chart") or {}
            if s["kind"] == "sql" and ch.get("type") == "number":
                v = by_id.get(s["id"]) or {}
                run = an.read_run(root, aid, s["id"])
                if run and not run.get("error") and run.get("rows"):
                    return _make(root, aid, run, (ch.get("y") or [run["columns"][0]["name"]])[0], s.get("title") or s["name"], v.get("state", "not_checked"), bool(v.get("stale")), steps)
                return None
    except Exception:  # noqa: BLE001 - список не должен ломаться из-за одного непрочитанного результата
        return None
    return None


def _speaks(column: str) -> bool:
    """Номер, код и год главным числом не бывают: «2 022» или сумма номеров человеку ничего не говорят."""
    from analyst.knowledge.semantics import NOT_MEASURE_NAME

    return not NOT_MEASURE_NAME.search(column) and not YEAR_NAME.search(column)


def _from_ref(root: Path, aid: str, r: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any] | None:
    raid, rsid = an.locate(root, r["result"])
    run = an.read_run(root, raid, rsid)
    if not run or run.get("error"):
        return None
    table = rs._table(rs.parquet_path(root, run))  # noqa: SLF001
    row = rs.find_row(table, dict(r.get("key") or {}), colsvc.run_tz(root, run)) if r.get("key") else 0
    step = next((s for s in an.load(root, raid)["steps"] if s["id"] == rsid), None) if not raid.startswith("_") else None
    title = (step or {}).get("title") or r["column"]
    state = an.number_state(root, raid, rsid, run)["state"]
    stale, _ = rs.stale_of(root, raid, rsid)
    steps = an.load(root, raid)["steps"] if not raid.startswith("_") else []
    return _make(root, raid, run, r["column"], title, state, stale, steps, row, rsid)


def _make(root: Path, aid: str, run: dict[str, Any], column: str, label: str, state: str, stale: bool, steps: list[dict[str, Any]],
          row: int = 0, sid: str | None = None) -> dict[str, Any] | None:
    col = _column(run, column)
    if col is None or col["type"] not in NUMERIC or not _speaks(column):
        return None
    value = _value(root, run, column, row)
    if value is None or not _number(value):
        return None
    unit = col.get("unit") or None
    out: dict[str, Any] = {"display": _display(value, unit), "label": label, "state": guard_state(state, stale)}
    sp = _spark(root, aid, steps, column, unit, sid or "") if steps else None
    if sp:
        out["spark"] = sp
    return out


def of_dashboard(root: Path, dash: dict[str, Any], tiles: list[dict[str, Any]]) -> dict[str, Any] | None:
    """`tiles` — готовые представления плиток."""
    try:
        for t, raw in zip(tiles, dash["tiles"], strict=False):
            if t["chart"].get("type") != "number":
                continue
            if not t.get("result"):
                return None
            from analyst.service import dashboards as dsh

            st = dsh.status(root, dash, raw)
            run = st["run"]
            if run is None or run.get("error"):
                return None
            column = (t["chart"].get("y") or [run["columns"][0]["name"]])[0]
            got = _make(root, "_dash", run, column, t["title"], t["state"], bool(t["stale"]), [])
            if got is None:
                return None
            sp = _dash_spark(root, dash, tiles, column, (_column(run, column) or {}).get("unit") or None, t["id"])
            if sp:
                got["spark"] = sp
            return got
    except Exception:  # noqa: BLE001
        return None
    return None


def _dash_spark(root: Path, dash: dict[str, Any], tiles: list[dict[str, Any]], column: str, unit: str | None, skip: str) -> list[float] | None:
    from analyst.service import dashboards as dsh

    for t, raw in zip(tiles, dash["tiles"], strict=False):
        if t["id"] == skip or not t.get("result") or t["stale"] or t["state"] in ("blocked", "not_checked"):
            continue
        run = dsh.status(root, dash, raw)["run"]
        if not run or run.get("error") or run.get("truncated"):
            continue
        col = _column(run, column)
        dates = [c for c in run["columns"] if c["type"] in ("date", "datetime")]
        if col is None or col["type"] not in NUMERIC or len(dates) != 1 or (col.get("unit") or None) != (unit or None):
            continue
        table = rs._table(rs.parquet_path(root, run))  # noqa: SLF001
        pts = sorted((d, v) for d, v in zip(table.column(dates[0]["name"]).to_pylist(), table.column(column).to_pylist(), strict=True) if d is not None)
        if len({d for d, _ in pts}) != len(pts) or len(pts) < 2 or any(v is None or not _number(v) for _, v in pts):
            continue
        pts = _complete(root, pts, dates[0], dash.get("params") or {})
        if len(pts) < 2:
            continue
        return [float(v) for _, v in pts[-SPARK_MAX:]]
    return None
