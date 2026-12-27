from __future__ import annotations

import re
import threading
import unicodedata
from analyst.service.i18n import T
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_z(value: Any) -> str:
    """Все отметки времени для окна: UTC, 2026-12-26T03:28:00Z."""
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_ZONES: set[str] | None = None


def known_timezone(name: str) -> bool:
    """Имя IANA из базы часовых поясов DuckDB (в Windows своей базы у Python нет)."""
    global _ZONES
    if _ZONES is None:
        import duckdb

        con = duckdb.connect(":memory:")
        _ZONES = {r[0] for r in con.execute("select name from pg_timezone_names()").fetchall()}
        con.close()
    return name in _ZONES


_TZ_CON: Any = None
_TZ_LOCK = threading.Lock()


def date_format() -> str:
    """Вид даты для человека: 26.12.2026 по-русски, 2026-12-26 по-английски."""
    from analyst.service import i18n

    return "%d.%m.%Y" if i18n.lang() == "ru" else "%Y-%m-%d"


def fmt_value(v: Any) -> str:
    """Число для человека по правилам языка: 1 234,56 / 1,234.56."""
    from analyst.report import format_value
    from analyst.service import i18n

    text = format_value(v)
    return text if i18n.lang() == "ru" else text.replace(",", "\x00").replace(" ", ",").replace("\x00", ".")


def local_text(value: Any, tz: str) -> str:
    """Время для человека в поясе проекта: 26.12.2026 04:36 (из UTC-отметки службы)."""
    global _TZ_CON
    if value in (None, ""):
        return ""
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        with _TZ_LOCK:
            if _TZ_CON is None:
                import duckdb

                _TZ_CON = duckdb.connect(":memory:")
        row = _TZ_CON.cursor().execute("select strftime(timezone(?, ?::timestamptz), ?)", [tz, dt.astimezone(timezone.utc).isoformat(), date_format() + " %H:%M"]).fetchone()
        return row[0]
    except Exception:  # noqa: BLE001 - пояс не нашёлся: честно в UTC
        return dt.astimezone(timezone.utc).strftime(date_format() + " %H:%M") + " UTC"


def slug(text: str, fallback: str = "item") -> str:
    """Имя для файла или идентификатора: буквы любого языка, цифры, дефис."""
    s = unicodedata.normalize("NFKC", text).strip().lower()
    s = re.sub(r"[^\w]+", "-", s, flags=re.UNICODE).strip("-_")
    return s[:48] or fallback


from analyst.text.translit import RU_TRANSLIT as _TR  # noqa: E402


def ident(text: str, fallback: str = "step") -> str:
    """Латинское имя шага (имя таблицы для местных расчётов): буквы, цифры, _, не с цифры."""
    s = "".join(_TR.get(ch, ch) for ch in unicodedata.normalize("NFKC", text).lower())
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")[:40]
    if not s:
        return fallback
    return s if not s[0].isdigit() else "s_" + s


def folder_name(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ")
    return s[:80] or T("s_project_default_name")


def unique(base: str, taken: set[str]) -> str:
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def interval_words(years: int = 0, months: int = 0, days: int = 0, clock: str = "") -> str:
    """Интервал для человека без потерь: «1 мес. 2 дн. 03:00:00». Месяцы и дни не пересчитываются друг в друга."""
    parts = []
    if years:
        parts.append(T("s_interval_year", n=years))
    if months:
        parts.append(T("s_interval_mon", n=months))
    if days:
        parts.append(T("s_interval_day", n=days))
    if clock and clock != "00:00:00":
        parts.append(clock)
    return " ".join(parts) or "00:00:00"


def interval_text(v: timedelta) -> str:
    h, m, sec = v.seconds // 3600, v.seconds % 3600 // 60, v.seconds % 60
    frac = f".{v.microseconds:06d}".rstrip("0") if v.microseconds else ""
    return interval_words(0, 0, v.days, f"{h:02d}:{m:02d}:{sec:02d}{frac}")


def cell(v: Any) -> Any:
    """Значение ячейки для окна: точные числа и даты строкой, большие целые тоже."""
    if v is None or isinstance(v, bool | str):
        return v
    if isinstance(v, int):
        return v if abs(v) < 2**53 else str(v)
    if isinstance(v, float):
        if v != v:
            return T("s_value_nan")
        if v in (float("inf"), float("-inf")):
            return T("s_value_inf") if v > 0 else T("s_value_ninf")
        return v
    if isinstance(v, timedelta):
        return interval_text(v)
    if hasattr(v, "months") and hasattr(v, "days") and hasattr(v, "nanoseconds"):  # интервал Arrow: месяцы, дни, наносекунды
        secs = int(v.nanoseconds // 1_000_000_000)
        return interval_words(0, int(v.months), int(v.days), f"{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}")
    if isinstance(v, list | tuple):
        return "[" + ", ".join(str(T("s_value_empty")) if x is None else (str(cell(x)) if not isinstance(x, str) else x) for x in v) + "]"
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, datetime):
        return v.isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, bytes | bytearray | memoryview):
        return f"bytes({len(v)})"
    return str(v)


# Windows -> IANA для самых частых поясов (полная таблица CLDR в Python не поставляется); остальные ищутся по смещению
_WIN_ZONES = {
    "UTC": "UTC", "Greenwich Standard Time": "Atlantic/Reykjavik", "GMT Standard Time": "Europe/London", "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest", "Romance Standard Time": "Europe/Paris", "Central European Standard Time": "Europe/Warsaw",
    "E. Europe Standard Time": "Europe/Chisinau", "FLE Standard Time": "Europe/Kyiv", "GTB Standard Time": "Europe/Bucharest", "Russian Standard Time": "Europe/Moscow",
    "Belarus Standard Time": "Europe/Minsk", "Turkey Standard Time": "Europe/Istanbul", "Israel Standard Time": "Asia/Jerusalem", "Arab Standard Time": "Asia/Riyadh",
    "Arabian Standard Time": "Asia/Dubai", "Georgian Standard Time": "Asia/Tbilisi", "Caucasus Standard Time": "Asia/Yerevan", "Azerbaijan Standard Time": "Asia/Baku",
    "Ekaterinburg Standard Time": "Asia/Yekaterinburg", "West Asia Standard Time": "Asia/Tashkent", "Central Asia Standard Time": "Asia/Almaty",
    "Qyzylorda Standard Time": "Asia/Qyzylorda", "West Kazakhstan Standard Time": "Asia/Aqtobe", "Astana Standard Time": "Asia/Almaty", "N. Central Asia Standard Time": "Asia/Novosibirsk",
    "India Standard Time": "Asia/Kolkata", "China Standard Time": "Asia/Shanghai", "Tokyo Standard Time": "Asia/Tokyo", "Korea Standard Time": "Asia/Seoul",
    "Singapore Standard Time": "Asia/Singapore", "SE Asia Standard Time": "Asia/Bangkok", "AUS Eastern Standard Time": "Australia/Sydney", "New Zealand Standard Time": "Pacific/Auckland",
    "Eastern Standard Time": "America/New_York", "Central Standard Time": "America/Chicago", "Mountain Standard Time": "America/Denver", "Pacific Standard Time": "America/Los_Angeles",
    "Alaskan Standard Time": "America/Anchorage", "Hawaiian Standard Time": "Pacific/Honolulu", "Canada Central Standard Time": "America/Regina", "E. South America Standard Time": "America/Sao_Paulo",
    "Egypt Standard Time": "Africa/Cairo", "South Africa Standard Time": "Africa/Johannesburg", "W. Central Africa Standard Time": "Africa/Lagos",
}


def computer_timezone() -> tuple[str, bool]:
    """Пояс этого компьютера как имя IANA и признак «определён». Не определился — ("UTC", False): вызывающий делает пометку."""
    import os
    import sys

    forced = os.environ.get("PROVENUM_TEST_WINDOWS_ZONE")
    key = forced
    if key is None and sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation") as k:
                key = str(winreg.QueryValueEx(k, "TimeZoneKeyName")[0])
        except OSError:
            key = None
    if key is None:
        env = os.environ.get("TZ", "")
        return (env, True) if env and known_timezone(env) else ("UTC", False)
    name = _WIN_ZONES.get(key)
    if name and known_timezone(name):
        return name, True
    return "UTC", False


def in_language(value: Any) -> Any:
    """Тексты каталога (M), подготовленные при расчёте, показываются на нынешнем языке программы, а не на языке по умолчанию."""
    from analyst.service import i18n
    from analyst.text import M

    if isinstance(value, M):
        return i18n.text(value)
    if isinstance(value, dict):
        return {k: in_language(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [in_language(v) for v in value]
    return value
