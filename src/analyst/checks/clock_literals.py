"""Ч-15: литерал времени с явным смещением, не равным поясу проекта.

Пояс проекта берётся у знаний: `knowledge.project_timezone` — строка (IANA `Asia/Almaty` или смещение `+05:00`) либо
функция без аргументов. Службе достаточно добавить его обёртке знаний. Пояса нет — «не проверено», а не «чисто».
IANA-пояс переводится в смещение на дату литерала средствами DuckDB (ICU) — библиотеки часовых поясов в окружении нет.
"""

from __future__ import annotations

import functools
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.model import Model, walk_level
from analyst.text import M

_LITERAL = re.compile(
    r"^\s*(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\s*(Z|[+-]\d{2}(?::?\d{2})?)\s*$", re.IGNORECASE
)
_FIXED = re.compile(r"^(?:UTC|GMT)?\s*([+-])(\d{1,2})(?::?(\d{2}))?$", re.IGNORECASE)


def parse_offset(text: str) -> int | None:
    """Смещение в минутах: Z, +05, +0530, +05:30."""
    text = text.strip()
    if text.upper() in ("Z", "UTC", "GMT"):
        return 0
    m = _FIXED.match(text)
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    return sign * (int(m.group(2)) * 60 + int(m.group(3) or 0))


@functools.lru_cache(maxsize=256)
def _iana_offset(zone: str, instant: str) -> int | None:
    """Смещение IANA-пояса в минутах на момент `instant` (UTC, ISO): через DuckDB."""
    try:
        import duckdb

        con = duckdb.connect()
        row = con.execute(
            "SELECT epoch((CAST(? AS TIMESTAMPTZ) AT TIME ZONE ?) - CAST(? AS TIMESTAMP))", [instant + "+00", zone, instant]
        ).fetchone()
        con.close()
        return int(round(float(row[0]) / 60)) if row and row[0] is not None else None
    except Exception:  # noqa: BLE001 - не вычислилось: «не проверено»
        return None


def project_offset(kn_timezone: str | None, instant_utc: datetime) -> int | None:
    if not kn_timezone:
        return None
    fixed = parse_offset(kn_timezone)
    if fixed is not None:
        return fixed
    return _iana_offset(kn_timezone, instant_utc.strftime("%Y-%m-%d %H:%M:%S"))


def _fmt(minutes: int) -> str:
    sign = "-" if minutes < 0 else "+"
    h, mm = divmod(abs(minutes), 60)
    return f"{sign}{h:02d}:{mm:02d}"


def _literal(node: exp.Expression) -> str | None:
    while isinstance(node, (exp.Paren, exp.Cast, exp.TryCast)):
        node = node.this
    return node.this if isinstance(node, exp.Literal) and node.is_string else None


def offset_literal_issues(m: Model, tz_aware: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(предупреждения, «не проверено»). `tz_aware(m, column, scope)` — колонка хранит время с поясом."""
    warn: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    zone = m.kn.project_timezone
    for scope in m.select_scopes:
        for node, _w in walk_level(scope.expression):
            pairs: list[tuple[exp.Expression, exp.Expression]] = []
            if isinstance(node, (exp.GT, exp.GTE, exp.LT, exp.LTE, exp.EQ, exp.NEQ)):
                pairs.append((node.left, node.right))
                pairs.append((node.right, node.left))
            elif isinstance(node, exp.Between):
                pairs.append((node.this, node.args["low"]))
                pairs.append((node.this, node.args["high"]))
            for column_side, literal_side in pairs:
                col = column_side
                while isinstance(col, (exp.Paren, exp.Cast, exp.TryCast)):
                    col = col.this
                if not isinstance(col, exp.Column) or isinstance(col.this, exp.Star):
                    continue
                text = _literal(literal_side)
                match = _LITERAL.match(text) if text else None
                if match is None or tz_aware(m, col, scope) is None:
                    continue
                offset = parse_offset(match.group(3))
                if offset is None:
                    continue
                local = datetime.fromisoformat(f"{match.group(1)} {match.group(2)}")
                instant = (local - timedelta(minutes=offset)).replace(tzinfo=timezone.utc)
                want = project_offset(zone, instant)
                if want is None:
                    unknown.append({
                        "message": M("clk_zone_unknown_named" if zone else "clk_zone_unknown", text=text.strip(), offset=_fmt(offset), zone=zone or ""),
                        "fix": M("fix_clk_zone"),
                    })
                elif want != offset:
                    warn.append({
                        "message": M("clk_mismatch", text=text.strip(), offset=_fmt(offset), zone=zone, want=_fmt(want)),
                        "fix": M("fix_clk_mismatch", want=_fmt(want), zone=zone),
                    })
    return warn, unknown
