"""Вид графика (`Chart`, `Chart.look`): строгая проверка при записи и мягкое чтение старых файлов.

Вид никогда не меняет число. Здесь только то, что можно проверить без данных, плюс проверка по колонкам результата, если они известны:
единица колонки решает, можно ли показывать проценты и писать свою единицу.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from analyst.service.errors import ServiceError
from analyst.service.i18n import T
from analyst.text.svc_ru import SHARE_UNITS

OLD_TYPES = ("number", "line", "bar", "stacked", "area", "scatter", "pie", "table", "heat")
NEW_TYPES = ("pivot", "combo", "funnel", "waterfall", "histogram", "map")
TYPES = OLD_TYPES + NEW_TYPES
SORTS = ("query", "value_desc", "value_asc", "label")
COLORS = tuple(f"c{i}" for i in range(1, 9))
LABELS = ("none", "last", "all")
LEGENDS = ("auto", "bottom", "right", "none")
SCALES = ("auto", "none", "thousand", "million", "billion")
OPS = ("gt", "gte", "lt", "lte", "between")
TONES = ("good", "warn", "bad", "accent")
ZERO_TYPES = ("bar", "stacked", "area", "waterfall", "combo", "histogram")  # у них ноль на оси обязателен
CHART_KEYS = ("type", "x", "key", "y", "series", "limit", "other", "sort", "lines", "total", "bins", "place", "lat", "lon", "rows", "cols", "look")
LOOK_KEYS = ("colors", "names", "labels", "legend", "xTitle", "yTitle", "yMin", "yMax", "format", "horizontal", "goal", "rules", "shade")


def _bad(path: str, key: str, **params: Any) -> ServiceError:
    return ServiceError("bad_request", T("s_look_bad", path=path, why=T(key, **params)), T("s_look_fix"))


def dec(value: Any, path: str) -> Decimal:
    """Число десятичной строкой: ни числа JSON (теряет знаки), ни NaN, ни бесконечности."""
    if not isinstance(value, str) or not value.strip():
        raise _bad(path, "s_look_dec")
    try:
        d = Decimal(value.strip())
    except InvalidOperation:
        raise _bad(path, "s_look_dec") from None
    if not d.is_finite():
        raise _bad(path, "s_look_dec")
    return d


def _text(value: Any, path: str, limit: int = 80) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise _bad(path, "s_look_text", n=limit)
    return value


def _enum(value: Any, allowed: tuple[str, ...], path: str) -> None:
    if value not in allowed or not isinstance(value, str):
        raise _bad(path, "s_look_enum", values=", ".join(allowed))


def _only(obj: Any, allowed: tuple[str, ...], path: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise _bad(path, "s_look_obj")
    for k in obj:
        if k not in allowed:
            raise _bad(f"{path}.{k}", "s_look_unknown")
    return obj


def known_units(chart: dict[str, Any], columns: list[dict[str, Any]] | None) -> tuple[bool, set[str]]:
    """(колонки результата известны, единицы величин графика). Единица пустая — не входит."""
    if columns is None:
        return False, set()
    by = {c["name"]: c for c in columns}
    names = [*(chart.get("y") or []), *(chart.get("lines") or [])]
    return True, {str(by[n]["unit"]).strip().lower() for n in names if n in by and by[n].get("unit")}


def check_chart(chart: dict[str, Any], columns: list[dict[str, Any]] | None = None, *, from_model: bool = False) -> dict[str, Any]:
    """Проверяет график и возвращает его в виде для записи. `columns` — колонки последнего результата шага (если он был).
    `from_model`: старые ответы модели проходят как раньше (любой `sort` читается как `query`), а новых видов и вида оформления модель не задаёт."""
    c = _only(chart, CHART_KEYS, "chart")
    if from_model and "y" not in c:
        c = {**c, "y": []}  # прежние ответы модели без y принимались
    out = dict(c)
    if c.get("type") not in TYPES:
        raise _bad("chart.type", "s_look_enum", values=", ".join(TYPES))
    if from_model and (c["type"] in NEW_TYPES or any(k in c for k in ("lines", "total", "bins", "place", "lat", "lon", "rows", "cols", "look"))):
        raise _bad("chart", "s_look_model_old")
    if not isinstance(c.get("y"), list) or any(not isinstance(v, str) for v in c["y"]):
        raise _bad("chart.y", "s_look_list")
    for k in ("x", "key", "series", "total", "place", "lat", "lon"):
        if k in c:
            _text(c[k], f"chart.{k}", 200)
    for k in ("lines", "rows", "cols"):
        if k in c and (not isinstance(c[k], list) or any(not isinstance(v, str) for v in c[k])):
            raise _bad(f"chart.{k}", "s_look_list")
    if "limit" in c and (isinstance(c["limit"], bool) or not isinstance(c["limit"], int) or c["limit"] < 1):
        raise _bad("chart.limit", "s_look_int")
    if "bins" in c and (isinstance(c["bins"], bool) or not isinstance(c["bins"], int) or not 5 <= c["bins"] <= 50):
        raise _bad("chart.bins", "s_look_bins")
    if "other" in c and not isinstance(c["other"], bool):
        raise _bad("chart.other", "s_look_bool")
    if "sort" in c:
        if not isinstance(c["sort"], str):
            raise _bad("chart.sort", "s_look_enum", values=", ".join(SORTS))
        if c["sort"] not in SORTS:
            if not from_model:
                raise _bad("chart.sort", "s_look_enum", values=", ".join(SORTS))
            out["sort"] = "query"
    t = c["type"]
    if t == "heat" and not (c.get("x") and c.get("series") and len(c.get("y") or []) == 1):
        raise ServiceError("bad_request", T("s_chart_heat_shape"), T("s_chart_heat_fix"))
    if t == "pivot" and not (c.get("rows") and c.get("cols") is not None and len(c.get("y") or []) == 1):
        raise _bad("chart", "s_look_pivot")
    if t == "combo" and not (c.get("x") and c.get("y") and c.get("lines")):
        raise _bad("chart", "s_look_combo")
    if t == "funnel" and not (c.get("x") and len(c.get("y") or []) == 1):
        raise _bad("chart", "s_look_one_y")
    if t == "waterfall" and not (c.get("x") and len(c.get("y") or []) == 1):
        raise _bad("chart", "s_look_one_y")
    if t == "histogram" and len(c.get("y") or []) != 1:
        raise _bad("chart", "s_look_one_y")
    if t == "map" and not (c.get("place") or (c.get("lat") and c.get("lon"))):
        raise _bad("chart", "s_look_map")
    if t == "map" and c.get("place") and (c.get("lat") or c.get("lon")):
        raise _bad("chart", "s_look_map")
    if "look" in c:
        out["look"] = check_look(c["look"], t, c, columns)
    return out


def check_look(look: Any, ctype: str, chart: dict[str, Any], columns: list[dict[str, Any]] | None) -> dict[str, Any]:
    lk = _only(look, LOOK_KEYS, "chart.look")
    out: dict[str, Any] = {}
    if "colors" in lk:
        colors = lk["colors"]
        if not isinstance(colors, dict):
            raise _bad("chart.look.colors", "s_look_obj")
        for key, val in colors.items():
            _text(key, "chart.look.colors", 200)
            _enum(val, COLORS, f"chart.look.colors.{key}")
        out["colors"] = dict(colors)
    if "names" in lk:
        if not isinstance(lk["names"], dict) or len(lk["names"]) > 40:
            raise _bad("chart.look.names", "s_look_obj")
        out["names"] = {_text(k, "chart.look.names", 200): _text(v, f"chart.look.names.{k}", 80).strip() for k, v in lk["names"].items() if v != ""}
    if "labels" in lk:
        _enum(lk["labels"], LABELS, "chart.look.labels")
        out["labels"] = lk["labels"]
    if "legend" in lk:
        _enum(lk["legend"], LEGENDS, "chart.look.legend")
        out["legend"] = lk["legend"]
    for k in ("xTitle", "yTitle"):
        if k in lk:
            out[k] = _text(lk[k], f"chart.look.{k}", 120)
    lo = hi = None
    if "yMin" in lk:
        lo = dec(lk["yMin"], "chart.look.yMin")
        out["yMin"] = lk["yMin"].strip()
    if "yMax" in lk:
        hi = dec(lk["yMax"], "chart.look.yMax")
        out["yMax"] = lk["yMax"].strip()
    if lo is not None and hi is not None and lo >= hi:
        raise _bad("chart.look.yMin", "s_look_range")
    if ctype in ZERO_TYPES and ((lo is not None and lo > 0) or (hi is not None and hi < 0)):
        raise _bad("chart.look.yMin" if lo is not None and lo > 0 else "chart.look.yMax", "s_look_zero")
    if "horizontal" in lk:
        if not isinstance(lk["horizontal"], bool):
            raise _bad("chart.look.horizontal", "s_look_bool")
        out["horizontal"] = lk["horizontal"]
    if "shade" in lk:
        if not isinstance(lk["shade"], bool):
            raise _bad("chart.look.shade", "s_look_bool")
        out["shade"] = lk["shade"]
    if "goal" in lk:
        g = _only(lk["goal"], ("value", "label"), "chart.look.goal")
        if "value" not in g:
            raise _bad("chart.look.goal.value", "s_look_dec")
        dec(g["value"], "chart.look.goal.value")
        out["goal"] = {"value": g["value"].strip(), **({"label": _text(g["label"], "chart.look.goal.label")} if "label" in g else {})}
    if "rules" in lk:
        if not isinstance(lk["rules"], list) or len(lk["rules"]) > 20:
            raise _bad("chart.look.rules", "s_look_list")
        rules = []
        for i, r in enumerate(lk["rules"]):
            p = f"chart.look.rules[{i}]"
            r = _only(r, ("column", "op", "value", "to", "tone"), p)
            for need in ("column", "op", "value", "tone"):
                if need not in r:
                    raise _bad(f"{p}.{need}", "s_look_missing")
            _text(r["column"], f"{p}.column", 200)
            _enum(r["op"], OPS, f"{p}.op")
            _enum(r["tone"], TONES, f"{p}.tone")
            a = dec(r["value"], f"{p}.value")
            if r["op"] == "between":
                if "to" not in r:
                    raise _bad(f"{p}.to", "s_look_missing")
                if dec(r["to"], f"{p}.to") < a:
                    raise _bad(f"{p}.to", "s_look_range")
            elif "to" in r:
                raise _bad(f"{p}.to", "s_look_unknown")
            rules.append(dict(r))
        out["rules"] = rules
    if "format" in lk:
        out["format"] = _check_format(lk["format"], chart, columns)
    return out


def _check_format(fmt: Any, chart: dict[str, Any], columns: list[dict[str, Any]] | None) -> dict[str, Any]:
    f = _only(fmt, ("decimals", "scale", "percent", "unit"), "chart.look.format")
    out: dict[str, Any] = {}
    if "decimals" in f:
        d = f["decimals"]
        if isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6:
            raise _bad("chart.look.format.decimals", "s_look_decimals")
        out["decimals"] = d
    if "scale" in f:
        _enum(f["scale"], SCALES, "chart.look.format.scale")
        out["scale"] = f["scale"]
    known, units = known_units(chart, columns)
    if "percent" in f:
        if not isinstance(f["percent"], bool):
            raise _bad("chart.look.format.percent", "s_look_bool")
        if f["percent"] and known and any(u not in SHARE_UNITS for u in units):
            raise _bad("chart.look.format.percent", "s_look_percent")
        out["percent"] = f["percent"]
    if "unit" in f:
        _text(f["unit"], "chart.look.format.unit", 30)
        if known and units:
            raise _bad("chart.look.format.unit", "s_look_unit")
        out["unit"] = f["unit"]
    return out


def read_chart(chart: Any) -> dict[str, Any]:
    """Чтение из файла: прежние значения `sort` читаются как `query`, лишнего не отбрасываем. Не словарь — пустая таблица."""
    if not isinstance(chart, dict):
        return {"type": "table", "y": []}
    out = dict(chart)
    if "sort" in out and out["sort"] not in SORTS:
        out["sort"] = "query"
    return out


def settle(chart: dict[str, Any], columns: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Итоговый график плитки: вид, не подходящий к единице известной колонки, не показывается (число и единица остаются как есть).
    Проценты у величины в других единицах и свою единицу поверх известной отбрасываем, остальное не трогаем."""
    out = read_chart(chart)
    fmt = (out.get("look") or {}).get("format")
    known, units = known_units(out, columns)
    if not fmt or not known:
        return out
    fixed = dict(fmt)
    if fixed.get("percent") and any(u not in SHARE_UNITS for u in units):
        fixed.pop("percent")
    if "unit" in fixed and units:
        fixed.pop("unit")
    if fixed != fmt:
        out["look"] = {**out["look"], "format": fixed}
    return out
