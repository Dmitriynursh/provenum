"""Разговор на дашборде (0.5.0): изменения, которые предлагает модель, превращаются в плитки тем же кодом, что и сборка руками.

Модель не пишет в файл дашборда: она присылает список изменений (`dashboard_change`), служба выполняет его «начерно» по обычным правилам
(`tile_svc`, `compare`, `look`) и, если хоть одно не подходит, возвращает отказ со словами, как исправить. Одно небольшое изменение по
просьбе применяется сразу, несколько изменений и удаление — после согласия человека. Весь вызов — одна запись и одна отмена.

Отмена ответа (`undo`) возвращает только то, что сделала модель: каждая часть плитки сравнивается с тем, какой её оставила модель, и
правки человека, сделанные позже, остаются.
"""

from __future__ import annotations

import asyncio
import copy
import os
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from analyst.service import analyses as an
from analyst.service import build_svc as bs
from analyst.service import dashboards as dsh
from analyst.service import learn_svc
from analyst.service import look
from analyst.service import projects as pj
from analyst.service import tile_svc as ts
from analyst.service.errors import ServiceError
from analyst.service.files import batch, savepoint
from analyst.service.i18n import T
from analyst.service.rpc import Context
from analyst.service.util import now, unique

if TYPE_CHECKING:
    from analyst.agent.runtime import ToolOutcome, ToolRuntime

DATA_KEYS = ("table", "date", "grain", "measures", "dims")
PICK_KEYS = ("source", "table", "date", "grain", "measures", "dims")
LIMITED = ("bar", "pie", "stacked")
MAX_SHOWN = 60
SQL_SHOWN = 1500


def key_of(did: str) -> str:
    """Папка ходов дашборда рядом с папками анализов: номер анализа с подчёркивания не начинается."""
    return f"_dash_{did}"


def lock_of(ctx: Context, root: Path) -> asyncio.Lock:
    """Та же очередь, в которой стоят команды окна: изменение модели не ложится поверх недописанной правки человека."""
    return ctx.lock_for(os.path.normcase(os.path.abspath(str(root))))


def _bad(key: str, fix: str | None = None, **p: Any) -> ServiceError:
    return ServiceError("bad_request", T(key, **p), T(fix) if fix else None)


# --- что видит модель ---------------------------------------------------------------------------------------------------------


def steps_doc(root: Path, dash: dict[str, Any], selected: str | None = None) -> dict[str, Any]:
    """Шаги плиток как один «анализ»: по ним выбирается источник хода. Выделенная плитка идёт последней — у неё первенство."""
    docs: dict[str, Any] = {}
    steps = []
    tiles = [t for t in dash["tiles"] if dsh.is_step(t)]
    for t in sorted(tiles, key=lambda t: t["id"] == selected):
        aid = str(t.get("analysis"))
        try:
            doc = docs[aid] = docs.get(aid) or an.load(root, aid)
        except ServiceError:
            continue
        steps += [s for s in doc["steps"] if s["id"] == t.get("step")]
    return {"id": "", "title": dash["title"], "params": dash["params"], "steps": steps}


def _pick(root: Path, tile: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(шаг, выбор кнопками) плитки; шаг удалён — (None, None)."""
    if not dsh.is_step(tile):
        return None, None
    try:
        _, step = dsh._step_of(root, tile)  # noqa: SLF001
    except ServiceError:
        return None, None
    return step, ts.pick_of(root, tile["analysis"], step)


def _chart(tile: dict[str, Any], step: dict[str, Any] | None) -> dict[str, Any]:
    return dict(tile.get("view") or (step or {}).get("chart") or {})


MAX_SERIES = 5  # больше величин на одном графике не прочитать; таблице можно больше


def _range(dash: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    return next(((str(n), p) for n, p in dash["params"].items() if p.get("type") == "date_range"), None)


def _period(prm: dict[str, Any]) -> dict[str, str]:
    """Период словами человека: последний день входит."""
    return {"start": str(prm["start"]), "end": (date.fromisoformat(str(prm["end"])) - timedelta(days=1)).isoformat()}


def state_view(root: Path, dash: dict[str, Any], selected: str | None, with_sql: bool) -> dict[str, Any]:
    pages = dsh.pages_of(dash)
    tiles = []
    for t in sorted(dash["tiles"], key=lambda t: t["id"] != selected)[:MAX_SHOWN]:
        v: dict[str, Any] = {"id": t["id"], "title": t.get("title") or t["id"]}
        if t["id"] == selected:
            v["selected"] = True
        if pages:
            v["page"] = dsh.page_of(t, pages)
        if not dsh.is_step(t):
            v.update(kind=dsh.kind_of(t))
        else:
            step, pick = _pick(root, t)
            v["type"] = _chart(t, step).get("type") or "table"
            if pick is not None:
                v.update({k: x for k, x in ts.pick_view(pick).items() if k != "source" and x not in (None, [])})
            elif step is not None and with_sql:
                v["sql"] = an.sql_of(root, t["analysis"], step)[:SQL_SHOWN]
            if t.get("compare"):
                v["compare"] = t["compare"].get("with")
        tiles.append(v)
    rng = _range(dash)
    return {"title": dash["title"], **({"period": _period(rng[1])} if rng else {}), **({"pages": pages} if pages else {}), "tiles": tiles}


def task_text(root: Path, did: str, selected: str | None, level: int, rt: Any = None) -> str:
    """Раздел «[дашборд]» задания: правила и нынешнее состояние. Чисел из данных в нём нет; на уровне «только схема» нет и запросов."""
    from analyst.agent.tools import dump, frame_text
    from analyst.agent.words import W

    dash = dsh.load(root, did)
    if rt is not None:
        rt.allow_text(" ; ".join([dash["title"], *(str(t.get("title") or "") for t in dash["tiles"]), *(p["title"] for p in dsh.pages_of(dash))]))
    more = len(dash["tiles"]) - MAX_SHOWN
    parts = [W("das_head"), W("das_empty") if not dash["tiles"] else "", frame_text(dump(state_view(root, dash, selected, level > 1))), W("das_more", e0=more) if more > 0 else ""]
    return "\n\n" + "\n".join(p for p in parts if p)


# --- место на сетке -------------------------------------------------------------------------------------------------------------


def _hit(a: dict[str, int], b: dict[str, int]) -> bool:
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


def _mates(dash: dict[str, Any], page: str | None, but: str = "") -> list[dict[str, Any]]:
    pages = dsh.pages_of(dash)
    return [t for t in dash["tiles"] if t["id"] != but and t.get("at") and dsh.page_of(t, pages) == page]


def _tidy(dash: dict[str, Any], page: str | None) -> None:
    """Пустых строк сетки после переноса и удаления не остаётся (то же правило, что в окне)."""
    tiles = _mates(dash, page)
    rows = sorted({y for t in tiles for y in range(t["at"]["y"], t["at"]["y"] + t["at"]["h"])})
    at = {y: i for i, y in enumerate(rows)}
    for t in tiles:
        t["at"] = {**t["at"], "y": at[t["at"]["y"]]}


def _put(dash: dict[str, Any], tile: dict[str, Any], page: str | None, size: tuple[int, int], stay: bool) -> None:
    """Плитка на странице: на прежнем месте, если новый размер туда помещается, иначе на первом свободном."""
    if page:
        tile["page"] = page
    at = tile.get("at") or {}
    want = {"x": at.get("x", 0), "y": at.get("y", 0), "w": size[0], "h": size[1]}
    others = [t["at"] for t in _mates(dash, page, tile["id"])]
    if stay and at and want["x"] + want["w"] <= 12 and not any(_hit(want, b) for b in others):
        tile["at"] = want
        return
    rest = {**dash, "tiles": [t for t in dash["tiles"] if t["id"] != tile["id"]]}
    tile["at"] = ts._place(rest, page, size)  # noqa: SLF001


def _box(name: str, ctype: str, at: dict[str, int] | None) -> tuple[int, int]:
    w = {"small": 3, "medium": 6, "wide": 12}[name]
    if ctype in ("title", "text"):
        return w, (at or {}).get("h", 1)
    return w, 2 if ctype == "number" else 4


# --- одно изменение ---------------------------------------------------------------------------------------------------------------


def _find(dash: dict[str, Any], c: dict[str, Any]) -> dict[str, Any]:
    tid = c.get("tile")
    tile = next((t for t in dash["tiles"] if t["id"] == tid), None)
    if tile is None:
        raise _bad("s_chat_no_tile", "s_chat_no_tile_fix", tile=str(tid or "")[:40])
    return tile


def _page(dash: dict[str, Any], name: str) -> str:
    pages = dsh.pages_of(dash)
    low = name.strip().casefold()
    for p in pages:
        if p["id"] == name:
            return p["id"]
    for p in pages:
        if p["title"].strip().casefold() == low:
            return p["id"]
    raise _bad("s_chat_no_page", "s_chat_no_page_fix", page=name[:80])


def _add_page(dash: dict[str, Any], title: str) -> str:
    pages = dsh.pages_of(dash)
    if not pages and dash["tiles"]:  # первая добавленная страница превращает нынешний дашборд в страницу 1
        pages = [{"id": "p1", "title": str(T("s_chat_page_first"))}]
    if len(pages) >= dsh.MAX_PAGES:
        raise _bad("s_page_many", n=dsh.MAX_PAGES)
    if any(p["title"].strip().casefold() == title.casefold() for p in pages):
        raise _bad("s_chat_page_dup", title=title)
    for t in dash["tiles"]:
        t["page"] = dsh.page_of(t, pages)
    pid = unique(f"p{len(pages) + 1}", {p["id"] for p in pages})
    dash["pages"] = [*pages, {"id": pid, "title": title}]
    return pid


def describe(root: Path, dash: dict[str, Any], tile: dict[str, Any]) -> dict[str, Any]:
    """Плитка словами для списка изменений: составляет служба по тому, что получилось, а не модель."""
    pages = dsh.pages_of(dash)
    page = dsh.page_of(tile, pages)
    out: dict[str, Any] = {"title": tile.get("title") or tile["id"], "type": dsh.kind_of(tile), "page": next((p["title"] for p in pages if p["id"] == page), None),
                           "size": {"w": tile["at"]["w"], "h": tile["at"]["h"]}}
    if not dsh.is_step(tile):
        return {**out, "detail": str(tile.get("text") or "")[:200]}
    step, pick = _pick(root, tile)
    chart = _chart(tile, step)
    parts = [f"{pick['title']} · {pick['table']}" if pick else str(T("s_chat_own_query"))]
    if chart.get("limit") and chart.get("type") in LIMITED:
        parts.append(str(T("s_chat_top", n=chart["limit"])))
    if (chart.get("look") or {}).get("names"):
        parts.append(str(T("s_chat_named", names=", ".join(chart["look"]["names"].values())[:160])))
    if tile.get("compare"):
        parts.append(str(T(f"s_chat_cmp_{tile['compare'].get('with')}")))
    return {**out, "type": chart.get("type") or "table", "detail": "; ".join(parts)}


def _diff(was: dict[str, Any], now_: dict[str, Any]) -> dict[str, Any]:
    return {k: was[k] for k in was if was[k] != now_.get(k)}


def _names(rt: Any, dash: dict[str, Any], c: dict[str, Any], every: list[dict[str, Any]]) -> None:
    """Число из данных в названии или тексте — без доказательства: отказ. Можно числа из вопроса, годы периода и сам предел «топ N»."""
    ok = {str(c.get("limit") or ts.BAR_LIMIT)}
    rng = _range(dash)
    if rng:
        ok |= {v[:4] for v in _period(rng[1]).values()}
    ok |= {str(x[k])[:4] for x in every for k in ("start", "end") if x.get(k)}
    for text in (c.get("title"), c.get("text"), *(n["label"] for n in c.get("names") or [])):
        bad = [f for f in rt.foreign_numbers(text or "") if f not in ok]
        if bad:
            raise _bad("s_chat_number", "s_chat_number_fix", what=", ".join(bad))


class Tables:
    """Что можно выбрать в каждой таблице вызова: читается (и при первом касании изучается) до очереди проекта."""

    def __init__(self, ctx: Context, root: Path, source: str, rt: Any, say: Any) -> None:
        self._ctx, self._root, self.source, self._rt, self._say = ctx, root, source, rt, say
        self._got: dict[str, dict[str, Any]] = {}

    async def get(self, name: str) -> dict[str, Any]:
        if name in self._got:
            return self._got[name]
        tables = {t.name: t for t in self._rt.knowledge.tables()}
        hit = learn_svc.resolve([name], tables)
        full = next(iter(hit)) if len(hit) == 1 else self._rt._find_table(name).name  # noqa: SLF001 - нет такой: отказ с похожими названиями
        await self._rt.guard_tables([full], data=True)  # права и таблицы, которыми человек ограничил вопрос
        short = full.removeprefix("main.") if self.source == "local" else full
        got = await bs.options(self._ctx, self._root, pj.load_doc(self._root), self.source, short, self._say)
        self._got[name] = self._got[full] = self._got[short] = got
        return got

    def allowed(self) -> dict[str, Any]:
        """Подсказка к отказу: из чего выбирать."""
        out = {}
        for o in {id(v): v for v in self._got.values()}.values():
            out[o["table"]] = {"dates": [d["column"] for d in o["dates"]], "measures": {m["column"]: m["aggs"] for m in o["measures"][:40]},
                               "dims": [d["column"] for d in [*o["dims"], *o["moreDims"]]][:60]}
        return out


def _new_pick(c: dict[str, Any], old: dict[str, Any] | None, o: dict[str, Any]) -> dict[str, Any]:
    same = old is not None and old["table"] == o["table"] and old["source"] == o["source"]
    base = ts.pick_view(old) if same and old is not None else {"date": o["dates"][0]["column"] if o["dates"] else None, "grain": None, "measures": None, "dims": []}
    p = {**base, "source": o["source"], "table": o["table"]}
    if "date" in c:
        p["date"] = None if c["date"] == "none" else c["date"]
        if p["date"] is None:
            p["grain"] = None
    if "grain" in c:
        p["grain"] = None if c["grain"] == "none" else c["grain"]
    if "dims" in c:
        p["dims"] = list(c["dims"])
    if "measures" in c:
        p["measures"] = [{"column": m.get("column"), "agg": m["agg"]} for m in c["measures"]]
    if not p["measures"]:
        raise _bad("s_chat_no_measures")
    return {k: p[k] for k in PICK_KEYS}


def _result_chart(c: dict[str, Any], cols: list[str]) -> dict[str, Any]:
    named = [*([c["x"]] if c.get("x") else []), *c.get("y", []), *([c["series"]] if c.get("series") else [])]
    missing = [n for n in named if n not in cols]
    if missing:
        raise _bad("s_chat_no_column", columns=", ".join(missing), have=", ".join(cols[:40]))
    kind = c.get("type") or ("number" if len(cols) == 1 else "table")
    if kind != "table" and len(c.get("y") or []) > MAX_SERIES:
        raise _bad("s_chat_many_y", n=MAX_SERIES)
    y = list(c.get("y") or ([cols[-1]] if kind == "number" else cols if kind == "table" else []))
    if kind in ("table", "number", "histogram"):
        return look.check_chart({"type": kind, "y": y[:1] if kind != "table" else y})
    if not c.get("x") or not y:
        raise _bad("s_chat_need_xy")
    chart: dict[str, Any] = {"type": kind, "x": c["x"], "y": y}
    if kind == "combo":
        chart.update(y=y[:1], lines=y[1:])
    elif kind == "map":
        chart = {"type": "map", "place": c["x"], "y": y[:1]}
    elif kind == "pivot":
        chart = {"type": "pivot", "rows": [c["x"]], "cols": [c["series"]] if c.get("series") else [], "y": y[:1]}
    elif c.get("series"):
        chart["series"] = c["series"]
    if c.get("limit") and kind in LIMITED:
        chart["limit"] = c["limit"]
    return look.check_chart(chart)


async def _tile_data(ctx: Context, root: Path, dash: dict[str, Any], c: dict[str, Any], tile: dict[str, Any] | None, page: str | None, tables: Tables, rt: Any) -> dict[str, Any]:
    """Данные и вид плитки: выбором, результатом запроса или сменой вида. Возвращает плитку дашборда."""
    from analyst.contracts import CheckState

    step, old = _pick(root, tile) if tile is not None else (None, None)
    common: dict[str, Any] = {"fresh": True, "author": "agent", **({"tile": tile["id"]} if tile is not None else {"page": page} if page else {}), **({"title": c["title"]} if c.get("title") else {})}
    if c.get("result"):
        rec = rt.results.get(c["result"])
        if rec is None:
            raise _bad("s_chat_no_result", "s_chat_no_result_fix", ref=c["result"][:40])
        if rec.state is CheckState.BLOCKED:
            raise _bad("s_chat_result_blocked", ref=c["result"])
        if not c.get("title"):
            raise _bad("s_chat_need_title")
        sql = rec.result.query.sql
        lost = [n for n in dict.fromkeys(an.PARAM_RE.findall(sql)) if n not in dash["params"]]
        if lost:
            raise _bad("s_chat_param", "s_chat_param_fix", names=", ".join(lost))
        chart = _result_chart(c, [x.name for x in rec.result.columns])
        made = await ts.save_tile(ctx, root, dash, {**common, "sql": sql, "source": tables.source})
        out = next(t for t in dash["tiles"] if t["id"] == made["tile"])
        out["view"] = chart
        if tile is None:
            _put(dash, out, page, ts.SIZE.get(chart["type"], ts.DEFAULT_SIZE), False)
        ts._drop_compare(out)  # noqa: SLF001
        return out
    if tile is None or any(k in c for k in DATA_KEYS):
        name = c.get("table") or (old or {}).get("table")
        if not name:
            raise _bad("s_chat_hand" if tile is not None else "s_chat_need_table", "s_chat_hand_fix" if tile is not None else None)
        pick = _new_pick(c, old, await tables.get(name))
        if tile is not None and old is not None and not c.get("title") and tile.get("title") != old.get("title") and (pick["measures"] != old["measures"] or pick["table"] != old["table"]):
            raise _bad("s_chat_retitle", title=tile.get("title") or tile["id"])  # название говорило о другом числе: оставить его нельзя
        made = await ts.save_tile(ctx, root, dash, {**common, "pick": pick, **({"type": c["type"]} if c.get("type") else {})})
        out = next(t for t in dash["tiles"] if t["id"] == made["tile"])
        if c.get("type") and made["type"] != c["type"]:
            _, got = _pick(root, out)
            fit = [k for k, why in ts.kinds(got or pick).items() if why is None]
            raise ServiceError("bad_request", T("s_chat_kind", kind=c["type"]), T("s_chat_kind_fix", kinds=", ".join(fit)))
        return out
    if c.get("type") and tile is not None:
        if old is not None:
            fit = [k for k, why in ts.kinds(old).items() if why is None]
            if c["type"] not in fit:
                raise ServiceError("bad_request", T("s_chat_kind", kind=c["type"]), T("s_chat_kind_fix", kinds=", ".join(fit)))
            await ts.save_tile(ctx, root, dash, {"tile": tile["id"], "type": c["type"]})
        else:
            cur = _chart(tile, step)
            keep = {k: v for k, v in cur.items() if k in ("x", "y", "series", "sort", "limit", "look")}
            chart = {**keep, "type": c["type"], **{k: c[k] for k in ("x", "y", "series") if c.get(k)}}
            if c["type"] not in ("table", "number") and not (chart.get("x") and chart.get("y")):
                raise _bad("s_chat_need_xy")
            tile["view"] = look.check_chart(chart)
            ts._drop_compare(tile)  # noqa: SLF001
    return tile  # type: ignore[return-value]


def _extras(root: Path, dash: dict[str, Any], tile: dict[str, Any], c: dict[str, Any], fresh: bool) -> None:
    """Название, «топ N», сравнение, страница и размер."""
    from analyst.service import compare as cmp

    step, pick = _pick(root, tile)
    chart = _chart(tile, step)
    kind = chart.get("type") or "table"
    if c.get("title"):
        tile["title"] = c["title"].strip()
    if c.get("text"):
        if dsh.is_step(tile):
            raise _bad("s_chat_text_tile")
        tile["text"] = c["text"].strip()
    if c.get("limit") and not c.get("result"):
        if kind not in LIMITED or (pick or {}).get("grain"):
            raise _bad("s_chat_limit")
        tile["view"] = look.check_chart({**chart, "limit": c["limit"]})
    if c.get("names"):
        if not dsh.is_step(tile):
            raise _bad("s_chat_names_text")
        chart = _chart(tile, step)
        lk = chart.get("look") or {}
        tile["view"] = look.check_chart({**chart, "look": {**lk, "names": {**(lk.get("names") or {}), **{n["column"]: n["label"].strip() for n in c["names"] if n["label"].strip()}}}})
    if c.get("compare") == "none":
        tile.pop("compare", None)
    elif c.get("compare"):
        if kind not in ("number", "line"):
            raise _bad("s_chat_cmp_kind")
        if not any(dash["params"].get(v, {}).get("type") == "date_range" for v in (tile.get("params") or {}).values()):
            raise _bad("s_chat_cmp_period")
        tile["compare"] = cmp.check_compare(root, {"with": c["compare"]})
    page = dsh.page_of(tile, dsh.pages_of(dash))
    to = _page(dash, c["page"]) if c.get("page") else page
    if to != page or c.get("size"):
        box = _box(c["size"], kind if dsh.is_step(tile) else dsh.kind_of(tile), tile.get("at")) if c.get("size") else (tile["at"]["w"], tile["at"]["h"])
        _put(dash, tile, to, box, to == page and not fresh)
        if to != page:
            _tidy(dash, page)


async def _one(ctx: Context, root: Path, dash: dict[str, Any], c: dict[str, Any], every: list[dict[str, Any]], tables: Tables, rt: Any) -> dict[str, Any]:
    op = c["op"]
    _names(rt, dash, c, every)
    if op == "add_page":
        if not c.get("title"):
            raise _bad("s_chat_need_title")
        _add_page(dash, c["title"].strip()[:80])
        return {"op": op, "title": c["title"].strip()[:80]}
    if op == "rename_page":
        if not c.get("title") or not c.get("page"):
            raise _bad("s_chat_need_title")
        pid = _page(dash, c["page"])
        was = next(p["title"] for p in dsh.pages_of(dash) if p["id"] == pid)
        dash["pages"] = [{**p, "title": c["title"].strip()[:80]} if p["id"] == pid else p for p in dsh.pages_of(dash)]
        return {"op": op, "title": c["title"].strip()[:80], "was": {"title": was}}
    if op == "set_period":
        rng = _range(dash)
        if rng is None:  # пустой дашборд: период появляется сразу, плитки встанут уже под него
            return {"op": op, "title": "", **_new_period(root, dash, c)}
        return {"op": op, "title": "", **_set_period(root, dash, rng[0], c)}
    if op == "add_text":
        if not c.get("text"):
            raise _bad("s_chat_need_text")
        page = _page(dash, c["page"]) if c.get("page") else dsh.page_of({}, dsh.pages_of(dash))
        tid = unique(f"t{len(dash['tiles']) + 1}", {t["id"] for t in dash["tiles"]})
        size = _box(c.get("size", "wide"), "text", {"h": 1 + len(c["text"]) // 160})
        tile = {**dsh._text_tile({"id": tid, "title": c.get("title") or str(T("s_exports_text_plain")), "text": c["text"]}, "text", ts._place(dash, page, size)), **({"page": page} if page else {})}  # noqa: SLF001
        dash["tiles"].append(tile)
        return {"op": op, "tile": tid, **describe(root, dash, tile)}
    if op == "add_tile":
        page = _page(dash, c["page"]) if c.get("page") else dsh.page_of({}, dsh.pages_of(dash))
        tile = await _tile_data(ctx, root, dash, c, None, page, tables, rt)
        _extras(root, dash, tile, {k: v for k, v in c.items() if k != "page"}, True)
        return {"op": op, "tile": tile["id"], **describe(root, dash, tile)}
    tile = _find(dash, c)
    was = describe(root, dash, tile)
    if op == "remove_tile":
        page = dsh.page_of(tile, dsh.pages_of(dash))
        dash["tiles"] = [t for t in dash["tiles"] if t["id"] != tile["id"]]
        _tidy(dash, page)
        return {"op": op, "tile": tile["id"], **was}
    if op == "change_tile" and dsh.is_step(tile):
        tile = await _tile_data(ctx, root, dash, c, tile, None, tables, rt)
    if op == "move_tile" and not c.get("page") and not c.get("size"):
        raise _bad("s_chat_move_what")
    _extras(root, dash, tile, c if op == "change_tile" else {k: v for k, v in c.items() if k in ("page", "size")}, False)
    done = describe(root, dash, tile)
    diff = _diff(was, done)
    if not diff:
        raise _bad("s_chat_same", title=done["title"])
    return {"op": op, "tile": tile["id"], **done, "was": diff}


def _new_period(root: Path, dash: dict[str, Any], c: dict[str, Any]) -> dict[str, Any]:
    """Первый период дашборда. Имя `period`: его модель и пишет в запросах ({{period.start}})."""
    from analyst.service import build_svc as bs
    from analyst.service import presets as pr

    name = unique(bs.PERIOD_PARAM, set(dash["params"]))
    lo, hi = bs.default_period(None, pr.today_of(root))
    if c.get("preset") or c.get("start"):
        # запасное значение не должно совпасть с названным: иначе установка сочла бы, что менять нечего
        lo = lo.replace(year=lo.year - 50)
    dash["params"].update(an.params_store([{"name": name, "label": str(T("s_bo_param")), "type": "date_range",
                                            "value": {"start": lo.isoformat(), "end": hi.isoformat()}}]))
    try:
        got = _set_period(root, dash, name, c)
    except ServiceError:
        dash["params"].pop(name, None)
        raise
    return {"period": got["period"], "was": {}}


def _set_period(root: Path, dash: dict[str, Any], name: str, c: dict[str, Any]) -> dict[str, Any]:
    from analyst.service import presets as pr

    prm = dash["params"][name]
    was = _period(prm)
    if c.get("preset"):
        lo, hi = pr.period_of(c["preset"], pr.today_of(root))
        value: dict[str, Any] = {"start": lo.isoformat(), "end": hi.isoformat(), "preset": c["preset"]}
    elif c.get("start") and c.get("end"):
        try:
            value = {"start": date.fromisoformat(c["start"]).isoformat(), "end": (date.fromisoformat(c["end"]) + timedelta(days=1)).isoformat()}
        except (ValueError, OverflowError):
            raise _bad("s_chat_dates") from None
    else:
        raise _bad("s_chat_dates")
    new = an.params_store([{"name": name, "label": prm.get("label") or name, "type": "date_range", "value": value}], presets=True)[name]
    prm.pop("preset", None)
    prm.update({k: v for k, v in new.items() if k != "label"})
    if _period(prm) == was:
        raise _bad("s_chat_same", title=str(T("s_bo_param")))
    return {"period": _period(prm), "was": {"period": was}}


# --- весь вызов -------------------------------------------------------------------------------------------------------------------


class _Abort(Exception):
    pass


def _snapshot(dash: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy({k: dash.get(k) or ({} if k == "params" else []) for k in ("params", "tiles", "pages")})


def _ignores(dash: dict[str, Any]) -> None:
    for t in dash["tiles"]:
        if dsh.is_step(t):
            t["ignores"] = [n for n in dash["params"] if n not in set((t.get("params") or {}).values())]


async def perform(ctx: Context, root: Path, did: str, changes: list[tuple[int, dict[str, Any]]], tables: Tables, rt: Any, label: str, *, dry: bool) -> dict[str, Any]:
    """Выполняет изменения одной записью. `dry` или хоть один отказ — на диск не пишется ничего. Вызывается в очереди проекта (`lock_of`)."""
    from analyst.agent.runtime import ToolFailure

    dash = dsh.load(root, did)
    before = _snapshot(dash)
    items: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []
    every = [c for _, c in changes]
    was = pj.trust_store(ctx).is_trusted(root)
    try:
        with batch(root, label, now()):
            for n, c in changes:
                keep = copy.deepcopy(dash)
                try:
                    with savepoint():
                        items.append({"id": f"c{n}", **await _one(ctx, root, dash, c, every, tables, rt)})
                except (ServiceError, ToolFailure) as err:
                    dash.clear()
                    dash.update(keep)
                    fix = getattr(err, "hint", None) or getattr(err, "fix", None) or ""
                    problems.append({"change": n, "op": c["op"], "message": str(err.message), **({"fix": str(fix)} if fix else {})})
            first = dash.get("pages") or []
            for it in items:  # первая страница и так подразумевается: в списке названа только другая
                if it["op"] in ("add_tile", "add_text") and first and it.get("page") == first[0]["title"]:
                    it["page"] = None
            _ignores(dash)
            dash["layout"] = 2
            dsh.save(ctx, root, dash, label)
            if dry or problems:
                raise _Abort
    except _Abort:
        return {"items": items, "problems": problems}
    pj.trust_store(ctx).refresh_if(root, was)
    return {"items": items, "problems": [], "before": before, "after": _snapshot(dash)}


def needs_consent(changes: list[dict[str, Any]], made: set[str], used: bool) -> bool:
    """Согласие нужно, когда изменений больше одного или что-то убирается. Доводка плиток, которые этот же ответ уже сделал, — без вопроса."""
    fresh = [c for c in changes if c["op"] != "add_page" and c.get("tile") not in made]
    return bool(fresh) and (used or len(fresh) > 1 or any(c["op"] == "remove_tile" for c in fresh))


def without(changes: list[tuple[int, dict[str, Any]]], skip: set[str]) -> list[tuple[int, dict[str, Any]]]:
    """Что осталось после снятых человеком галочек. Страница, на которую больше ничего не кладётся, не добавляется."""
    left = [(n, c) for n, c in changes if f"c{n}" not in skip]
    if len(left) == len(changes):
        return left
    named = {str(c.get("page") or "").strip().casefold() for _, c in left if c["op"] != "add_page"}
    was = {str(c.get("page") or "").strip().casefold() for _, c in changes if c["op"] != "add_page"}
    return [(n, c) for n, c in left if c["op"] != "add_page" or str(c.get("title") or "").strip().casefold() in named or str(c.get("title") or "").strip().casefold() not in was]


def tile_states(root: Path, did: str, ids: list[str], rows: bool) -> list[dict[str, Any]]:
    """Что вышло после расчёта: состояние проверок без значений — их модель получает только через query_run и по его правилам."""
    dash = dsh.load(root, did)
    out = []
    for t in dash["tiles"]:
        if t["id"] not in ids or not dsh.is_step(t):
            continue
        v: dict[str, Any] = {"tile": t["id"], "title": t.get("title") or t["id"]}
        try:
            st = dsh.status(root, dash, t)
            run = (st["ns"]["info"] or {}).get("run") or st["run"] or {}
            v["state"] = st["ns"]["state"]
            if run.get("error"):
                v["error"] = str((run["error"] or {}).get("code") or "error")
            elif rows and run.get("rows") == 0:
                v["empty"] = True  # за выбранный период строк нет: модели об этом надо сказать человеку
            bad = [f["id"] for f in run.get("findings", []) if f["result"] in ("blocked", "warning")]
            if bad:
                v["checks"] = bad
        except ServiceError as err:
            v.update(state="blocked", error=err.code)
        out.append(v)
    return out


async def change(ctx: Context, t: Any, human: Any, source: str, rt: ToolRuntime, args: dict[str, Any], say: Any) -> ToolOutcome:
    """Инструмент `dashboard_change`: черновая проверка, согласие человека, запись одной отменой, расчёт плиток."""
    from analyst.agent.runtime import ToolFailure, ToolOutcome
    from analyst.agent.tools import render

    root, did = t.root, t.dashboard
    changes = list(enumerate(args["changes"], 1))
    tables = Tables(ctx, root, source, rt, say)
    label = str(T("s_chat_label", text=t.text[:60]))

    def refuse(problems: list[dict[str, Any]]) -> ToolOutcome:
        head = {"ok": False, "error": {"code": "bad_change", "message": str(T("s_chat_refused")), "fix": str(T("s_chat_refused_fix")), "retryable": False}}
        return ToolOutcome(render(head, {"problems": problems, **({"tables": tables.allowed()} if tables.allowed() else {})}), {"failed": "bad_change"})

    early = []
    dash = dsh.load(root, did)
    for n, c in changes:  # изучение таблиц и вопрос о границе — до очереди проекта: они могут ждать базу и человека
        name = c.get("table")
        if not name and c["op"] == "change_tile" and any(k in c for k in DATA_KEYS):
            tile = next((x for x in dash["tiles"] if x["id"] == c.get("tile")), None)
            name = ((_pick(root, tile)[1] if tile else None) or {}).get("table")
        if name:
            try:
                await tables.get(name)
            except (ServiceError, ToolFailure) as err:
                fix = getattr(err, "hint", None) or getattr(err, "fix", None) or ""
                early.append({"change": n, "op": c["op"], "message": str(err.message), **({"fix": str(fix)} if fix else {})})
    if early:
        return refuse(early)

    async with lock_of(ctx, root):
        got = await perform(ctx, root, did, changes, tables, rt, label, dry=True)
    if got["problems"]:
        return refuse(got["problems"])
    board: dict[str, Any] = {"id": f"b{len(t.boards) + 1}", "state": "applied", "items": got["items"]}
    skipped: list[str] = []
    comment = ""
    if needs_consent([c for _, c in changes], t.made, t.asked):
        board["state"] = "proposed"
        t.boards.append(board)
        accept, skip, comment = await human.decide()
        left = without(changes, set(skip)) if accept else []
        skipped = [i["title"] for i in got["items"] if i["id"] in skip]
        t.asked = True
        if not left:
            board["state"] = "declined"
            return ToolOutcome(render({"ok": True, "applied": False, "declined_by_person": True, **({"comment": comment} if comment else {})}), {"board": board["id"], "state": "declined"})
        changes = left
    else:
        t.boards.append(board)
        t.asked = t.asked or any(c["op"] != "add_page" and c.get("tile") not in t.made for _, c in changes)
    try:
        async with lock_of(ctx, root):
            got = await perform(ctx, root, did, changes, tables, rt, label, dry=False)
    except BaseException:
        board["state"] = "discarded"
        raise
    if got["problems"]:  # пока человек думал, дашборд изменился
        board["state"] = "discarded"
        return refuse(got["problems"])
    board.update(state="applied", items=got["items"])
    t.undo.append({"before": got["before"], "after": got["after"]})
    ids = [i["tile"] for i in got["items"] if i.get("tile") and i["op"] != "remove_tile"]
    t.made |= set(ids)
    human.saved()
    ctx.emit({"type": "dashboard.changed", "project": str(root), "dashboard": did})
    ctx.emit({"type": "project.changed", "project": str(root)})
    todo = None if any(i["op"] == "set_period" for i in got["items"]) else ids
    if todo is None:
        todo = [x["id"] for x in dsh.load(root, did)["tiles"] if dsh.is_step(x)]
    if todo:
        say(T("s_chat_calc"))
        await dsh.refresh(ctx, root, did, lambda *_: None, None, todo)
    states = tile_states(root, did, todo, int(rt.policy.level) > 1)
    head: dict[str, Any] = {"ok": True, "applied": True, **({"comment": comment} if comment else {})}
    return ToolOutcome(render(head, {"tiles": states, **({"skipped_by_person": skipped} if skipped else {})}, ("tiles",)), {"board": board["id"], "state": "applied"})


# --- отмена ответа ------------------------------------------------------------------------------------------------------------------

GROUPS = (("analysis", "step", "params", "view"), ("compare",), ("title",), ("text",))


def _part(t: dict[str, Any], keys: tuple[str, ...]) -> list[Any]:
    return [t.get(k) for k in keys]


def _take(cur: dict[str, Any], src: dict[str, Any], keys: tuple[str, ...]) -> None:
    for k in keys:
        if src.get(k) is None:
            cur.pop(k, None)
        else:
            cur[k] = copy.deepcopy(src[k])


def revert(dash: dict[str, Any], before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Возвращает на дашборд то, что было до изменений модели. Часть, которую человек с тех пор поменял, остаётся; её названия — в ответе."""
    b, a = {t["id"]: t for t in before["tiles"]}, {t["id"]: t for t in after["tiles"]}
    kept: list[str] = []
    tiles: list[dict[str, Any]] = []
    for c in dash["tiles"]:
        if c["id"] in a and c["id"] not in b:  # плитка модели
            if all(_part(c, g) == _part(a[c["id"]], g) for g in GROUPS):
                continue
            kept.append(c.get("title") or c["id"])
        tiles.append(c)
    dash["tiles"] = tiles
    here = {t["id"]: t for t in tiles}
    place: list[dict[str, Any]] = []
    for tid, old in b.items():
        if tid not in a:
            if tid not in here:
                back = copy.deepcopy(old)
                tiles.append(back)
                place.append(back)
            continue
        c = here.get(tid)
        if c is None:
            continue  # человек сам убрал эту плитку
        mine = False
        for g in GROUPS:
            if _part(old, g) == _part(a[tid], g):
                continue
            if _part(c, g) == _part(a[tid], g):
                _take(c, old, g)
            else:
                mine = True
        if mine:
            kept.append(c.get("title") or tid)
        spot = ("at", "page")
        if _part(old, spot) != _part(a[tid], spot) and _part(c, spot) == _part(a[tid], spot):
            _take(c, old, spot)
            place.append(c)
    # периоды
    used = {v for t in tiles for v in (t.get("params") or {}).values()}
    for name, p in after["params"].items():
        cur = dash["params"].get(name)
        if cur is None:
            continue
        if name not in before["params"]:
            if name not in used:
                dash["params"].pop(name)
        elif p != before["params"][name]:
            if cur == p:
                dash["params"][name] = copy.deepcopy(before["params"][name])
            else:
                kept.append(str(p.get("label") or name))
    # страницы
    bp, ap = {p["id"]: p["title"] for p in before["pages"]}, {p["id"]: p["title"] for p in after["pages"]}
    pages = dsh.pages_of(dash)
    if pages:
        busy = {dsh.page_of(t, pages) for t in tiles}
        out = []
        for p in pages:
            if p["id"] in ap and p["id"] not in bp and p["id"] not in busy and p["title"] == ap[p["id"]]:
                continue
            if p["id"] in bp and bp[p["id"]] != ap.get(p["id"]) and p["title"] == ap.get(p["id"]):
                p = {**p, "title": bp[p["id"]]}
            out.append(p)
        if not bp and len(out) <= 1 and all(p["id"] in ap for p in out):
            out = []
        dash["pages"] = out
        for t in tiles:
            if not out:
                t.pop("page", None)
            else:
                t["page"] = dsh.page_of(t, out)
    # место: вернувшаяся плитка занимает прежнее; занято человеком — первое свободное
    now_pages = dsh.pages_of(dash)
    for t in place:
        page = dsh.page_of(t, now_pages)
        if any(_hit(t["at"], m["at"]) for m in _mates(dash, page, t["id"])):
            _put(dash, t, page, (t["at"]["w"], t["at"]["h"]), False)
    for page in {dsh.page_of(t, now_pages) for t in tiles}:
        _tidy(dash, page)
    _ignores(dash)
    return list(dict.fromkeys(kept))


def undo(ctx: Context, root: Path, did: str, pairs: list[dict[str, Any]], text: str) -> list[str]:
    dash = dsh.load(root, did)
    kept: list[str] = []
    for p in reversed(pairs):
        kept += revert(dash, p["before"], p["after"])
    dsh.save(ctx, root, dash, str(T("s_chat_undo_label", text=text[:60])))
    ctx.emit({"type": "dashboard.changed", "project": str(root), "dashboard": did})
    ctx.emit({"type": "project.changed", "project": str(root)})
    return list(dict.fromkeys(kept))
