"""Дашборды: `dashboards/<id>.yaml`, плитки ссылаются на шаги анализов, параметры подставляются как значения.

Результат плитки хранится отдельно от результата шага (`.local/runs/_dash/`): смена периода на дашборде не трогает анализ.
Параметр дашборда действует на плитку, только если назван в `params` плитки (шаг → параметр дашборда); остальные плитка перечисляет в `ignores`.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from analyst.service import analyses as an
from analyst.service import dfilter
from analyst.service import knowledge_svc as ks
from analyst.service import learn_svc
from analyst.service import projects as pj
from analyst.service import yamlio
from analyst.service.errors import ServiceError, render_error
from analyst.service.files import write_json_atomic
from analyst.service.rpc import Context
from analyst.service.util import cell, now, slug, unique
from analyst.service.i18n import T

PREVIEW_ROWS = 100
DASH_ORDER = ("format", "title", "own", "layout", "params", "filters", "pages", "tiles")
TILE_ORDER = ("id", "page", "main", "kind", "analysis", "step", "title", "text", "at", "params", "ignores", "view", "compare")
KINDS = ("step", "title", "text")
MAX_TEXT = 5000
MAX_PAGES = 30


def path_of(did: str) -> str:
    return f"dashboards/{did}.yaml"


def kind_of(tile: dict[str, Any]) -> str:
    return tile.get("kind") if tile.get("kind") in KINDS else "step"


def is_step(tile: dict[str, Any]) -> bool:
    return kind_of(tile) == "step"


def pages_of(dash: dict[str, Any]) -> list[dict[str, str]]:
    """Страницы дашборда. Пусто — страница одна и без имени: так открываются дашборды прежних версий."""
    raw = dash.get("pages")
    return [{"id": str(p["id"]), "title": str(p.get("title") or p["id"])} for p in raw if isinstance(p, dict) and p.get("id")] if isinstance(raw, list) else []


def page_of(tile: dict[str, Any], pages: list[dict[str, str]]) -> str | None:
    """Страница плитки; неизвестная или не названная — первая: плитка никогда не пропадает молча."""
    if not pages:
        return None
    return tile["page"] if tile.get("page") in {p["id"] for p in pages} else pages[0]["id"]


def in_order(dash: dict[str, Any]) -> list[tuple[str | None, list[dict[str, Any]]]]:
    """Плитки по страницам в порядке чтения: так они идут в файл выгрузки. У страницы без текста порядок прежний, как в файле дашборда."""
    pages = pages_of(dash)
    out = []
    for title, pid in [(p["title"], p["id"]) for p in pages] or [(None, None)]:
        tiles = [t for t in dash["tiles"] if page_of(t, pages) == pid]
        if pages or any(not is_step(t) for t in tiles):
            tiles.sort(key=lambda t: ((t.get("at") or {}).get("y", 0), (t.get("at") or {}).get("x", 0)))
        out.append((title, tiles))
    return out


def ids(root: Path) -> list[str]:
    files = pj.files_of(root)
    return sorted(f[:-5] for f in files.listdir("dashboards") if f.endswith(".yaml"))


def load(root: Path, did: str) -> dict[str, Any]:
    text = pj.files_of(root).read(path_of(did))
    if text is None:
        raise ServiceError("not_found", T("s_dashboards_001"))
    try:
        doc = yamlio.load(text)
    except Exception:  # noqa: BLE001
        raise ServiceError("bad_request", T("s_dashboards_002")) from None
    doc = doc if isinstance(doc, dict) else {}
    doc["id"] = did
    doc.setdefault("title", did)
    doc.setdefault("params", {})
    doc.setdefault("tiles", [])
    if not isinstance(doc.get("filters"), list):
        doc["filters"] = []
    return doc


def dump(doc: dict[str, Any]) -> str:
    tiles = [yamlio.ordered({k: v for k, v in t.items() if v not in (None,)}, TILE_ORDER) for t in doc["tiles"]]
    body = {k: v for k, v in doc.items() if k != "id" and not (k in ("filters", "pages", "own") and not v)}  # пустой список фильтров в файл не пишется: прежние файлы не меняются
    return yamlio.dump(yamlio.ordered({**body, "format": 1, "tiles": tiles}, DASH_ORDER))


def save(ctx: Context, root: Path, doc: dict[str, Any], label: str) -> None:
    was = pj.trust_store(ctx).is_trusted(root)
    pj.files_of(root).apply({path_of(doc["id"]): dump(doc)}, label, now())
    pj.trust_store(ctx).refresh_if(root, was)


def _used_elsewhere(root: Path, aid: str, did: str) -> bool:
    for other in ids(root):
        if other == did:
            continue
        try:
            tiles = load(root, other)["tiles"]
        except ServiceError:
            return True  # не прочитали — не удаляем
        for t in tiles:
            if t.get("analysis") == aid or ((t.get("compare") or {}).get("plan") or {}).get("analysisId") == aid:
                return True
    return False


def delete(ctx: Context, root: Path, did: str) -> None:
    doc = load(root, did)
    changes: dict[str, str | None] = {path_of(did): None}
    own = str(doc.get("own") or "")
    files = pj.files_of(root)
    if own and own in an.list_ids(root) and an.load(root, own).get("forDashboard") == did and not _used_elsewhere(root, own, did):
        changes.update({f"{an.adir(own)}/{name}": None for name in files.listdir(an.adir(own))})  # служебный анализ уходит вместе с дашбордом, одной отменой
    was = pj.trust_store(ctx).is_trusted(root)
    files.apply(changes, T("s_dashboards_003"), now())
    pj.trust_store(ctx).refresh_if(root, was)


# --- плитки ---------------------------------------------------------------------------------------------------------------


def tile_key(did: str, tid: str) -> tuple[str, str]:
    """Только для отметки «что считалось в последний раз»; сами результаты лежат по отпечатку цепочки."""
    return "_dash", f"{did}__{tid}"


def _marker(root: Path, did: str, tid: str) -> Path:
    return root / ".local" / "dashboards" / f"{did}__{tid}.json"


def _step_of(root: Path, tile: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    doc = an.load(root, tile["analysis"])
    step = next((s for s in doc["steps"] if s["id"] == tile["step"]), None)
    if step is None or step.get("kind") != "sql":
        raise ServiceError("not_found", T("s_dashboards_004"), T("s_dashboards_005"))
    return doc, step


def effective_params(dash: dict[str, Any], tile: dict[str, Any], adoc: dict[str, Any], override: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Параметры шагов для плитки: значения анализа, поверх них — привязанные параметры дашборда, а при провале — суженный период."""
    params = {k: dict(v) for k, v in adoc["params"].items()}
    for step_param, dash_param in (tile.get("params") or {}).items():
        src = dash["params"].get(dash_param)
        if src is None:
            raise ServiceError("bad_param", T("s_dashboards_006", dash_param=dash_param))
        if step_param in params and params[step_param].get("type") != src.get("type"):
            raise ServiceError("bad_param", T("s_dashboards_007", dash_param=dash_param, step_param=step_param))
        params[step_param] = dict(src)
    for name, new in (override or {}).items():
        if name in params:
            params[name] = dict(new)
    return params


def _used_params(root: Path, adoc: dict[str, Any], step: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(an.PARAM_RE.findall(an.sql_of(root, adoc["id"], step))))


def _fp_param(p: Any) -> Any:
    """Подпись быстрого периода («этот месяц») на число не влияет: в отпечаток идут только даты."""
    return {k: v for k, v in p.items() if k != "preset"} if isinstance(p, dict) and "preset" in p else p


def chain_steps(root: Path, adoc: dict[str, Any], step: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    g = an.graph(root, adoc)
    by_id = {s["id"]: s for s in adoc["steps"]}
    return [by_id[i] for i in an.chain_order(g, step["id"]) if i in by_id], g


def chain_used(root: Path, adoc: dict[str, Any], chain: list[dict[str, Any]]) -> list[str]:
    """Параметры всей цепочки: у плитки они действуют на каждый шаг, который их называет."""
    out: dict[str, None] = {}
    for st in chain:
        if st.get("kind") == "sql":
            out.update(dict.fromkeys(_used_params(root, adoc, st)))
    return list(out)


def default_binding(dash: dict[str, Any], used: list[str]) -> dict[str, str]:
    return {n: n for n in used if n in dash["params"]}


@functools.lru_cache(maxsize=2048)
def _rewrite_cached(sql: str, dialect: str, conds: tuple[dfilter.Cond, ...], steps: frozenset[str]) -> dfilter.Rewritten:
    return dfilter.rewrite(sql, dialect, list(conds), set(steps))


@dataclass
class Plan:
    """Как фильтры и отборы ложатся на цепочку плитки: переписанный запрос каждого шага, где условие действует, и итог по каждому фильтру."""

    steps: dict[str, dfilter.Rewritten] = field(default_factory=dict)
    filters: list[dict[str, Any]] = field(default_factory=list)


def plan_for(root: Path, dash: dict[str, Any], adoc: dict[str, Any], chain: list[dict[str, Any]], variant: Any = None) -> Plan:
    conds = dfilter.conds_of(dash, variant.conds if variant else None)
    if not conds:
        return Plan()
    hidden = dfilter.hidden_columns(root)
    problems: dict[str, str] = {}
    usable: list[dfilter.Cond] = []
    for c in conds:
        if (c.source, c.table, c.column) in hidden:
            problems.setdefault(c.fid, "s_flt_why_hidden")
        else:
            usable.append(c)
    names = frozenset(s["name"].lower() for s in adoc["steps"])

    def run(excluded: set[str]) -> dict[str, dfilter.Rewritten]:
        per: dict[str, dfilter.Rewritten] = {}
        for st in chain:
            sql = step_sql(root, adoc, st, variant)
            if not sql.strip():
                continue
            src = str(st.get("source") or "").lower()
            mine = tuple(c for c in usable if c.source == src and c.fid not in excluded)
            if mine:
                per[st["id"]] = _rewrite_cached(sql, an.step_dialect(st), mine, names)
        return per

    per = run(set(problems))
    g = an.graph(root, adoc)
    by_id = {s["id"]: s for s in chain}
    for sid, r in per.items():  # граница шага: результат шага без группировки читается выше на «пустой» стороне внешнего соединения — отказ
        if not r.hits or dfilter.top_groups(step_sql(root, adoc, by_id[sid], variant), an.step_dialect(by_id[sid])):
            continue
        todo, seen = [sid], {sid}
        while todo:
            cur = by_id[todo.pop()]
            for d in chain:
                if cur["id"] in g.get(d["id"], ()) and d["id"] not in seen:
                    seen.add(d["id"])
                    dsql = step_sql(root, adoc, d, variant)
                    if dfilter.table_use_risky(dsql, an.step_dialect(d), cur["name"].lower()):
                        for fid in r.hits:
                            problems.setdefault(fid, "s_flt_why_unsure")
                    elif not dfilter.top_groups(dsql, an.step_dialect(d)):
                        todo.append(d["id"])
    for sid, r in per.items():  # строки без пары: следующий шаг может считать именно их, условие их уже убрало бы
        for fid, opt0 in r.optional.items():
            todo2, seen2 = [(sid, opt0)], {sid}
            while todo2 and fid not in problems:
                cid, opt = todo2.pop()
                if opt.names is not None and not opt.names:
                    continue
                for d in chain:
                    if cid in g.get(d["id"], ()) and d["id"] not in seen2:
                        seen2.add(d["id"])
                        bad, nxt = dfilter.step_seeks_missing(step_sql(root, adoc, d, variant), an.step_dialect(d), by_id[cid]["name"].lower(), opt)
                        if bad:
                            problems.setdefault(fid, "s_flt_why_unsure")
                            break
                        todo2.append((d["id"], nxt))
    if any(f not in problems for r in per.values() for f in r.hits) is False or any(f in problems for r in per.values() for f in r.hits):
        per = run(set(problems))
    found = {fid: why for r in per.values() for fid, why in r.problems.items()}
    if found:
        problems.update({k: v for k, v in found.items() if k not in problems})
        per = run(set(problems))  # фильтр с проблемой не действует ни на одном шаге цепочки: смесь с условием и без него дала бы неверное число
    hits: dict[str, int] = {}
    for r in per.values():
        for fid, n in r.hits.items():
            hits[fid] = hits.get(fid, 0) + n
    out = Plan({sid: r for sid, r in per.items() if r.hits})
    for fid in dict.fromkeys(c.fid for c in conds):
        if fid in problems:
            out.filters.append({"id": fid, "applied": False, "reason": T(problems[fid])})
        elif hits.get(fid):
            out.filters.append({"id": fid, "applied": True})
        else:
            out.filters.append({"id": fid, "applied": False, "reason": T("s_flt_why_no_table")})
    return out


def step_sql(root: Path, adoc: dict[str, Any], st: dict[str, Any], variant: Any = None) -> str:
    """Текст запроса шага: при провале в запросе плитки другой шаг даты."""
    if st.get("kind") != "sql":
        return ""
    return (variant.sqls.get(st["id"]) if variant else None) or an.sql_of(root, adoc["id"], st)


def _cond_sig(rw: dfilter.Rewritten | None) -> list[Any]:
    if rw is None:
        return []
    seen = {(c.fid, c.table, c.column, json.dumps(list(c.values), sort_keys=True, default=str)) for cs in rw.conds.values() for c in cs}
    return sorted(seen)


def chain_fps(root: Path, dash: dict[str, Any], tile: dict[str, Any], adoc: dict[str, Any], chain: list[dict[str, Any]],
              g: dict[str, list[str]], with_knowledge: bool = True, kv: int = an.KV, plan: Plan | None = None, variant: Any = None) -> dict[str, str]:
    """Отпечаток каждого шага цепочки: тексты, источники, параметры дашборда, действующие фильтры и отпечатки зависимостей."""
    params = effective_params(dash, tile, adoc, variant.override if variant else None)
    tz = pj.load_doc(root).get("timezone", "UTC")
    plan = plan if plan is not None else plan_for(root, dash, adoc, chain, variant)
    fps: dict[str, str] = {}
    for st in chain:
        used = {n: _fp_param(params.get(n)) for n in _used_params(root, adoc, st)}
        flt = _cond_sig(plan.steps.get(st["id"]))
        blob = json.dumps({"sql": an.sql_of(root, adoc["id"], st), "source": st.get("source"), "params": used, "tz": tz,
                           "deps": [fps[d] for d in g.get(st["id"], ()) if d in fps], **({"flt": flt} if flt else {}),
                           **({"drill": variant.drill["grain"]} if variant and variant.drill and st["id"] in variant.sqls else {}),
                           **({"k": ks.tables_fp(root, an.sql_of(root, adoc["id"], st), an.step_dialect(st)) if kv == an.KV else ks.knowledge_fp(root)} if with_knowledge else {})}, sort_keys=True, ensure_ascii=False, default=str)
        fps[st["id"]] = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]
    return fps


def _marked(root: Path, did: str, tid: str) -> dict[str, Any]:
    mk = _marker(root, did, tid)
    try:
        return dict(json.loads(mk.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def adopt_legacy_tiles(root: Path) -> None:
    """Плитки прежних версий, которые сейчас не устарели: рядом с прежним отпечатком записывается отпечаток по таблицам запроса (`an.adopt_legacy_runs`)."""
    for did in ids(root):
        try:
            dash = load(root, did)
        except ServiceError:
            continue
        for tile in dash["tiles"]:
            data = _marked(root, did, tile["id"])
            if not data.get("fp") or data.get("fp2"):
                continue
            try:
                adoc, step = _step_of(root, tile)
                chain, g = chain_steps(root, adoc, step)
                if data["fp"] == chain_fps(root, dash, tile, adoc, chain, g, kv=1)[step["id"]]:
                    write_json_atomic(_marker(root, did, tile["id"]), {**data, "fp2": chain_fps(root, dash, tile, adoc, chain, g)[step["id"]]})
            except ServiceError:
                continue


def chain_key(fp: str) -> tuple[str, str]:
    return "_dash", f"c_{fp}"


def step_keys(root: Path, dash: dict[str, Any], tile: dict[str, Any], adoc: dict[str, Any], chain: list[dict[str, Any]], g: dict[str, list[str]],
              variant: Any = None, persist: bool = False) -> tuple[Plan, dict[str, str], dict[str, tuple[str, str]]]:
    """План условий, отпечатки шагов цепочки и где лежит результат каждого. Шаг, который временный вид не меняет, берёт сохранённый результат дашборда."""
    plan = plan_for(root, dash, adoc, chain, variant)
    fps = chain_fps(root, dash, tile, adoc, chain, g, plan=plan, variant=variant)
    if variant is None or persist:  # persist: результат хранится как сохранённый (число сравнения)
        return plan, fps, {sid: chain_key(fp) for sid, fp in fps.items()}
    base = chain_fps(root, dash, tile, adoc, chain, g)
    return plan, fps, {sid: (chain_key(fp) if fp == base[sid] else ("_live", f"c_{fp}")) for sid, fp in fps.items()}


def status(root: Path, dash: dict[str, Any], tile: dict[str, Any], live: Any = None) -> dict[str, Any]:
    """Плитка: показываемый результат (текущий или прежний с пометкой stale) и состояние по цепочке (`an.number_state`).
    `live` — временный вид: у плитки с условием щелчка или провалом свой результат; ещё не посчитанный показывает сохранённый как устаревший."""
    adoc, step = _step_of(root, tile)
    chain, g = chain_steps(root, adoc, step)
    variant = live.of(tile["id"]) if live is not None else None
    plan, fps, keys = step_keys(root, dash, tile, adoc, chain, g, variant)
    key = keys[step["id"]]
    if variant is not None and key[0] == "_dash":  # временный вид эту плитку не меняет
        return {**status(root, dash, tile), "plan": plan}
    own = an.read_run(root, *key)
    if variant is not None:
        if own is None:  # временный вид ещё не посчитан: сохранённое число, помеченное устаревшим
            saved = status(root, dash, tile)
            return {**saved, "stale": True, "staleReason": "changed", "plan": plan}
        ns = an.number_state(root, key[0], key[1], own)
        return {"adoc": adoc, "step": step, "run": own, "stale": False, "staleReason": None, "ns": ns, "key": key, "plan": plan, "fp": fps[step["id"]]}
    stale = False
    reason = None
    if own is None:
        data = _marked(root, dash["id"], tile["id"])
        old, old0 = data.get("fp"), data.get("fp0")
        shown = an.read_run(root, *chain_key(old)) if old else None
        if shown is not None:
            own, key = shown, chain_key(old)
            # посчитано прежней версией при тех же знаниях: не устарело, отпечаток просто считался иначе
            same = data.get("fp2") == fps[step["id"]] or (not data.get("fp2") and old == chain_fps(root, dash, tile, adoc, chain, g, kv=1, plan=plan)[step["id"]])
            if not same:
                stale = True
                fps0 = chain_fps(root, dash, tile, adoc, chain, g, False, plan=plan)
                reason = "knowledge" if old0 and old0 == fps0[step["id"]] else "changed"
    if own is not None:
        ns = an.number_state(root, key[0], key[1], own)
    else:  # результата плитки нет: состояние даёт цепочка (например, шаг-источник под запретом)
        run_of = lambda st: an.read_run(root, *keys[st["id"]])  # noqa: E731
        info = an.worst_in_chain(root, adoc["id"], chain, run_of)
        state, reason = an.describe(info, step["id"])
        ns = {"state": state, "reason": reason, "info": info}
    return {"adoc": adoc, "step": step, "run": own, "stale": stale, "staleReason": reason, "ns": ns, "key": key, "plan": plan, "fp": fps[step["id"]]}


def text_tile_view(tile: dict[str, Any]) -> dict[str, Any]:
    """Заголовок и текст человека: шага, расчёта и состояния у них нет, обновление и копии их не трогают."""
    return {"id": tile["id"], "kind": kind_of(tile), "text": tile.get("text") or "", "stepId": "", "analysisId": "", "title": tile.get("title") or tile["id"],
            "at": tile.get("at") or {"x": 0, "y": 0, "w": 6, "h": 1}, "params": {}, "ignores": [], "chart": {"type": "table", "y": []},
            "result": None, "state": "clean", "stale": False, "preview": []}


def tile_view(root: Path, dash: dict[str, Any], tile: dict[str, Any], live: Any = None) -> dict[str, Any]:
    from analyst.service import look
    from analyst.service import results as rs

    extra: dict[str, Any] = {}
    page = page_of(tile, pages_of(dash))
    if page:
        extra["page"] = page
    if tile.get("main"):
        extra["main"] = True
    if not is_step(tile):
        return {**text_tile_view(tile), **extra}
    base: dict[str, Any] = {**extra,
        "id": tile["id"], "stepId": tile["step"], "analysisId": tile["analysis"], "title": tile.get("title") or tile["id"],
        "at": tile.get("at") or {"x": 0, "y": 0, "w": 6, "h": 4}, "params": dict(tile.get("params") or {}),
        "ignores": [], "chart": {"type": "table", "y": []}, "result": None, "state": "not_checked", "stale": False, "preview": [],
    }
    try:
        st = status(root, dash, tile, live) if live is not None else status(root, dash, tile)
    except ServiceError as err:
        base.update(state="blocked", error=err.to_rpc())
        return base
    from analyst.service import tile_svc

    pick = tile_svc.pick_of(root, tile["analysis"], st["step"])
    if pick is not None:
        base["pick"], base["kinds"] = tile_svc.pick_view(pick), tile_svc.kinds(pick)
    if tile_svc.editable(root, dash, tile):
        base["ownSql"] = True
    mapped = set((tile.get("params") or {}).values())
    base["ignores"] = [n for n in dash["params"] if n not in mapped]
    run = st["run"]
    if st.get("plan") is not None and st["plan"].filters:
        base["filters"] = st["plan"].filters
    cols = [c for c in run["columns"]] if run and not run.get("error") else None
    if st["step"].get("chart"):
        base["chart"] = look.settle(st["step"]["chart"], cols)
    if tile.get("view"):  # свой вид плитки: chart в ответе уже итоговый
        base["view"] = look.read_chart(tile["view"])
        base["chart"] = look.settle(tile["view"], cols)
    base["state"], base["stale"] = st["ns"]["state"], st["stale"]
    if st["stale"]:
        base["staleReason"] = st["staleReason"] or "changed"
    if tile.get("compare"):
        from analyst.service import compare as cmp

        base["compare"] = dict(tile["compare"])
        base["comparison"] = cmp.view(root, dash, tile, st, base["chart"])
    origin = (st["ns"]["info"] or {}).get("run")
    if origin is not None:  # вопрос берётся у самой строгой непринятой находки
        accepted = {a["check"] for a in (st["ns"]["info"] or {}).get("accepted", [])}
        order = {"blocked": 3, "warning": 2, "not_checked": 1}
        cand = [f for f in origin.get("findings", []) if f["result"] in order and not (f["result"] == "warning" and f["id"] in accepted)]
        strict = sorted(cand, key=lambda f: -order[f["result"]])[:1]  # вопрос только у самой строгой находки
        q = an.finding_question(strict[0], root) if strict else None
        if q:
            base["question"] = q
    if origin is not None and origin.get("error"):
        base["error"] = render_error(origin["error"])
    if run is None or run.get("error"):
        return base
    base["result"] = an.result_info(run)
    table = rs._table(rs.parquet_path(root, run))  # noqa: SLF001
    part = table.slice(0, PREVIEW_ROWS)
    from analyst.service import columns as colsvc

    cols = colsvc.read(part, part.column_names, colsvc.run_tz(root, run), "window", colsvc.run_kinds(run))
    base["preview"] = [[cell(c[i]) for c in cols] for i in range(part.num_rows)]
    return base


def view(root: Path, dash: dict[str, Any], live: Any = None) -> dict[str, Any]:
    tiles = [tile_view(root, dash, t, live) for t in dash["tiles"]]
    states = [t["state"] for t in tiles if t.get("kind", "step") == "step"]  # текст человека состояние дашборда не меняет
    # «обновлено» — время самого старого числа: посчитанная отдельно новая плитка не делает остальные свежими. Плитка с ошибкой говорит о себе сама
    stamps = [t["result"]["executedAt"] for t in tiles if t["result"] and not t.get("error")] or [t["result"]["executedAt"] for t in tiles if t["result"]]
    return {
        "id": dash["id"], "title": dash["title"], "params": _params_view(dash), "filters": filters_view(dash), "tiles": tiles,
        "pages": pages_of(dash), "layout": 2 if dash.get("layout") == 2 else 1,
        "state": an._worst(states) if states else "clean",  # noqa: SLF001
        "dataUntil": ks.data_until(root), "refreshedAt": min(stamps) if stamps else None,
    }


def filters_view(dash: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"id": f["id"], "label": f.get("label") or f["id"], "targets": [dict(t) for t in f.get("targets") or []], "values": list(f.get("values") or [])}
            for f in dash.get("filters") or [] if isinstance(f, dict) and f.get("id")]


def _params_view(dash: dict[str, Any]) -> list[dict[str, Any]]:
    return an.params_view({"params": dash["params"]})


def cards(root: Path) -> list[dict[str, Any]]:
    out = []
    for did in ids(root):
        try:
            v = view(root, load(root, did))
        except ServiceError:
            continue
        from analyst.service import headline

        dash = load(root, did)
        out.append({"id": did, "title": v["title"], "state": v["state"], "stale": any(t["stale"] for t in v["tiles"]), "refreshedAt": v["refreshedAt"],
                    "headline": headline.of_dashboard(root, dash, v["tiles"])})
    return out


def used_by(root: Path) -> dict[str, list[str]]:
    """Анализ → названия дашбордов, чьи плитки на него ссылаются: об этом говорится до удаления."""
    out: dict[str, list[str]] = {}
    for did in ids(root):
        try:
            d = load(root, did)
        except ServiceError:
            continue
        for aid in dict.fromkeys(str(t.get("analysis")) for t in d["tiles"] if is_step(t) and t.get("analysis")):
            out.setdefault(aid, []).append(d["title"])
    return out


def copy(ctx: Context, root: Path, did: str, title: str | None = None) -> dict[str, Any]:
    """Копия дашборда: те же плитки, места и параметры, шаги общие с оригиналом. Посчитанное лежит по отпечатку, поэтому копия сразу с числами."""
    doc = load(root, did)
    taken = {load(root, x)["title"] for x in ids(root)}
    title = (title or "").strip() or an.copy_title(doc["title"], taken)
    new = {**{k: v for k, v in doc.items() if k != "own"}, "id": new_id(root, title), "title": title}  # служебный анализ остаётся у оригинала: правка копии заведёт свой
    save(ctx, root, new, T("s_copy_label", title=title))
    for tile in new["tiles"]:
        data = _marked(root, did, tile["id"])
        if data:
            write_json_atomic(_marker(root, new["id"], tile["id"]), data)
    return new


def new_id(root: Path, title: str) -> str:
    turns = root / ".local" / "turns"  # разговор удалённого дашборда не должен достаться новому с тем же названием
    old = {d.name.removeprefix("_dash_") for d in turns.glob("_dash_*")} if turns.is_dir() else set()
    return unique(slug(title) or "dashboard", set(ids(root)) | old)


_URL = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.\-]*://|!\[|<\s*(?:img|script|iframe|a|link|object|embed|svg)\b|\bdata:|\bjavascript:|\]\(\s*(?:www\.|//))")


def _text_tile(t: dict[str, Any], kind: str, at: dict[str, Any]) -> dict[str, Any]:
    """Заголовок или текст: без шага и расчёта, без картинок и внешних ссылок."""
    text = t.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise ServiceError("bad_request", T("s_tile_text_bad", id=t["id"], n=MAX_TEXT))
    if _URL.search(text):
        raise ServiceError("bad_request", T("s_tile_text_links", id=t["id"]), T("s_tile_text_links_fix"))
    if t.get("stepId") or t.get("analysisId") or t.get("params") or t.get("compare") or t.get("view"):
        raise ServiceError("bad_request", T("s_tile_text_no_step", id=t["id"]))
    return {"id": t["id"], "kind": kind, "title": (t.get("title") or "").strip() or t["id"], "text": text, "at": {k: at[k] for k in ("x", "y", "w", "h")}}


def _same_view(old: Any, new: Any) -> bool:
    """Вид плитки не меняли: окно присылает его таким, каким получило (`look.read_chart`)."""
    from analyst.service import look

    if old is None or new is None:
        return old is None and new is None
    return bool(new == old or new == look.read_chart(old))


def _keep_unseen(dash: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    """Окно сохраняет дашборд целиком. Плитка, которая появилась, пока человек правил (её добавил разговор), окну ещё не известна:
    она, её страница и её период остаются, а не стираются прежним видом."""
    if "tiles" not in p or "known" not in p:
        return p
    sent = {t["id"] for t in p["tiles"]}
    fresh = [t for t in dash["tiles"] if t["id"] not in sent and t["id"] not in set(p["known"])]
    if not fresh:
        return p
    view = lambda t: {"id": t["id"], "title": t.get("title") or t["id"], "at": t["at"], **({"page": t["page"]} if t.get("page") else {}),  # noqa: E731
                      **({"main": True} if t.get("main") else {}),
                      **({"analysisId": t["analysis"], "stepId": t["step"], "params": dict(t.get("params") or {}), "ignores": [], "view": t.get("view"), "compare": t.get("compare")}
                         if is_step(t) else {"kind": kind_of(t), "text": t.get("text") or "", "stepId": "", "analysisId": "", "params": {}, "ignores": []})}
    out = {**p, "tiles": [*p["tiles"], *(view(t) for t in fresh)]}
    if "params" in p:
        names = {v for t in fresh for v in (t.get("params") or {}).values()} - {x["name"] for x in p["params"]}
        out["params"] = [*p["params"], *({k: v for k, v in x.items() if k in ("name", "label", "type", "value")} for x in _params_view(dash) if x["name"] in names)]
    if "pages" in p:
        have = {x["id"] for x in p["pages"]}
        out["pages"] = [*p["pages"], *(x for x in pages_of(dash) if x["id"] not in have and any(t.get("page") == x["id"] for t in fresh))]
    return out


def apply_save(root: Path, dash: dict[str, Any], p: dict[str, Any]) -> None:
    p = _keep_unseen(dash, p)
    if "title" in p:
        if not p["title"].strip():
            raise ServiceError("bad_request", T("s_dashboards_008"))
        dash["title"] = p["title"].strip()
    if "params" in p:
        before = dash.get("params") or {}
        dash["params"] = an.params_store(p["params"], presets=True)
        from analyst.service import presets as pr

        today = pr.today_of(root)
        for name, prm in dash["params"].items():
            if prm.get("preset"):  # подпись быстрого периода не должна врать: даты те же, что считает служба
                lo, hi = pr.period_of(prm["preset"], today)
                old = before.get(name) or {}
                same = all(old.get(k) == prm[k] for k in ("preset", "start", "end"))  # назавтра в файле ещё вчерашние даты: правка плитки их не трогает, пересчитает «Обновить»
                if not same and (prm["start"], prm["end"]) != (lo.isoformat(), hi.isoformat()):
                    raise ServiceError("bad_param", T("s_preset_dates", name=name, start=lo.isoformat(), end=hi.isoformat()))
    if "pages" in p:
        if len(p["pages"]) > MAX_PAGES:
            raise ServiceError("bad_request", T("s_page_many", n=MAX_PAGES))
        clean = [{"id": x["id"], "title": x["title"].strip()[:80]} for x in p["pages"]]
        if any(not x["id"] or not x["title"] for x in clean) or len({x["id"] for x in clean}) != len(clean):
            raise ServiceError("bad_request", T("s_page_bad"))
        dash["pages"] = clean
    if p.get("layout") == 2:
        dash["layout"] = 2
    pages = pages_of(dash)
    if "tiles" in p:
        seen: set[str] = set()
        tiles = []
        stored = {x["id"]: x for x in dash["tiles"]}
        for t in p["tiles"]:
            if t["id"] in seen:
                raise ServiceError("bad_request", T("s_dashboards_009", id=t['id']))
            seen.add(t["id"])
            at = t["at"]
            if any(not isinstance(at.get(k), int) or at[k] < 0 for k in ("x", "y", "w", "h")) or at["w"] < 1 or at["h"] < 1:
                raise ServiceError("bad_request", T("s_dashboards_010", id=t['id']))
            kind = t.get("kind") or "step"
            place: dict[str, Any] = {}
            if pages:  # страница не названа — остаётся прежняя
                place["page"] = page_of({"page": t.get("page") or (stored.get(t["id"]) or {}).get("page")}, pages)
            if t.get("main") if "main" in t else (stored.get(t["id"]) or {}).get("main"):
                place["main"] = True
            if kind in ("title", "text"):
                tiles.append({**_text_tile(t, kind, at), **place})
                continue
            tile = {"id": t["id"], "analysis": t["analysisId"], "step": t["stepId"], "title": t["title"], "at": {k: at[k] for k in ("x", "y", "w", "h")},
                    "params": dict(t.get("params") or {}), "ignores": [], **place}
            old = stored.get(t["id"])
            old = old if old and is_step(old) and (old.get("analysis"), old.get("step")) == (tile["analysis"], tile["step"]) else None
            try:
                adoc, step = _step_of(root, tile)
            except ServiceError:
                if old is None:
                    raise
                # шага больше нет, плитка об этом говорит сама: перенести соседнюю или убрать эту всё равно можно
                tiles.append({**{k: v for k, v in old.items() if k not in ("page", "main")}, "title": tile["title"], "at": tile["at"], **place})
                continue
            if not tile["params"]:
                chain, _ = chain_steps(root, adoc, step)
                tile["params"] = default_binding(dash, chain_used(root, adoc, chain))
            for dash_param in tile["params"].values():
                if dash_param not in dash["params"]:
                    raise ServiceError("bad_param", T("s_dashboards_011", dash_param=dash_param))
            tile["ignores"] = [n for n in dash["params"] if n not in set(tile["params"].values())]
            # строго проверяется только то, что меняют сейчас: прежняя настройка могла устареть сама (удалён план, стала известна единица)
            same_view = old is not None and _same_view(old.get("view"), t.get("view"))
            same_cmp = old is not None and (old.get("compare") or None) == (t.get("compare") or None)
            if same_view and old and old.get("view") is not None:
                tile["view"] = old["view"]
            elif t.get("view") is not None:
                from analyst.service import look

                chain, _ = chain_steps(root, adoc, step)
                run0 = an.read_run(root, adoc["id"], step["id"])
                tile["view"] = look.check_chart(t["view"], (run0 or {}).get("columns"))
            if same_cmp and same_view and old and old.get("compare"):
                tile["compare"] = old["compare"]
            elif t.get("compare") is not None:
                from analyst.service import compare as cmp
                from analyst.service import look as lk

                tile["compare"] = old["compare"] if same_cmp and old else cmp.check_compare(root, t["compare"])
                shown = tile.get("view") or step.get("chart") or {}
                if lk.read_chart(shown).get("type") not in ("number", "line"):
                    raise ServiceError("bad_request", T("s_cmp_kind", id=t["id"]))
            tiles.append(tile)
        dash["tiles"] = tiles
    if "filters" in p:
        from analyst.service import dfilter

        dash["filters"] = dfilter.check_filters(root, p["filters"])
    if "tiles" not in p:
        for t in dash["tiles"]:  # смена параметров: у плиток пересчитывается список «не действует»
            if is_step(t):
                t["ignores"] = [n for n in dash["params"] if n not in set((t.get("params") or {}).values())]
                t["params"] = {k: v for k, v in (t.get("params") or {}).items() if v in dash["params"]}


async def _rewrite_for(ctx: Context, root: Path, pdoc: dict[str, Any], adoc: dict[str, Any], st: dict[str, Any], plan: Plan,
                       variant: Any = None) -> tuple[str, dict[str, Any], list[Any], str] | None:
    """Запрос шага с условиями фильтров: колонки таблиц и их типы берутся из каталога источника, значения идут параметрами нужного типа."""
    rw0 = plan.steps.get(st["id"])
    sql0 = step_sql(root, adoc, st, variant)
    if rw0 is None or not rw0.hits:
        return (sql0, {}, [], sql0) if variant is not None and st["id"] in variant.sqls else None
    conds = list(dict.fromkeys(c for cs in rw0.conds.values() for c in cs))
    cat = await learn_svc.catalog(ctx, root, pdoc, st["source"], whole=True)
    low = {k.lower(): t for k, t in cat.items()}
    local = st.get("source") == "local"

    def table_of(key: str) -> Any:
        return low.get(f"main.{key}" if local else key)

    def cols_of(key: str) -> list[str] | None:
        t = table_of(key)
        return [c.name for c in t.columns if c.readable] if t is not None else None

    fixed: list[dfilter.Cond] = []
    fams: dict[tuple[str, str], str] = {}
    for c in conds:  # настоящее написание колонки (в кавычках важен регистр) и её тип
        t = table_of(c.table)
        col = next((x for x in (t.columns if t is not None else ()) if x.name.lower() == c.column), None)
        if col is None:
            raise ServiceError("not_found", T("s_flt_no_column", column=c.column, table=c.table))
        fams[(c.table, c.column)] = col.family
        fixed.append(dataclasses.replace(c, column=col.name))
    rw = dfilter.rewrite(sql0, an.step_dialect(st), fixed, {s["name"].lower() for s in adoc["steps"]}, cols_of)
    params: dict[str, Any] = {}
    for name, value in rw.params.items():
        c = rw.owners[name]
        params[name] = {"type": "value", "value": dfilter.typed(value, fams[(c.table, c.column.lower())])}
    info = [{"id": c.fid, "label": c.label, "table": c.table, "column": c.column, "values": list(c.values)} for c in conds]
    return rw.sql, params, info, sql0


async def compute_chain(ctx: Context, root: Path, pdoc: dict[str, Any], dash: dict[str, Any], tile: dict[str, Any], adoc: dict[str, Any], step: dict[str, Any],
                        chain: list[dict[str, Any]], g: dict[str, list[str]], variant: Any, live_only: bool, persist: bool,
                        computed: set[str]) -> tuple[Plan, dict[str, str], dict[str, tuple[str, str]]]:
    """Считает шаги цепочки, у которых ещё нет результата по отпечатку. `live_only` — временный вид: сохранённое не пересчитывается."""
    for st in chain:  # таблицы плитки изучаются до расчёта: по знаниям о них считается место, где хранится результат
        if st.get("kind") == "sql" and st.get("source"):
            await learn_svc.for_sql(ctx, root, st["source"], step_sql(root, adoc, st, variant))
    plan, fps, keys = step_keys(root, dash, tile, adoc, chain, g, variant, persist)
    params = effective_params(dash, tile, adoc, variant.override if variant else None)
    for st in chain:
        fp, key = fps[st["id"]], keys[st["id"]]
        if fp in computed:
            continue
        if st.get("kind") == "text":
            continue
        if live_only and (key[0] != "_live" or an.read_run(root, *key) is not None):
            computed.add(fp)  # временный вид: сохранённое не пересчитывается, посчитанное временное уже есть
            continue
        try:
            rewrite = await _rewrite_for(ctx, root, pdoc, adoc, st, plan, variant)
        except ServiceError as err:  # условие не подошло к колонке: плитка показывает причину, а не молча прежние числа
            an.save_run(root, *key, {"fingerprint": fp, "fp0": fp, "kv": an.KV, "sql": an.sql_of(root, adoc["id"], st), "source": st.get("source"),
                                     "executedAt": now(), "tz": pdoc.get("timezone") or "UTC", "error": err.to_stored()})
            computed.add(fp)
            break
        run = await an.execute_step(ctx, root, pdoc, adoc, st, g, None, params_doc=params, store=key,
                                    dep_key=lambda d, keys=keys: keys[d], rewrite=rewrite)
        computed.add(fp)
        if run.get("error"):
            break  # зависимые шаги без результата источника не считаются: причина видна на плитке
    return plan, fps, keys


def mark_chain(root: Path, adoc: dict[str, Any], step: dict[str, Any], chain: list[dict[str, Any]], keys: dict[str, tuple[str, str]]) -> None:
    """Состав цепочки записывается с результатом плитки: по нему паспорт и выгрузка считают то же состояние, что плитка."""
    own_key = keys[step["id"]]
    own = an.read_run(root, *own_key, raw=True)
    if own is not None and "chain" not in own:
        own["chain"] = {"analysis": adoc["id"], "step": step["id"],
                        "members": [{"id": c["id"], "key": keys[c["id"]][1], **({"aid": keys[c["id"]][0]} if keys[c["id"]][0] != "_dash" else {})} for c in chain]}
        write_json_atomic(an.runs_path(root, *own_key), own)
        an.store_calc(root, *own_key)


async def refresh(ctx: Context, root: Path, did: str, progress: Any, live_req: dict[str, Any] | None = None, only: list[str] | None = None) -> None:
    """Считает цепочку каждой плитки с параметрами дашборда; одинаковые шаги с одинаковыми параметрами — один раз.
    Ошибка одной плитки не прячет остальные. После каждой плитки — dashboard.changed.
    С `live_req` считается только недостающее для временного вида: у плиток, которых он меняет; сохранённые результаты не трогаются.
    С `only` считаются только названные плитки (новая плитка сразу с числом); даты быстрых периодов при этом не меняются."""
    from analyst.service import live as live_mod

    pdoc = pj.load_doc(root)
    dash = load(root, did)
    if live_req is None and only is None:
        from analyst.service import presets

        dash = presets.recount(ctx, root, dash)  # быстрые периоды пересчитываются только кнопкой «Обновить»
        live_mod.cleanup(root)  # временные числа посчитаны по прежним данным: после «Обновить» щелчок и провал считаются заново
    tiles = [t for t in dash["tiles"] if only is None or t["id"] in only]
    lv = live_mod.build(root, dash, live_req) if live_req else None
    computed: set[str] = set()
    for i, tile in enumerate(tiles):
        if not is_step(tile):
            continue  # заголовки и текст человека не считаются
        variant = lv.of(tile["id"]) if lv is not None else None
        if lv is not None and variant is None:
            continue
        progress(i, len(tiles), T("s_dashboards_012", p1=tile.get('title') or tile['id']))
        try:
            adoc, step = _step_of(root, tile)
            chain, g = chain_steps(root, adoc, step)
            plan, fps, keys = await compute_chain(ctx, root, pdoc, dash, tile, adoc, step, chain, g, variant, lv is not None, False, computed)
            mark_chain(root, adoc, step, chain, keys)
            if tile.get("compare"):  # число сравнения считается вместе с числом плитки и хранится с отпечатком
                from analyst.service import compare as cmp

                await cmp.refresh_tile(ctx, root, pdoc, dash, tile, adoc, step, chain, g, variant, fps, computed)
            if lv is None:
                write_json_atomic(_marker(root, did, tile["id"]), {"fp": fps[step["id"]], "fp0": chain_fps(root, dash, tile, adoc, chain, g, False, plan=plan)[step["id"]], "at": now()})
        except ServiceError as err:
            write_json_atomic(_marker(root, did, tile["id"]).with_suffix(".err.json"), {"error": err.to_rpc(), "at": now()})
        ctx.emit({"type": "dashboard.changed", "project": str(root), "dashboard": did})
    if lv is not None:
        live_mod.trim(root, keep=max(live_mod.KEEP, len(computed) * 2), fresh={live_mod.live_key(fp)[1] for fp in computed})
    elif only is None:
        live_mod.cleanup(root)  # пока шло обновление, временный вид мог посчитаться по ещё не обновлённым шагам
    progress(len(tiles), len(tiles), T("s_dashboards_013"))
    ctx.emit({"type": "dashboard.changed", "project": str(root), "dashboard": did})
