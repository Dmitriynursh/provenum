"""Быстрые периоды (`Preset`): служба считает даты по поясу проекта. Конец периода не входит.

Параметр дашборда помнит, каким быстрым периодом выбран («этот месяц»). Даты пересчитываются только по кнопке «Обновить»
(`dashboard.refresh` без временного вида); открытие дашборда и просмотр даты не меняют.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from analyst.service import projects as pj
from analyst.service.errors import ServiceError
from analyst.service.i18n import T

IDS = ("today", "yesterday", "last_7", "last_30", "this_month", "prev_month", "this_quarter", "prev_quarter", "this_year", "prev_year", "last_12_months")


def today_of(root: Path) -> date:
    forced = os.environ.get("PROVENUM_TEST_TODAY")  # только в тестах: дата «сегодня»
    if forced:
        return date.fromisoformat(forced)
    return today_in(str(pj.load_doc(root).get("timezone") or "UTC"))


def today_in(tz: str) -> date:
    try:  # база часовых поясов — у DuckDB (в Windows своей базы у Python нет)
        import duckdb

        con = duckdb.connect(":memory:")
        try:
            return con.execute("select cast(timezone(?, now()) as date)", [tz]).fetchone()[0]
        finally:
            con.close()
    except Exception:  # noqa: BLE001 - пояс не нашёлся: честно по UTC
        return datetime.now(timezone.utc).date()


def add_months(d: date, n: int) -> date:
    m = d.year * 12 + d.month - 1 + n
    return date(m // 12, m % 12 + 1, 1)


def period_of(preset: str, today: date) -> tuple[date, date]:
    """(начало, конец) периода; конец не входит. `this_*` — с начала отрезка по сегодня включительно, `last_N` — N дней по сегодня включительно,
    `last_12_months` — двенадцать полных месяцев перед нынешним."""
    tomorrow = today + timedelta(days=1)
    month = date(today.year, today.month, 1)
    quarter = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    if preset == "today":
        return today, tomorrow
    if preset == "yesterday":
        return today - timedelta(days=1), today
    if preset == "last_7":
        return today - timedelta(days=6), tomorrow
    if preset == "last_30":
        return today - timedelta(days=29), tomorrow
    if preset == "this_month":
        return month, tomorrow
    if preset == "prev_month":
        return add_months(month, -1), month
    if preset == "this_quarter":
        return quarter, tomorrow
    if preset == "prev_quarter":
        return add_months(quarter, -3), quarter
    if preset == "this_year":
        return date(today.year, 1, 1), tomorrow
    if preset == "prev_year":
        return date(today.year - 1, 1, 1), date(today.year, 1, 1)
    if preset == "last_12_months":
        return add_months(month, -12), month
    raise ServiceError("bad_request", T("s_preset_bad", preset=str(preset)[:40]))


def listing(root: Path) -> dict[str, Any]:
    today = today_of(root)
    return {"presets": [{"id": i, "start": period_of(i, today)[0].isoformat(), "end": period_of(i, today)[1].isoformat()} for i in IDS], "today": today.isoformat()}


def recount(ctx: Any, root: Path, dash: dict[str, Any]) -> dict[str, Any]:
    """Даты быстрых периодов параметров дашборда по сегодняшнему дню. Изменилось — записывается в файл дашборда (одно изменение, отменяется)."""
    from analyst.service import dashboards as dsh

    today = today_of(root)
    changed = False
    for name, p in dash["params"].items():
        if p.get("type") == "date_range" and p.get("preset"):
            lo, hi = period_of(p["preset"], today)
            if (p.get("start"), p.get("end")) != (lo.isoformat(), hi.isoformat()):
                p["start"], p["end"] = lo.isoformat(), hi.isoformat()
                changed = True
    if changed:
        from analyst.service.i18n import T as _T

        dsh.save(ctx, root, dash, _T("s_preset_label", title=dash["title"]))
        ctx.emit({"type": "dashboard.changed", "project": str(root), "dashboard": dash["id"]})
    return dash
