"""Выдача результата: один HTML без сети и один Excel. Перед выдачей человеку показывается, что уйдёт в файл (З-5).

Значения в HTML — только текст (экранируются), скриптов и внешних адресов нет. В Excel числа остаются числами, а строки, начинающиеся
с `=`, `+`, `-`, `@`, записываются как текст: формула из данных не исполняется. Скрытые колонки не попадают, пока человек не согласился.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from analyst.report import format_value
from analyst.service import analyses as an
from analyst.service import dashboards as dsh
from analyst.service import knowledge_svc as ks
from analyst.service import projects as pj
from analyst.service import results as rs
from analyst.service.errors import ServiceError, render_error
from analyst.service.util import date_format, fmt_value, local_text, now, utc_z
from analyst.service import i18n
from analyst.service.i18n import T

HTML_ROWS = 5000
def _q(text: str) -> str:
    """Название в кавычках языка программы: по-русски ёлочки, по-английски обычные."""
    return f"«{text}»" if i18n.lang() == "ru" else f"“{text}”"


def state_text(state: str) -> str:
    return T(f"s_state_{state}") if state in ("clean", "accepted", "not_checked", "warning", "blocked") else state


@dataclass
class Part:
    title: str
    state: str
    ref: str | None
    run: dict[str, Any] | None
    chart: dict[str, Any] | None = None
    note: str = ""
    columns: list[dict[str, Any]] = field(default_factory=list)
    stale: bool = False
    reason: str = ""
    id: str = ""
    stale_reason: str = ""
    kind: str = "step"  # step, title, text (у текста человека нет расчёта)
    filters: list[dict[str, Any]] = field(default_factory=list)  # Tile.filters: что действует и что нет (с причиной)
    comparison: dict[str, Any] | None = None


def dash_filters(root: Path, what: dict[str, str]) -> list[dict[str, Any]]:
    """Действующие фильтры дашборда для шапки выгрузки: название и значения (пусто — «пусто»)."""
    if not what.get("dashboard"):
        return []
    return [f for f in dsh.filters_view(dsh.load(root, what["dashboard"])) if f["values"]]


def filter_line(f: dict[str, Any]) -> str:
    vals = ", ".join(str(T("s_value_empty")) if v is None else str(v) for v in f["values"])
    return f"{f['label']}: {vals}"


def comparison_text(c: dict[str, Any] | None) -> str:
    """Сравнение рядом с числом одной строкой: «к октябрю 2026: 1 234 (разница +5, +4,2 %)»."""
    if not c:
        return ""
    if c.get("delta") is None:
        return f"{c['label']}: {c.get('reason') or ''}".rstrip(": ")
    tail = c.get("deltaDisplay") or ""
    if c.get("percent") is not None:
        pct = Decimal(c["percent"]).quantize(Decimal("0.1"), ROUND_HALF_UP)  # один знак и свой знак числа, как на экране
        tail += f", {'+' if pct > 0 else ''}{re.sub(r'([.,][0-9])0$', r'\1', fmt_value(pct.normalize() + 0))} %"
    text = f"{c['label']}: {c['display']} ({T('s_exports_cmp_diff')} {tail})"
    return text + (f". {c['reason']}" if c.get("reason") else "")


def goal_text(goal: dict[str, Any]) -> str:
    try:
        value = full_number(Decimal(str(goal["value"])))
    except ArithmeticError:
        value = str(goal["value"])
    return T("s_exports_goal", value=value, label=goal.get("label") or "").strip()


def filter_notes(p: "Part", filters: list[dict[str, Any]] | None) -> list[str]:
    """Фильтры, которые на плитку не действуют, и почему. Фильтр назван подписью, как на экране, а не служебным именем."""
    names = _filter_names(filters)
    return [f"{T('s_exports_flt_not', id=names.get(f['id'], f['id']))}: {f['reason']}" for f in p.filters if not f["applied"]]


def _filter_names(filters: list[dict[str, Any]] | None) -> dict[str, str]:
    return {f["id"]: f.get("label") or f["id"] for f in filters or []}


def label(p: "Part") -> str:
    text = state_text(p.state)
    return f"{text}: {p.reason}" if p.reason else text


def collect(ctx: Any, root: Path, what: dict[str, str]) -> tuple[str, list[Part], list[dict[str, Any]]]:
    if bool(what.get("analysis")) == bool(what.get("dashboard")):
        raise ServiceError("bad_request", T("s_exports_001"))
    parts: list[Part] = []
    if what.get("dashboard"):
        dash = dsh.load(root, what["dashboard"])
        flat: list[dict[str, Any] | str] = []  # строка — название страницы; текст стоит на своём месте: плитки идут сверху вниз и слева направо
        for page, tiles in dsh.in_order(dash):
            flat += [*([page] if page is not None else []), *tiles]
        for tile in flat:
            if isinstance(tile, str):
                parts.append(Part(tile, "clean", None, None, None, tile, kind="page"))
                continue
            tv = dsh.tile_view(root, dash, tile)
            if not dsh.is_step(tile):
                parts.append(Part(tv["title"], "clean", None, None, None, tile.get("text") or "", id=tile["id"], kind=dsh.kind_of(tile)))
                continue
            try:
                st = dsh.status(root, dash, tile)
            except ServiceError as err:
                parts.append(Part(tv["title"], "blocked", None, None, tv["chart"], err.message, reason=err.message))
                continue
            run = st["run"] if st["run"] and not st["run"].get("error") else None
            parts.append(Part(tv["title"], st["ns"]["state"], run.get("ref") if run else None, run, tv["chart"],
                              "" if run else T("s_exports_002"), stale=tv["stale"], reason=st["ns"]["reason"], id=tile["id"], stale_reason=tv.get("staleReason", ""),
                              filters=tv.get("filters") or [], comparison=tv.get("comparison")))
        return dash["title"], parts, an.params_view({"params": dash["params"]})
    adoc = an.load(root, what["analysis"])
    pdoc = pj.load_doc(root)
    for s in adoc["steps"]:
        if s["kind"] == "text":
            parts.append(Part(s.get("title") or s["name"], "clean", None, None, None, s.get("text", "")))
            continue
        sv = an.step_view(ctx, root, pdoc, adoc, s)
        run = an.read_run(root, adoc["id"], s["id"])
        ok = run if run and not run.get("error") else None
        ns = an.number_state(root, adoc["id"], s["id"]) if run else {"state": sv["state"], "reason": ""}
        reason = ns["reason"] if sv["state"] != "clean" else ""
        parts.append(Part(sv["title"], ns["state"] if run else sv["state"], run.get("ref") if run else None, ok, sv.get("chart"),
                          "" if ok else (T("s_exports_003") if run is None else render_error(run["error"])["message"]), stale=sv["stale"], reason=reason, id=s["id"], stale_reason=sv.get("staleReason", "")))
    return adoc["title"], parts, an.params_view(adoc)


def visible_columns(run: dict[str, Any], include_hidden: bool) -> list[str]:
    return [c["name"] for c in run["columns"] if include_hidden or not c.get("hidden")]


def preview(ctx: Any, root: Path, what: dict[str, str], fmt: str) -> dict[str, Any]:
    title, parts, _params = collect(ctx, root, what)
    tables, warnings, hidden = [], [], []
    for p in parts:
        if p.run is None:
            if p.note and p.ref is None and p.chart is None and p.state == "clean":
                continue  # текстовый шаг
            warnings.append(f"{_q(p.title)}: {label(p) if p.reason else (p.note or T('s_exports_noresult'))}")
            continue
        tables.append({"title": p.title, "rows": int(p.run["rows"]), "columns": visible_columns(p.run, False)})
        hidden += [f"{p.title}.{c['name']}" for c in p.run["columns"] if c.get("hidden")]
        if p.stale:
            warnings.append(T("s_exports_004", title=p.title))
        if p.state in ("warning", "blocked", "not_checked", "accepted"):
            warnings.append(f"{_q(p.title)}: {label(p)}")
        if p.run.get("truncated"):
            warnings.append(T("s_exports_005", title=p.title))
        if fmt == "html" and int(p.run["rows"]) > HTML_ROWS:
            warnings.append(T("s_exports_006", title=p.title, HTML_ROWS=HTML_ROWS, rows=p.run['rows']))
    ext = "html" if fmt == "html" else "xlsx"
    return {"files": [f"{re.sub(r'[^\w _-]+', '', title).strip() or 'report'}.{ext}"], "tables": tables, "warnings": warnings, "hiddenColumns": hidden}


def _passport(ctx: Any, root: Path, p: Part, include_hidden: bool) -> dict[str, Any] | None:
    if p.run is None or not p.ref or not p.run["columns"]:
        return None
    cols = [c for c in p.run["columns"] if include_hidden or not c.get("hidden")]
    num = next((c for c in cols if c["type"] in ("integer", "decimal", "float")), cols[0] if cols else None)
    if num is None or int(p.run["rows"]) == 0:
        return None
    try:
        return rs.passport(ctx, root, p.ref, num["name"], None, 0)
    except ServiceError:
        return None


def _rows(root: Path, run: dict[str, Any], names: list[str], limit: int | None, mode: str = "text") -> list[list[Any]]:
    from analyst.service import columns as colsvc

    table = rs._table(rs.parquet_path(root, run))  # noqa: SLF001
    if limit is not None:
        table = table.slice(0, limit)
    cols = colsvc.read(table, names, colsvc.run_tz(root, run), mode, colsvc.run_kinds(run))
    return [[c[i] for c in cols] for i in range(table.num_rows)]


def _safe_charts(charts: list[dict[str, str]], known: set[str]) -> dict[str, str]:
    """Графики окна: только прошедшие проверку. Отклонённый или чужой остаётся таблицей, в журнале службы — строка с причиной."""
    from analyst.service import svgsafe
    from analyst.service.rpc import log

    out: dict[str, str] = {}
    for c in charts:
        cid = str(c.get("id", ""))
        if cid not in known:
            log(f"export chart {cid[:40]!r} rejected: no such tile or step")
            continue
        try:
            out[cid] = svgsafe.sanitize(c.get("svg", ""))
        except svgsafe.Rejected as exc:
            log(f"export chart {cid[:40]!r} rejected: {exc}")
    return out


def write_bytes(path: Path, data: bytes) -> None:
    import os

    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _check_target(path: str, ext: str) -> Path:
    target = Path(path)
    if target.suffix.lower() != f".{ext}":
        raise ServiceError("bad_path", T("s_exports_007", ext=ext))
    if not target.parent.is_dir():
        raise ServiceError("bad_path", T("s_exports_008"), T("s_exports_009"))
    return target


def create(ctx: Any, root: Path, what: dict[str, str], fmt: str, path: str, include_hidden: bool, charts: list[dict[str, str]] | None = None, style: str = "signal") -> str:
    target = _check_target(path, "html" if fmt == "html" else "xlsx")
    title, parts, params = collect(ctx, root, what)
    safe = _safe_charts(charts or [], {p.id for p in parts}) if fmt == "html" else {}
    flt = dash_filters(root, what)
    data = render_html(ctx, root, title, parts, include_hidden, safe, params, flt, style) if fmt == "html" else render_xlsx(ctx, root, title, parts, include_hidden, flt)
    write_bytes(target, data)
    return str(target)


# --- HTML -----------------------------------------------------------------------------------------------------------------------


def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def full_number(v: Decimal | int | float) -> str:
    """Число со всеми знаками, как в таблице окна: в файле нет подсказки, где искать отброшенное (0,0043 не должно стать нулём)."""
    d = v if isinstance(v, Decimal) else Decimal(str(v))
    if not d.is_finite():
        return str(v)
    text = format(d, "f")
    sign, text = ("-", text[1:]) if text.startswith("-") and d != 0 else ("", text.removeprefix("-"))
    whole, _, frac = text.partition(".")
    if not frac.strip("0"):
        frac = ""
    ru = i18n.lang() == "ru"
    return sign + f"{int(whole):,}".replace(",", " " if ru else ",") + ((("," if ru else ".") + frac) if frac else "")


def _fmt(v: Any) -> str:
    """Значение в таблице HTML — в том же виде, что в окне: даты 01.01.2024, время 01.01.2024 05:00."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return T("s_exports_010") if v else T("s_exports_011")
    if isinstance(v, Decimal | int | float):
        return full_number(v)
    if isinstance(v, datetime):
        if v.hour == v.minute == v.second == v.microsecond == 0:
            return v.strftime(date_format())
        return v.strftime(date_format() + (" %H:%M:%S" if v.second or v.microsecond else " %H:%M"))
    if isinstance(v, date):
        return v.strftime(date_format())
    if isinstance(v, bytes | bytearray | memoryview):
        return f"bytes({len(v)})"
    if isinstance(v, list | tuple):
        return "[" + ", ".join(T("s_exports_012") if x is None else _fmt(x) for x in v) + "]"
    return str(v)


_ISO_Z = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z")
FOLD_ROWS = 20
TEMPLATES = Path(__file__).parent / "templates"


def source_text(name: Any) -> str:
    return T("s_source_local") if not name or name == "local" else str(name)


def _date_text(v: str) -> str:
    return datetime.strptime(v, "%Y-%m-%d").strftime(date_format()) if re.fullmatch(r"\d{4}-\d\d-\d\d", str(v)) else str(v)


def param_lines(sql: str, params: dict[str, Any]) -> list[str]:
    """Значения параметров рядом с {{имя}} из текста запроса: «period.start = 01.11.2024»."""
    out: list[str] = []
    for m in dict.fromkeys(re.findall(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*(?:\.(?:start|end))?)\s*\}\}", sql)):
        name, _, part = m.partition(".")
        val = params.get(name)
        if isinstance(val, dict) and part in val:
            line = f"{m} = {_date_text(val[part])}"
            if part == "end" and re.fullmatch(r"\d{4}-\d\d-\d\d", str(val[part])):  # настоящее значение остаётся, рядом пометка
                line = str(T("s_period_end_note", name=m, value=_date_text(val[part])))
            out.append(line)
        elif val is not None and not isinstance(val, dict):
            out.append(f"{m} = {', '.join(map(str, val)) if isinstance(val, list) else val}")
    return out


def last_day(end: str) -> str:
    """Конец периода в договоре не входит; человек видит последний день включительно. Конец со временем показывается как есть."""
    if re.fullmatch(r"\d{4}-\d\d-\d\d", str(end)):
        return (date.fromisoformat(str(end)) - timedelta(days=1)).isoformat()
    return str(end)


def period_range(start: str, end: str) -> str:
    return str(T("s_period_range", start=_date_text(start), end=_date_text(last_day(end))))


def period_text(params: list[dict[str, Any]]) -> str:
    out = [f"{'' if p['name'] == 'period' and p.get('label') in (None, '', 'period') else (p.get('label') or p['name']) + ': '}{period_range(p['value']['start'], p['value']['end'])}" for p in params if p["type"] == "date_range"]
    return "; ".join(out)


def render_html(ctx: Any, root: Path, title: str, parts: list[Part], include_hidden: bool, charts: dict[str, str] | None = None,
                params: list[dict[str, Any]] | None = None, filters: list[dict[str, Any]] | None = None, style: str = "signal") -> bytes:
    from string import Template

    pdoc = pj.load_doc(root)
    tz = pdoc.get("timezone", "UTC")
    meta = [T("s_exports_014", p1=_esc(local_text(now(), tz)), p3=_esc(tz)), T("s_exports_015", p1=_esc(_date_text(ks.data_until(root) or '') or T('s_undefined')))]
    per = period_text(params or [])
    if per:
        meta.append(T("s_exports_016", p1=_esc(per)))
    if filters:
        meta.append(T("s_exports_flt_head", p1=_esc("; ".join(filter_line(f) for f in filters))))
    meta.append(T("s_exports_017", p1=_esc(pdoc.get('name', ''))))
    meta.append(T("s_exports_018"))
    body: list[str] = []
    for p in parts:
        if p.kind == "page":
            body.append(f"<h1 class=\"page\">{_esc(p.title)}</h1>")
            continue
        if p.kind == "title":  # текст человека: у него нет расчёта и отметки состояния
            body.append(f"<h2 class=\"human\">{_esc(p.note)}</h2>")
            continue
        if p.kind == "text":
            body.append(f"<div class=\"human\">{_text_html(p.note)}</div>")
            continue
        body.append(f"<h2>{_esc(p.title)} <span class=\"st {_esc(p.state)}\">{_esc(state_text(p.state))}</span></h2>")
        for note in filter_notes(p, filters):
            body.append(f"<p class=\"flt\"><b>{_esc(note)}</b></p>")
        if p.comparison:
            body.append(f"<p class=\"cmp\">{_esc(comparison_text(p.comparison))}</p>")
        goal = ((p.chart or {}).get("look") or {}).get("goal")
        if goal:
            body.append(f"<p class=\"goal\">{_esc(goal_text(goal))}</p>")
        if p.state != "clean" and p.reason:
            body.append(f"<p><b>{_esc(state_text(p.state))}.</b> {_esc(p.reason)}</p>")
        if p.run is None:
            body.append(f"<p>{_esc(p.note)}</p>" if p.note else "")
            continue
        if p.stale:
            body.append(T("s_exports_stale_knowledge") if p.stale_reason == "knowledge" else T("s_exports_019"))
        names = visible_columns(p.run, include_hidden)
        rows = _rows(root, p.run, names, HTML_ROWS)
        total = int(p.run["rows"])
        if charts and p.id in charts:
            body.append(f"<div class=\"chart\">{charts[p.id]}</div>")
        pv = _pivot_of(root, p)
        if pv is not None:
            body.append(_pivot_html(pv))
        nums = [any(v is not None for v in col) and all(v is None or (isinstance(v, Decimal | int | float) and not isinstance(v, bool)) for v in col) for col in zip(*rows, strict=True)] or [False] * len(names)
        cls = [' class="n"' if x else "" for x in nums]  # числа вправо, текст и даты влево
        fold = len(rows) > FOLD_ROWS and (pv is not None or bool(charts and p.id in charts))  # график уже показан: длинная таблица под ним свёрнута, но она в файле
        if fold:
            body.append(f"<details class=\"rows\"><summary>{_esc(T('s_exports_rows', n=len(rows)))}</summary>")
        body.append("<table><tr>" + "".join(f"<th{c}>{_esc(n)}</th>" for n, c in zip(names, cls, strict=True)) + "</tr>")
        for r in rows:
            body.append("<tr>" + "".join(f"<td{c}>{_esc(_fmt(v))}</td>" for v, c in zip(r, cls, strict=True)) + "</tr>")
        body.append("</table>" + ("</details>" if fold else ""))
        if total > len(rows):
            body.append(T("s_exports_020", p1=len(rows), total=total))
        if p.run.get("truncated"):
            body.append(T("s_exports_021"))
        pas = _passport(ctx, root, p, include_hidden)
        warn = [f for f in p.run["findings"] if f["result"] in ("warning", "blocked", "not_checked")]
        if warn:
            body.append("<ul>" + "".join(f"<li><b>{_esc(an.check_title(f['id']))}</b>: {_esc(an.human_text(root, f.get('message', '')))}</li>" for f in warn) + "</ul>")
        if pas:
            body.append(T("s_exports_022"))
            body.append(f"<p>{_esc(pas['verdict'])}</p>")
            rows_meta = [(T("s_exports_023"), pas.get("reading") or ""), (T("s_exports_024"), source_text(pas["source"])), (T("s_exports_025"), local_text(pas["executedAt"], tz)), (T("s_exports_026"), ", ".join(pas["tables"])),
                         (T("s_exports_027"), "; ".join(pas["filters"])), (T("s_exports_028"), "; ".join(pas["assumptions"])),
                         (T("s_exports_029"), "; ".join(param_lines(pas["sql"], p.run.get("params") or {})))]
            body.append("<table>" + "".join(f"<tr><th>{_esc(k)}</th><td>{_esc(v)}</td></tr>" for k, v in rows_meta if v) + "</table>")
            body.append(f"<pre>{_esc(pas['sql'].rstrip())}</pre></details>")
    tpl = Template((TEMPLATES / "report.html").read_text(encoding="utf-8"))
    css = (TEMPLATES / "report.css").read_text(encoding="utf-8")
    text = "\n".join(body)
    text = _ISO_Z.sub(lambda m: local_text(m.group(0), tz), text)  # служебные отметки времени в текстах находок — в поясе проекта
    return tpl.substitute(lang=i18n.lang(), style=_esc(style), title=_esc(title), css=css, meta=". ".join(meta) + ".", body=text).encode("utf-8")


# --- Excel ----------------------------------------------------------------------------------------------------------------------


def _xl_value(v: Any) -> tuple[Any, bool]:
    """(значение, как_текст). Excel хранит число с 15 значащими цифрами, даты не раньше 1900 года, а NaN и бесконечность не хранит:
    всё, что книга исказила бы молча, пишется текстом ровно так, как значение показывает окно. Строка на =, +, -, @ — только текст."""
    from analyst.service.util import cell

    if v is None or isinstance(v, bool):
        return v, False
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return str(cell(v)), False
        return v, False
    if isinstance(v, int):
        return (v, False) if abs(v) < 10**15 else (str(v), False)
    if isinstance(v, Decimal):
        if not v.is_finite():
            return str(cell(float(v))), False
        digits = len(v.as_tuple().digits)
        return (v, False) if digits <= 15 else (format(v, "f"), False)
    if isinstance(v, datetime):
        if v.tzinfo is not None:
            v = v.astimezone(timezone.utc).replace(tzinfo=None)
        return (v, False) if v.year >= 1900 else (v.isoformat(sep=" "), False)
    if isinstance(v, date):
        return (v, False) if v.year >= 1900 else (v.isoformat(), False)
    if isinstance(v, str):
        return v, bool(v) and v[0] in "=+-@\t\r"
    if isinstance(v, bytes | bytearray | memoryview):
        return f"bytes({len(v)})", False
    return str(cell(v)), False


def _put(ws: Any, row: int, col: int, v: Any) -> None:
    value, as_text = _xl_value(v)
    c = ws.cell(row=row, column=col)
    c.value = value
    if isinstance(value, datetime):
        c.number_format = "DD.MM.YYYY HH:MM:SS"
    elif isinstance(value, date):
        c.number_format = "DD.MM.YYYY"
    if as_text:
        c.data_type = "s"
        c.quotePrefix = True


def _sheet_name(title: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\]", " ", title).strip()[:28] or T("s_exports_030")
    name, i = base, 2
    while name.lower() in used:
        name = f"{base[:25]} {i}"
        i += 1
    used.add(name.lower())
    return name


def colsvc_tz(root: Path, run: dict[str, Any]) -> str:
    from analyst.service import columns as colsvc

    return colsvc.run_tz(root, run)


def _text_html(text: str) -> str:
    """Текст человека: абзацы и **жирный**, всё остальное экранируется (картинок и ссылок в нём не бывает)."""
    out = []
    for para in re.split(r"\n\s*\n", text.strip()):
        esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", _esc(para))
        out.append("<p>" + esc.replace("\n", "<br>") + "</p>")
    return "".join(out)


def _pivot_of(root: Path, p: "Part") -> dict[str, Any] | None:
    """Сводная плитки (`result.pivot`) для выгрузки: тем же расчётом, что на экране."""
    ch = p.chart or {}
    if ch.get("type") != "pivot" or p.run is None or not p.ref or not ch.get("y"):
        return None
    from analyst.service import pivot_svc

    try:
        return pivot_svc.pivot(root, p.ref, list(ch.get("rows") or []), list(ch.get("cols") or []), ch["y"][0])
    except ServiceError:
        return None


def _pivot_html(pv: dict[str, Any]) -> str:
    head = "<tr><th></th>" + "".join(f"<th>{_esc(' / '.join(str(x) for x in c))}</th>" for c in pv["cols"]) + ("<th>" + _esc(T("s_exports_total")) + "</th>" if pv["totals"] else "") + "</tr>"
    lines = [head]
    for i, r in enumerate(pv["rows"]):
        cells = "".join(f"<td>{_esc(_fmt(Decimal(v)) if isinstance(v, str) and _isnum(v) else _fmt(v))}</td>" for v in pv["cells"][i])
        tot = f"<td><b>{_esc(_fmt(Decimal(pv['totals']['rows'][i])))}</b></td>" if pv["totals"] else ""
        lines.append(f"<tr><th>{_esc(' / '.join(str(x) for x in r))}</th>{cells}{tot}</tr>")
    if pv["totals"]:
        foot = "".join(f"<td><b>{_esc(_fmt(Decimal(v)))}</b></td>" for v in pv["totals"]["cols"])
        lines.append(f"<tr><th>{_esc(T('s_exports_total'))}</th>{foot}<td><b>{_esc(_fmt(Decimal(pv['totals']['grand'])))}</b></td></tr>")
    note = "" if pv["totals"] else f"<p>{_esc(pv.get('totalsReason', ''))}</p>"
    return "<table class=\"pivot\">" + "".join(lines) + "</table>" + note


def _isnum(v: str) -> bool:
    try:
        Decimal(v)
        return True
    except Exception:  # noqa: BLE001
        return False


def render_xlsx(ctx: Any, root: Path, title: str, parts: list[Part], include_hidden: bool, filters: list[dict[str, Any]] | None = None) -> bytes:
    import io

    from openpyxl import Workbook

    tz = pj.load_doc(root).get("timezone", "UTC")
    wb = Workbook()
    wb.remove(wb.active)
    used = {T("s_exports_031")}
    src = wb.create_sheet(T("s_exports_032"))
    head = [T("s_exports_033"), T("s_exports_034"), T("s_exports_035"), T("s_exports_036"), T("s_exports_037"), T("s_exports_038"), T("s_exports_039"), T("s_exports_040"), T("s_exports_041"), T("s_exports_042"), T("s_exports_043"), T("s_exports_044"), T("s_exports_045"), T("s_exports_046"), T("s_exports_047"), T("s_exports_fresh")]
    extra = any(p.filters or p.comparison for p in parts) or bool(filters)  # у прежних дашбордов лист остаётся как был
    if extra:
        head += [T("s_exports_xl_filters"), T("s_exports_xl_noflt"), T("s_exports_xl_cmp")]
    for i, h in enumerate(head, 1):
        _put(src, 1, i, h)
    r = 2
    for p in parts:
        if p.run is None:
            continue
        names = visible_columns(p.run, include_hidden)
        sheet = wb.create_sheet(_sheet_name(p.title, used))
        for j, n in enumerate(names, 1):
            _put(sheet, 1, j, n)
        for i, row in enumerate(_rows(root, p.run, names, None, "excel"), 2):
            for j, v in enumerate(row, 1):
                _put(sheet, i, j, v)
        _put(sheet, 1, len(names) + 2, T("s_exports_048"))
        _put(sheet, 2, len(names) + 2, label(p))
        pas = _passport(ctx, root, p, include_hidden)
        period = f"{pas['period']['column']}: {period_range(pas['period']['start'], pas['period']['end'])}" if pas and pas.get("period") else ""
        vals = [sheet.title, p.title, state_text(p.state), p.reason, (pas.get("reading") or "") if pas else "", source_text(pas["source"] if pas else p.run.get("sourceName", "")),
                local_text(pas["executedAt"] if pas else p.run.get("executedAt", ""), tz), colsvc_tz(root, p.run), _date_text(ks.data_until(root) or ""), period,
                ", ".join(pas["tables"]) if pas else "", "; ".join(pas["filters"]) if pas else "", "; ".join(pas["assumptions"]) if pas else "",
                "; ".join(param_lines(pas["sql"] if pas else p.run.get("sql", ""), p.run.get("params") or {})),
                pas["sql"] if pas else p.run.get("sql", ""), T("s_exports_fresh_ok") if not p.stale else (T("s_exports_fresh_knowledge") if p.stale_reason == "knowledge" else T("s_exports_fresh_changed"))]
        if extra:
            active = "; ".join(filter_line(f) for f in (filters or []) if any(x["id"] == f["id"] and x["applied"] for x in p.filters))
            vals += [active, "; ".join(f"{_filter_names(filters).get(x['id'], x['id'])}: {x['reason']}" for x in p.filters if not x["applied"]), comparison_text(p.comparison)]
        for j, v in enumerate(vals, 1):
            _put(src, r, j, v)
        r += 1
        pv = _pivot_of(root, p)
        if pv is not None:  # сводная — таблицей, итоги только если они верны
            ps = wb.create_sheet(_sheet_name(p.title + " " + str(T("s_exports_pivot_sheet")), used))
            _put(ps, 1, 1, "")
            for j, c in enumerate(pv["cols"], 2):
                _put(ps, 1, j, " / ".join(str(x) for x in c))
            if pv["totals"]:
                _put(ps, 1, len(pv["cols"]) + 2, T("s_exports_total"))
            for i, rr in enumerate(pv["rows"], 2):
                _put(ps, i, 1, " / ".join(str(x) for x in rr))
                for j, v in enumerate(pv["cells"][i - 2], 2):
                    _put(ps, i, j, Decimal(v) if isinstance(v, str) and _isnum(v) else v)
                if pv["totals"]:
                    _put(ps, i, len(pv["cols"]) + 2, Decimal(pv["totals"]["rows"][i - 2]))
            if pv["totals"]:
                last = len(pv["rows"]) + 2
                _put(ps, last, 1, T("s_exports_total"))
                for j, v in enumerate(pv["totals"]["cols"], 2):
                    _put(ps, last, j, Decimal(v))
                _put(ps, last, len(pv["cols"]) + 2, Decimal(pv["totals"]["grand"]))
            else:
                _put(ps, len(pv["rows"]) + 3, 1, pv.get("totalsReason", ""))
    human = [p for p in parts if p.kind != "step"]
    if human:  # заголовки и тексты человека: отдельным листом, по порядку на дашборде
        ts = wb.create_sheet(_sheet_name(str(T("s_exports_texts")), used))
        for i, p in enumerate(human, 1):
            _put(ts, i, 1, T("s_exports_page") if p.kind == "page" else T("s_exports_text_title") if p.kind == "title" else T("s_exports_text_plain"))
            _put(ts, i, 2, p.note)
    if len(wb.sheetnames) == 1:
        wb.create_sheet(T("s_exports_049"))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
