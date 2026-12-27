"""Плитка, собранная прямо на дашборде (0.5.0): выбор «таблица, что считаем, как разбить, как показать» превращается в шаг анализа.

Число всегда даёт обычный шаг: проверки, паспорт, фильтры и запрос у собранной плитки те же, что у шага, написанного руками.
Шаги лежат в служебном анализе дашборда (`own` в файле дашборда, `forDashboard` в файле анализа). Выбор хранится у шага (`pick`) вместе
с отпечатком запроса: запрос поправили руками — отпечаток не совпал, и кнопки выбора к плитке больше не относятся.
Модель здесь не участвует.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from sqlglot import exp

from analyst.knowledge.schema import ColumnSchema
from analyst.service import analyses as an
from analyst.service import build_svc as bs
from analyst.service import dashboards as dsh
from analyst.service import learn_svc
from analyst.service import look
from analyst.service import projects as pj
from analyst.service.errors import ServiceError
from analyst.service.files import batch
from analyst.service.i18n import T
from analyst.service.rpc import Context
from analyst.service.util import now, slug, unique

MAX_MEASURES = 3
MAX_DIMS = 2
AGGS = (*bs.AGGS, "distinct")
ADDITIVE = ("sum", "count")
BAR_LIMIT = 10
SIZE = {"number": (3, 2)}
DEFAULT_SIZE = (6, 4)
TYPES = ("number", "bar", "line", "area", "stacked", "pie", "table", "pivot", "heat", "funnel", "waterfall", "combo", "scatter", "histogram", "map")


def sql_hash(sql: str) -> str:
    return hashlib.sha256(sql.strip().encode("utf-8")).hexdigest()[:16]


def pick_of(root: Path, aid: str, step: dict[str, Any]) -> dict[str, Any] | None:
    """Выбор шага, если запрос с тех пор не правили руками."""
    p = step.get("pick")
    if not isinstance(p, dict) or p.get("hash") != sql_hash(an.sql_of(root, aid, step)):
        return None
    return p


def pick_view(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p.get(k) for k in ("source", "table", "date", "grain", "measures", "dims")}


# --- запрос -----------------------------------------------------------------------------------------------------------


def make_sql(*, table: str, schema: str | None, dialect: str, date_col: str | None, grain: str | None, measures: list[tuple[str, str | None, str]],
             dims: list[str], period_alias: str) -> str:
    """Показатели `(действие, колонка, подпись)` по времени и разрезам. `dims` уже включает колонку единицы, если она нужна."""
    q_col, ident = bs._col, bs._ident  # noqa: SLF001
    selects: list[exp.Expression] = []
    if date_col and grain:
        trunc = exp.Cast(this=exp.DateTrunc(unit=exp.Literal.string(grain), this=q_col(date_col)), to=exp.DataType.build("date"))
        selects.append(exp.alias_(trunc, ident(period_alias)))
    selects += [exp.alias_(q_col(d), ident(d)) for d in dims]
    groups = len(selects)
    for agg, col, alias in measures:
        e = exp.Count(this=exp.Distinct(expressions=[q_col(str(col))])) if agg == "distinct" else bs._agg_expr(agg, col)  # noqa: SLF001
        selects.append(exp.alias_(e, ident(alias)))
    q = exp.select(*selects).from_(exp.Table(this=ident(table), db=ident(schema) if schema else None))
    if date_col:
        q = q.where(exp.GTE(this=q_col(date_col), expression=exp.Literal.string("__PERIOD_START__"))).where(exp.LT(this=q_col(date_col), expression=exp.Literal.string("__PERIOD_END__")))
    if groups:
        q = q.group_by(*[exp.Literal.number(i + 1) for i in range(groups)])
        q = q.order_by(exp.Literal.number(1)) if date_col and grain else q.order_by(exp.Ordered(this=exp.Literal.number(groups + 1), desc=True))
    return bs._period_sql(q.sql(dialect=dialect))  # noqa: SLF001


# --- вид ----------------------------------------------------------------------------------------------------------------


def kinds(p: dict[str, Any]) -> dict[str, str | None]:
    """Каждый вид и причина, почему он сейчас не подходит (ключ для окна), либо None. Правило одно и у службы, и у значков."""
    time, dims, unit, n = bool(p.get("grain")), list(p.get("dims") or ()), p.get("unit"), len(p["measures"])
    add = all(m["agg"] in ADDITIVE for m in p["measures"])
    split_unit = bool(unit) and unit not in dims
    texts = [*dims, *([unit] if split_unit else [])]
    axes = (1 if time else 0) + len(texts)
    out: dict[str, str | None] = dict.fromkeys(TYPES)

    def no(why: str, *types: str) -> None:
        for k in types:
            if out[k] is None:
                out[k] = why

    if split_unit:
        no("units", "number", "area", "stacked", "pie", "pivot", "heat", "funnel", "waterfall", "combo", "scatter", "histogram", "map")
        if axes > 2 or (axes == 2 and n > 1):
            no("units", "line", "bar")
    if axes:
        no("hasSplit", "number")
    else:
        no("needsSplit", "bar", "line", "area", "stacked", "pie", "pivot", "heat", "funnel", "waterfall", "combo", "scatter", "histogram", "map")
    if not time:
        no("needsDate", "line", "area")
    if n < 2:
        no("needsTwo", "combo", "scatter")
    else:
        no("oneMeasure", "number", "pie", "funnel", "waterfall", "histogram", "map", "pivot", "heat", "stacked")
    if axes > 1:
        no("oneSplit", "pie", "funnel", "waterfall", "combo", "scatter", "map", "histogram")
    if axes < 2:
        no("needsSecond", "stacked", "pivot", "heat")
    if axes > 2:
        no("tooMany", "line", "area", "stacked", "bar", "heat")
    if n > 1 and axes > 1:
        no("oneMeasure", "line", "area", "bar")
    if time:
        no("byDate", "pie", "funnel", "map")
    if not add:
        no("notAdditive", "pie", "stacked", "funnel", "waterfall")
        if axes > 1:
            no("notAdditive", "area")
    return out


def auto_type(p: dict[str, Any]) -> str:
    ok = [k for k, why in kinds(p).items() if why is None]
    order = ("number", "line", "table") if p.get("grain") else ("number", "bar", "table") if len(p.get("dims") or ()) < 2 else ("pivot", "table")
    if not p.get("grain") and not p.get("dims"):
        order = ("number", "table")  # итог по валютам читается строками: длины столбцов разных единиц не сравнимы
    return next(k for k in order if k in ok)


def chart_for(p: dict[str, Any], ctype: str, values: list[str], period_alias: str) -> dict[str, Any]:
    unit, dims = p.get("unit"), list(p.get("dims") or ())
    cats = [*([period_alias] if p.get("grain") else []), *dims, *([unit] if unit and unit not in dims else [])]
    x, series = (cats[0] if cats else None), (cats[1] if len(cats) > 1 else None)
    add = all(m["agg"] in ADDITIVE for m in p["measures"])
    if ctype == "table":
        return {"type": "table", "y": values}
    if ctype == "number":
        return {"type": "number", "y": values[:1]}
    if ctype == "pivot":
        return {"type": "pivot", "rows": [cats[0]] if len(cats) < 3 else cats[:2], "cols": [cats[-1]], "y": values[:1]}
    if ctype == "histogram":
        return {"type": "histogram", "y": values[:1]}
    if ctype == "map":
        return {"type": "map", "place": x, "y": values[:1]}
    if ctype == "combo":
        return {"type": "combo", "x": x, "y": values[:1], "lines": values[1:2]}
    if ctype == "scatter":
        return {"type": "scatter", "x": values[0], "y": values[1:2]}
    out: dict[str, Any] = {"type": ctype, "x": x, "y": values if ctype in ("line", "bar", "area") else values[:1]}
    if series:
        out["series"] = series
    if ctype in ("bar", "pie", "stacked") and not p.get("grain") and not (unit and unit == x):
        out["limit"] = BAR_LIMIT
        if add and not unit and not series and len(values) == 1:
            out["other"] = True  # «остальные» складываются только там, где это сумма и единица одна
    return out


def with_look(chart: dict[str, Any], old: dict[str, Any] | None, same_dims: bool, same_measures: bool) -> dict[str, Any]:
    """Оформление переходит к новому виду, насколько оно к нему подходит: формат числа — при том же показателе, цвета — при том же разрезе."""
    lk = dict((old or {}).get("look") or {})
    if not lk:
        return chart
    if not same_measures:
        for k in ("format", "goal", "rules", "yMin", "yMax", "yTitle"):
            lk.pop(k, None)
    if not same_dims:
        for k in ("colors", "xTitle"):
            lk.pop(k, None)
    if chart["type"] != (old or {}).get("type"):
        for k in ("yMin", "yMax", "horizontal", "shade"):
            lk.pop(k, None)
    out = dict(chart)
    for k, v in lk.items():  # по одному: неподходящее к новому виду отпадает, остальное остаётся
        trial = {**out, "look": {**(out.get("look") or {}), k: v}}
        try:
            out = look.check_chart(trial)
        except ServiceError:
            continue
    return out


# --- проверка выбора ----------------------------------------------------------------------------------------------------


def _check(p: dict[str, Any], opts: dict[str, Any], cols: dict[str, ColumnSchema]) -> None:
    if p["date"] is not None and p["date"] not in {d["column"] for d in opts["dates"]}:
        raise ServiceError("bad_request", T("s_bo_bad_date"))
    if p["grain"] is not None and p["date"] is None:
        raise ServiceError("bad_request", T("s_bo_no_date_plan"))
    ms = p["measures"]
    if not 1 <= len(ms) <= MAX_MEASURES:
        raise ServiceError("bad_request", T("s_bo_measures_count", n=MAX_MEASURES))
    allowed = {m["column"]: m["aggs"] for m in opts["measures"]}
    counted = set(opts["counts"])
    seen: set[tuple[Any, str]] = set()
    for m in ms:
        name = str(m["column"] or "")[:60]
        if m["column"] is None:
            ok = m["agg"] == "count"
        elif m["agg"] == "distinct":
            ok = m["column"] in counted
        else:
            if m["column"] not in allowed:
                raise ServiceError("bad_request", T("s_bo_bad_measure", name=name))
            ok = m["agg"] in allowed[m["column"]]
        if not ok:
            raise ServiceError("bad_request", T("s_bo_bad_agg", name=name), T("s_bo_bad_agg_fix", aggs=", ".join(allowed.get(m["column"], ["count", "distinct"]))))
        if (m["column"], m["agg"]) in seen:
            raise ServiceError("bad_request", T("s_bo_dup_measure"))
        seen.add((m["column"], m["agg"]))
    dims = p["dims"]
    known = {d["column"] for d in opts["dims"]} | {d["column"] for d in opts["moreDims"]}
    if len(dims) > MAX_DIMS or len(set(dims)) != len(dims) or any(d not in known or d not in cols for d in dims):
        raise ServiceError("bad_request", T("s_bo_bad_dims", n=MAX_DIMS))


def _titles(p: dict[str, Any], cols: dict[str, ColumnSchema]) -> tuple[str, list[str]]:
    """Название плитки словами и подписи показателей (имена колонок результата)."""
    names, values = [], []
    for m in p["measures"]:
        col, word = m["column"], str(T(f"s_bo_agg_{m['agg']}"))
        if not col:
            names.append(str(T("s_bo_rows")))
            values.append(str(T("s_bo_rows")))
        else:
            label = bs._label(cols[col])  # noqa: SLF001
            names.append(label if label.lower() == word.lower() else str(T("s_bo_measure", name=label, agg=word.lower())))  # колонка «Сумма» и сумма — одно слово, а не «Сумма, сумма»
            values.append(f"{word} {col}")
    title = " · ".join(names)
    dims = str(T("s_tile_dim_sep")).join(bs._label(cols[d]) for d in p["dims"])  # noqa: SLF001
    if dims:
        title = str(T("s_tile_by_dim", name=title, dim=dims))
    if p["grain"]:
        title = str(T("s_bo_by_time", name=title))
    return title[:200], values


# --- запись ------------------------------------------------------------------------------------------------------------------


def _uses(root: Path, aid: str, sid: str) -> int:
    n = 0
    for did in dsh.ids(root):
        try:
            d = dsh.load(root, did)
        except ServiceError:
            continue
        n += sum(1 for t in d["tiles"] if dsh.is_step(t) and t.get("analysis") == aid and t.get("step") == sid)
    return n


def editable(root: Path, dash: dict[str, Any], tile: dict[str, Any]) -> bool:
    """Запрос плитки можно менять на дашборде: шаг лежит в служебном анализе этого дашборда, а не в чужой работе."""
    return bool(dash.get("own")) and tile.get("analysis") == dash.get("own")


def _own(ctx: Context, root: Path, dash: dict[str, Any]) -> dict[str, Any]:
    """Служебный анализ дашборда; удалённый создаётся заново."""
    if dash.get("own"):
        try:
            return an.load(root, str(dash["own"]))
        except ServiceError:
            pass
    title = str(T("s_tile_own_title", title=dash["title"]))[:120]
    aid = unique(slug(title, "analysis"), set(an.list_ids(root)))
    adoc = {"id": aid, "title": title, "params": {}, "steps": [], "seq": 0, "forDashboard": dash["id"]}
    an.save(ctx, root, adoc, title)
    dash["own"] = aid
    return adoc


def _period(dash: dict[str, Any], opts: dict[str, Any], date_col: str, today: Any) -> str:
    """Параметр периода дашборда; если его нет — появляется с последними полными 12 месяцами."""
    for name, prm in dash["params"].items():
        if prm.get("type") == "date_range":
            return str(name)
    main = next(d for d in opts["dates"] if d["column"] == date_col)
    lo, hi = bs.default_period(bs._edge(main["until"], True), today)  # noqa: SLF001
    name = unique(bs.PERIOD_PARAM, set(dash["params"]))
    dash["params"].update(an.params_store([{"name": name, "label": str(T("s_bo_param")), "type": "date_range", "value": {"start": lo.isoformat(), "end": hi.isoformat()}}]))
    for t in dash["tiles"]:  # прежние плитки новый период не касается: у них он не назван
        if dsh.is_step(t):
            t["ignores"] = [n for n in dash["params"] if n not in set((t.get("params") or {}).values())]
    return name


def _place(dash: dict[str, Any], page: str | None, size: tuple[int, int]) -> dict[str, int]:
    w, h = size
    pages = dsh.pages_of(dash)
    boxes = [t["at"] for t in dash["tiles"] if t.get("at") and dsh.page_of(t, pages) == page]
    y = 0
    while True:
        for x in range(0, 13 - w):
            if not any(x < b["x"] + b["w"] and b["x"] < x + w and y < b["y"] + b["h"] and b["y"] < y + h for b in boxes):
                return {"x": x, "y": y, "w": w, "h": h}
        y += 1


async def save_tile(ctx: Context, root: Path, dash: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    """Создаёт плитку или меняет её выбор, вид либо запрос. Одно изменение проекта — одна отмена. Считает вызывающий.
    `fresh` и `author` — для разговора на дашборде: прежний шаг остаётся нетронутым, чтобы ответ модели можно было отменить целиком."""
    if sum(1 for k in ("pick", "sql") if p.get(k) is not None) > 1 or not any(p.get(k) is not None for k in ("pick", "sql", "type")):
        raise ServiceError("bad_request", T("s_tile_what"))
    tile = None
    if p.get("tile"):
        tile = next((t for t in dash["tiles"] if t["id"] == p["tile"]), None)
        if tile is None or not dsh.is_step(tile):
            raise ServiceError("not_found", T("s_tile_none"))
    elif p.get("pick") is None and p.get("sql") is None:
        raise ServiceError("bad_request", T("s_tile_what"))
    pages = dsh.pages_of(dash)
    if p.get("page") and p["page"] not in {x["id"] for x in pages}:
        raise ServiceError("bad_request", T("s_page_none"))

    old_step: dict[str, Any] | None = None
    old_pick: dict[str, Any] | None = None
    if tile is not None:
        try:
            _, old_step = dsh._step_of(root, tile)  # noqa: SLF001
            old_pick = pick_of(root, tile["analysis"], old_step)
        except ServiceError:
            old_step = None  # шаг удалён: плитку можно собрать заново
    old_chart = (tile or {}).get("view") or (old_step or {}).get("chart")

    if p.get("pick") is None and p.get("sql") is None:  # меняется только вид: запрос и число те же, к данным не обращаемся
        if old_pick is None or tile is None:
            raise ServiceError("bad_request", T("s_tile_no_pick"))
        if kinds(old_pick).get(p["type"], "x") is not None:
            raise ServiceError("bad_request", T("s_tile_bad_type"))
        tile["view"] = with_look(chart_for(old_pick, p["type"], old_pick["values"], old_pick["alias"]), old_chart, True, True)
        _drop_compare(tile)
        dsh.save(ctx, root, dash, str(T("s_tile_label", title=tile.get("title") or tile["id"])))
        return {"tile": tile["id"], "type": p["type"], "calc": False}

    doc = pj.load_doc(root)
    note: dict[str, str] | None = None
    if p.get("pick") is not None:
        raw = p["pick"]
        entry, full, t, tname, cat = await bs._table(ctx, root, doc, raw["source"], raw["table"], refresh_rights=True)  # noqa: SLF001
        key = learn_svc._source_key(root, doc, raw["source"])  # noqa: SLF001
        today = bs.today_in(str(doc.get("timezone") or "UTC"))
        opts = bs.suggest(root, full, t, entry, learn_svc.learned_view(root, full, key, learn_svc._local_ids(doc)), today, cat)  # noqa: SLF001
        usable = {c.name: c for c in bs._usable(t, set(entry.get("hidden") or ()), full)}  # noqa: SLF001
        pick: dict[str, Any] = {"source": opts["source"], "table": opts["table"], "date": raw["date"], "grain": raw["grain"],
                                "measures": [{"column": m["column"], "agg": m["agg"]} for m in raw["measures"]], "dims": list(raw["dims"])}
        _check(pick, opts, usable)
        fx = bs._Facts(root, full, set(entry.get("hidden") or ()))  # noqa: SLF001
        units = {(fx.units.get(m["column"] or "") or {}).get("unit_column") for m in pick["measures"] if m["agg"] != "distinct"} - {None}
        if len(units) > 1:
            raise ServiceError("bad_request", T("s_tile_two_units"))
        unit = next(iter(units), None)
        if unit and unit not in usable:
            raise ServiceError("bad_request", T("s_bo_unit_unreadable", column=unit))
        if unit:
            pick["unit"] = unit
        is_file = entry.get("type") == "file"
        alias = str(T("s_bo_col_period"))
        auto_title, values = _titles(pick, usable)
        taken = {*pick["dims"], *([unit] if unit else [])}
        while alias in taken:
            alias += "_"
        sql = make_sql(table=tname if is_file else full.partition(".")[2], schema=None if is_file else full.partition(".")[0], dialect="duckdb" if is_file else "postgres",
                       date_col=pick["date"], grain=pick["grain"], measures=[(m["agg"], m["column"], v) for m, v in zip(pick["measures"], values, strict=True)],
                       dims=[*pick["dims"], *([unit] if unit and unit not in pick["dims"] else [])], period_alias=alias)
        pick.update(values=values, alias=alias, title=auto_title, hash=sql_hash(sql))
        allowed = kinds(pick)
        want = p.get("type") or ((old_chart or {}).get("type") if old_pick else None)
        ctype = want if want and allowed.get(want, "x") is None else auto_type(pick)
        if p.get("type") is None and old_pick is not None and _shape(old_pick) != _shape(pick) and (old_chart or {}).get("type") == auto_type(old_pick):
            ctype = auto_type(pick)  # вид был подобран программой: при другой разбивке подбирается заново
        if want and ctype != want:
            note = {"from": want, "to": ctype, "why": allowed.get(want) or "auto"}
        chart = with_look(chart_for(pick, ctype, values, alias), old_chart, old_pick is not None and old_pick["dims"] == pick["dims"],
                          old_pick is not None and old_pick["measures"] == pick["measures"])
        source_id = "local" if is_file else entry["id"]
    else:
        if tile is not None and not editable(root, dash, tile) and not p.get("fresh"):
            raise ServiceError("bad_request", T("s_tile_foreign"), T("s_tile_foreign_fix"))
        pick, sql, today, opts = None, p["sql"], None, None  # type: ignore[assignment]
        auto_title = str(T("s_tile_sql_title"))
        source_id = p.get("source") or (old_step or {}).get("source") or "local"
        chart, ctype = old_chart, (old_chart or {}).get("type") or "table"

    was = pj.trust_store(ctx).is_trusted(root)
    old_auto = (old_pick or {}).get("title")
    given = (p.get("title") or "").strip()
    keep = tile is not None and tile.get("title") and tile.get("title") != old_auto  # название, данное человеком, выбор не меняет
    title = given or (tile["title"] if keep and tile is not None else auto_title)
    label = str(T("s_tile_label", title=title))
    with batch(root, label, now()):
        adoc = _own(ctx, root, dash)
        binding: dict[str, str] | None = None
        if pick is not None and pick["date"]:
            name = _period(dash, opts, pick["date"], today)
            if bs.PERIOD_PARAM not in adoc["params"]:
                prm = dash["params"][name]
                adoc["params"][bs.PERIOD_PARAM] = {k: v for k, v in prm.items() if k != "preset"}
                an.save(ctx, root, adoc, label)
            binding = {bs.PERIOD_PARAM: name}
        elif pick is not None:
            binding = {}
        reuse = not p.get("fresh") and tile is not None and old_step is not None and tile["analysis"] == adoc["id"] and _uses(root, adoc["id"], old_step["id"]) <= 1 \
            and not any(old_step["id"] in deps for sid, deps in an.graph(root, adoc).items() if sid != old_step["id"])
        draft: dict[str, Any] = {"kind": "sql", "title": title, "sql": sql, "source": source_id}
        if chart:
            draft["chart"] = {k: v for k, v in chart.items() if k != "look"}
        if reuse and old_step is not None:
            draft["id"] = old_step["id"]
        if pick is not None:
            draft["pick"] = pick
        _, step = an.apply_draft(ctx, root, adoc["id"], draft, p.get("author") or "user")
        if tile is None:
            page = p.get("page") or (pages[0]["id"] if pages else None)
            size = SIZE.get(ctype, DEFAULT_SIZE)
            tile = {"id": unique(f"t{len(dash['tiles']) + 1}", {t["id"] for t in dash["tiles"]}), "at": _place(dash, page, size)}
            if page:
                tile["page"] = page
            dash["tiles"].append(tile)
        if binding is None:  # свой запрос: параметры дашборда подставляются по именам, как у плитки из анализа
            chain, _ = dsh.chain_steps(root, an.load(root, adoc["id"]), step)
            binding = dsh.default_binding(dash, dsh.chain_used(root, adoc, chain))
        tile.update(analysis=adoc["id"], step=step["id"], title=title, params=binding)
        tile["ignores"] = [n for n in dash["params"] if n not in set(binding.values())]
        if chart:
            tile["view"] = chart
        _drop_compare(tile)
        dsh.save(ctx, root, dash, label)
    pj.trust_store(ctx).refresh_if(root, was)
    out: dict[str, Any] = {"tile": tile["id"], "type": ctype, "calc": True}
    if note:
        out["note"] = note
    return out


def _shape(p: dict[str, Any]) -> tuple[Any, ...]:
    return bool(p.get("grain")), tuple(p.get("dims") or ()), len(p["measures"]), p.get("unit")


def _drop_compare(tile: dict[str, Any]) -> None:
    """Сравнение бывает у числа и линии: у другого вида оно лишнее."""
    if tile.get("compare") and tile.get("view") and tile["view"].get("type") not in ("number", "line"):
        tile.pop("compare")
