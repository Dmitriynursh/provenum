"""Единственное место, где значения колонок результата читаются из Parquet для окна, выгрузок и сверки ключей.

`to_pylist` у pyarrow для timestamptz на Windows требует базы поясов, которой там нет, и падает (ArrowInvalid). Время с поясом
переводится через DuckDB (его база поясов своя и верная: Алматы UTC+5), в поясе запуска, со смещением: `2025-01-01T00:00:00+05:00`.
Пояс берётся из записи запуска (`run["tz"]`), а не из нынешних настроек проекта: смена пояса не переписывает уже посчитанное.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa

_CON: Any = None

from analyst.service.i18n import T
from analyst.service.util import date_format, interval_words  # noqa: E402


def _con() -> Any:
    """Отдельный курсор на каждый вызов: общее соединение и общие имена таблиц при одновременных запросах путали бы данные."""
    global _CON
    if _CON is None:
        import duckdb

        _CON = duckdb.connect(":memory:")
    return _CON.cursor()


def run_tz(root: Path, run: dict[str, Any]) -> str:
    if run.get("tz"):
        return str(run["tz"])
    from analyst.service import projects as pj

    return str(pj.load_doc(root).get("timezone") or "UTC")


def _is_tz_ts(col: pa.ChunkedArray | pa.Array) -> bool:
    return pa.types.is_timestamp(col.type) and col.type.tz is not None


def _offset(seconds: int) -> str:
    sign = "+" if seconds >= 0 else "-"
    s = abs(int(seconds))
    return f"{sign}{s // 3600:02d}:{s % 3600 // 60:02d}"


def _local_rows(col: pa.ChunkedArray | pa.Array, tz: str) -> list[tuple[str | None, int | None]]:
    """(местное время текстом `YYYY-MM-DD HH:MM:SS[.ffffff]` или infinity, смещение в секундах) для каждой строки."""
    con = _con()
    arr = col.combine_chunks() if isinstance(col, pa.ChunkedArray) else col
    view = "c_in_" + uuid.uuid4().hex
    con.register(view, pa.table({"c": arr}))
    try:
        rows = con.execute(
            # драйвер записывает infinity как предел типа (9999-12-31 / 0001-01-01): слово, а не число вблизи предела
            "select case when c is null then null when epoch_us(c) >= 253402300799999999 then 'infinity' when epoch_us(c) <= -62135596800000000 then '-infinity' "
            "else cast(timezone(?, c) as varchar) end, "
            f"cast(case when c is not null and epoch_us(c) < 253402300799999999 and epoch_us(c) > -62135596800000000 then epoch(timezone(?, c)) - epoch(c) end as bigint) from {view}",
            [tz, tz],
        ).fetchall()
    finally:
        con.unregister(view)
    return [(r[0], r[1]) for r in rows]


def iso_column(col: pa.ChunkedArray | pa.Array, tz: str) -> list[str | None]:
    """Время с поясом в виде 2025-01-01T00:00:00+05:00; бесконечность — словом infinity / -infinity."""
    out: list[str | None] = []
    for text, off in _local_rows(col, tz):
        if text is None:
            out.append(None)
        elif off is None:
            out.append(text)
        else:
            out.append(text.replace(" ", "T") + _offset(off))
    return out


def naive_column(col: pa.ChunkedArray | pa.Array, tz: str) -> list[Any]:
    """Местное время без смещения (для Excel): datetime; бесконечность остаётся текстом."""
    out: list[Any] = []
    for text, off in _local_rows(col, tz):
        if text is None:
            out.append(None)
        elif off is None:
            out.append(text)
        else:
            out.append(datetime.fromisoformat(text))
    return out


def human_column(col: pa.ChunkedArray | pa.Array, tz: str) -> list[str | None]:
    """Время так, как его видит человек в таблице: 26.12.2026 04:36 (секунды — если они не нулевые)."""
    out: list[str | None] = []
    for text, off in _local_rows(col, tz):
        if text is None:
            out.append(None)
        elif off is None:
            out.append(text)
        else:
            d = datetime.fromisoformat(text)
            out.append(d.strftime(date_format() + (" %H:%M:%S" if d.second or d.microsecond else " %H:%M")))
    return out


def run_kinds(run: dict[str, Any]) -> dict[str, str]:
    return {c["name"]: str(c.get("sql_type") or "").lower() for c in run.get("columns", [])}


_INTERVAL = re.compile(
    r"^\s*(?:(-?\d+) years?)?\s*(?:(-?\d+) mons?)?\s*(?:(-?\d+) days?)?\s*(?:([+-]?\d+:\d\d:\d\d(?:\.\d+)?))?\s*$")  # интервал PostgreSQL как есть: «1 year 2 mons 3 days 04:05:06»
_WORDS = {"NaN": "s_value_nan", "Infinity": "s_value_inf", "-Infinity": "s_value_ninf"}


def _duck_text(col: pa.ChunkedArray | pa.Array) -> list[str | None]:
    """Значения, которые Python не вмещает (дата до нашей эры, год за пределами): текстом средствами DuckDB."""
    con = _con()
    arr = col.combine_chunks() if isinstance(col, pa.ChunkedArray) else col
    view = "c_in_" + uuid.uuid4().hex
    con.register(view, pa.table({"c": arr}))
    try:
        return [r[0] for r in con.execute(f"select cast(c as varchar) from {view}").fetchall()]
    finally:
        con.unregister(view)


def _fix(values: list[Any], kind: str) -> list[Any]:
    if kind.startswith("interval"):
        out = []
        for v in values:
            m = _INTERVAL.match(v) if isinstance(v, str) and v.strip() else None
            if m:
                y, mo, d, clock = (int(m.group(1) or 0), int(m.group(2) or 0), int(m.group(3) or 0), m.group(4) or "")
                out.append(interval_words(y, mo, d, clock.lstrip("+")))
            else:
                out.append(v)
        return out
    if kind.startswith(("numeric", "decimal")):
        return [T(_WORDS[v]) if isinstance(v, str) and v in _WORDS else v for v in values]
    return values


def read(table: pa.Table, names: list[str], tz: str, mode: str = "window", kinds: dict[str, str] | None = None) -> list[list[Any]]:
    """Колонки таблицы списками значений. mode: window (ISO со смещением), excel (местное datetime), text (для человека)."""
    cols: list[list[Any]] = []
    kinds = kinds or {}
    for n in names:
        col = table.column(n)
        if _is_tz_ts(col):
            cols.append({"window": iso_column, "excel": naive_column, "text": human_column}[mode](col, tz))
            continue
        try:
            values = col.to_pylist()
        except (ValueError, OverflowError, pa.ArrowInvalid):
            values = _duck_text(col)
        cols.append(_fix(values, kinds.get(n, "")))
    return cols


def search_text(col: pa.ChunkedArray, tz: str) -> pa.Array | None:
    """Колонка для поиска: то, что видит человек. Для времени с поясом — местная запись, для прочего — приведение к строке."""
    import pyarrow.compute as pc

    if _is_tz_ts(col):
        return pa.array(human_column(col, tz) , type=pa.string())
    try:
        return pc.cast(col, pa.string())
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError):
        return None
