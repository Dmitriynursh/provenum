"""Команды анализов: analysis.*, step.*, query.check, check.accept, result.*."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from analyst.contracts import Author, Query
from analyst.service import analyses as an
from analyst.service import learn_svc
from analyst.service import projects as pj
from analyst.service import results as rs
from analyst.service import sources as sv
from analyst.service import views
from analyst.service.errors import ServiceError
from analyst.service.rpc import MAX_PAGE, Context, rpc
from analyst.service.schema import any_, enum, list_of, map_of, obj, opt
from analyst.service.util import ident, now, slug, unique
from analyst.service.i18n import T

CHART = any_  # поля и значения проверяет look.check_chart: тот же разбор, что у плитки и модели
PARAM = obj({"name": str, "type": enum(*an.PARAM_TYPES), "value": any_}, {"label": str, "options": list_of(str)})
DRAFT = obj({"kind": enum("text", "sql")}, {"id": str, "after": opt(str), "title": str, "text": str, "sql": str, "source": str, "chart": opt(CHART)})


def _root(p: dict[str, Any]) -> Path:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    return root


def _emit_steps(ctx: Context, root: Path, doc: dict[str, Any], ids: list[str] | None = None) -> None:
    pdoc = pj.load_doc(root)
    g = an.graph(root, doc)
    memo: dict[str, bool] = {}
    for s in doc["steps"]:
        if ids is None or s["id"] in ids:
            ctx.emit({"type": "step.changed", "project": str(root), "analysis": doc["id"], "step": an.step_view(ctx, root, pdoc, doc, s, g, memo)})


# --- анализы ---------------------------------------------------------------------------------------------------------


@rpc("analysis.create", obj({"project": str, "title": str}), op=True)
async def analysis_create(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    title = p["title"].strip()
    if not title or len(title) > 120:
        raise ServiceError("bad_request", T("s_m_analysis_001"))
    aid = unique(slug(title, "analysis"), set(an.list_ids(root)))
    doc = {"id": aid, "title": title, "params": {}, "steps": [], "seq": 0}
    an.save(ctx, root, doc, T("s_m_analysis_002", title=title))
    ctx.emit({"type": "project.changed", "project": str(root)})
    return an.analysis_view(ctx, root, doc)


@rpc("analysis.get", obj({"project": str, "analysis": str}))
async def analysis_get(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    return an.analysis_view(ctx, root, an.load(root, p["analysis"]))


@rpc("analysis.update", obj({"project": str, "analysis": str}, {"title": str, "params": list_of(PARAM)}), op=True)
async def analysis_update(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    doc = an.load(root, p["analysis"])
    if "title" in p:
        if not p["title"].strip() or len(p["title"]) > 120:
            raise ServiceError("bad_request", T("s_m_analysis_003"))
        doc["title"] = p["title"].strip()
    if "params" in p:
        doc["params"] = an.params_store(p["params"])
    an.save(ctx, root, doc, T("s_m_analysis_004", title=doc['title']))
    ctx.emit({"type": "project.changed", "project": str(root)})
    if "params" in p:
        _emit_steps(ctx, root, doc)
    return an.analysis_view(ctx, root, doc)


@rpc("analysis.copy", obj({"project": str, "analysis": str}, {"title": str}), op=True)
async def analysis_copy(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    doc = an.copy(ctx, root, p["analysis"], p.get("title"))
    ctx.emit({"type": "project.changed", "project": str(root)})
    return an.analysis_view(ctx, root, doc)


@rpc("analysis.delete", obj({"project": str, "analysis": str}), op=True)
async def analysis_delete(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    doc = an.load(root, p["analysis"])
    files = pj.files_of(root)
    changes: dict[str, str | None] = {f"{an.adir(doc['id'])}/{name}": None for name in files.listdir(an.adir(doc["id"]))}
    was = pj.trust_store(ctx).is_trusted(root)
    files.apply(changes, T("s_m_analysis_005", title=doc['title']), now())
    pj.trust_store(ctx).refresh_if(root, was)
    # посчитанное остаётся до следующего открытия проекта (`an.drop_orphan_runs`): «Отменить» возвращает анализ вместе с числами
    ctx.emit({"type": "project.changed", "project": str(root)})
    return views.project_view(ctx, root)


# --- шаги ----------------------------------------------------------------------------------------------------------------


@rpc("step.save", obj({"project": str, "analysis": str, "step": DRAFT}), op=True)
async def step_save(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    doc, _ = an.apply_draft(ctx, root, p["analysis"], p["step"], "user")
    view = an.analysis_view(ctx, root, doc)  # один расчёт образа и для событий, и для ответа
    for sv_ in view["steps"]:
        ctx.emit({"type": "step.changed", "project": str(root), "analysis": doc["id"], "step": sv_})
    ctx.emit({"type": "project.changed", "project": str(root)})
    return view


@rpc("step.move", obj({"project": str, "analysis": str, "step": str, "after": opt(str)}), op=True)
async def step_move(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    doc = an.load(root, p["analysis"])
    steps = doc["steps"]
    step = next((s for s in steps if s["id"] == p["step"]), None)
    if step is None:
        raise ServiceError("not_found", T("s_m_analysis_006"))
    steps.remove(step)
    if p.get("after") is None:
        steps.insert(0, step)
    else:
        idx = next((i for i, s in enumerate(steps) if s["id"] == p["after"]), None)
        if idx is None:
            raise ServiceError("not_found", T("s_m_analysis_007"))
        steps.insert(idx + 1, step)
    an.save(ctx, root, doc, T("s_m_analysis_008", title=step['title']))
    return an.analysis_view(ctx, root, doc)


@rpc("step.delete", obj({"project": str, "analysis": str, "step": str}), op=True)
async def step_delete(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    doc = an.load(root, p["analysis"])
    step = next((s for s in doc["steps"] if s["id"] == p["step"]), None)
    if step is None:
        raise ServiceError("not_found", T("s_m_analysis_009"))
    doc["steps"].remove(step)
    extra = {f"{an.adir(doc['id'])}/{step['file']}": None} if step.get("file") else {}
    an.save(ctx, root, doc, T("s_m_analysis_010", title=step['title']), extra)
    run = an.runs_path(root, doc["id"], step["id"])
    run.unlink(missing_ok=True)
    _emit_steps(ctx, root, doc)
    return an.analysis_view(ctx, root, doc)


@rpc("step.run", obj({"project": str, "analysis": str}, {"step": str, "selection": str}), op=True)
async def step_run(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    pj.require_trusted(ctx, root)
    doc0 = an.load(root, p["analysis"])
    if p.get("step") and not any(s["id"] == p["step"] for s in doc0["steps"]):
        raise ServiceError("not_found", T("s_m_analysis_011"))

    async def run(job: str, progress: Any) -> None:
        pdoc = pj.load_doc(root)
        doc = an.load(root, p["analysis"])
        g = an.graph(root, doc)
        an.check_cycles(g)
        by_id = {s["id"]: s for s in doc["steps"]}
        memo: dict[str, bool] = {}
        if p.get("step"):
            wanted = {p["step"]}
            stack = [p["step"]]
            while stack:  # устаревшие зависимости выполняются раньше самого шага
                for d in g.get(stack.pop(), ()):
                    if d not in wanted and an.is_stale(root, doc, by_id[d], g, memo):
                        wanted.add(d)
                        stack.append(d)
        else:
            wanted = {s["id"] for s in doc["steps"] if an.is_stale(root, doc, s, g, memo)}
        order = an.order_for(doc, g, wanted)
        for i, sid in enumerate(order):
            step = by_id[sid]
            progress(i, len(order), T("s_m_analysis_012", p1=step.get('title') or step['name']))
            override = p.get("selection") if (p.get("step") == sid and p.get("selection")) else None
            await an.execute_step(ctx, root, pdoc, doc, step, g, override)
            an.store_calc(root, doc["id"], sid)
            _emit_steps(ctx, root, an.load(root, p["analysis"]), [sid] + [x for x, ds in an.graph(root, doc).items() if sid in ds])
        progress(len(order), len(order), T("s_m_analysis_013"))

    return {"job": ctx.jobs.start(run)}


@rpc("query.check", obj({"project": str, "source": str, "sql": str, "params": list_of(PARAM)}))
async def query_check(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    store = an.params_store(p["params"])
    try:
        params = an.bound_params(store, p["sql"])
    except ServiceError as err:
        return {"findings": [], "error": err.to_rpc()}
    source = p["source"]
    if source != "local":
        sv.find(pj.load_doc(root), source)
    findings = [*await an.run_checker(root, Query(p["sql"], source, Author.USER, params), None, None), *learn_svc.pending(ctx, root, source, p["sql"])]
    return {"findings": [an.finding_view(f, root) for f in an.findings_json(findings)]}


@rpc("check.accept", obj({"project": str, "analysis": str, "step": str, "check": str, "reason": str}), op=True)
async def check_accept(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    doc = an.load(root, p["analysis"])
    step = next((s for s in doc["steps"] if s["id"] == p["step"]), None)
    if step is None or step["kind"] != "sql":
        raise ServiceError("not_found", T("s_m_analysis_014"))
    run = an.read_run(root, doc["id"], step["id"])
    found = next((f for f in (run or {}).get("findings", []) if f["id"] == p["check"]), None)
    if found is None:
        raise ServiceError("not_found", T("s_m_analysis_015"))
    if found["result"] != "warning":
        raise ServiceError("conflict", T("s_m_analysis_016"), T("s_m_analysis_017"))
    reason = p["reason"].strip()
    if not reason:
        raise ServiceError("bad_request", T("s_m_analysis_018"))
    sql = an.sql_of(root, doc["id"], step)
    keep = [a for a in an.accepted_valid(step, sql) if a["check"] != p["check"]]
    keep.append({"check": p["check"], "reason": reason, "at": now(), "fp": an.sql_fingerprint(sql)})
    step["accepted"] = keep
    an.save(ctx, root, doc, T("s_m_analysis_019", check=p['check']))
    _emit_steps(ctx, root, doc, [step["id"]])
    return an.step_view(ctx, root, pj.load_doc(root), doc, step)


# --- результат -------------------------------------------------------------------------------------------------------------


@rpc("result.page", obj({"project": str, "ref": str, "offset": int, "limit": int},
                        {"sort": obj({"column": str, "desc": bool}), "filter": str}))
async def result_page(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    return await asyncio.to_thread(rs.page, root, p["ref"], p["offset"], p["limit"], p.get("sort"), p.get("filter"))


@rpc("result.passport", obj({"project": str, "ref": str, "column": str}, {"key": map_of(any_), "row": int}))
async def result_passport(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    return await asyncio.to_thread(rs.passport, ctx, root, p["ref"], p["column"], p.get("key"), p.get("row"))


@rpc("result.rows", obj({"project": str, "ref": str, "column": str, "row": int}, {"limit": int}))
async def result_rows(ctx: Context, p: dict[str, Any]) -> Any:
    """Строки, из которых посчитано число (`rows_svc`): со сверкой суммы или числа строк; сложный запрос — cannot_open_rows."""
    from analyst.service import rows_svc

    root = _root(p)
    pj.require_trusted(ctx, root)
    return await rows_svc.rows_behind(ctx, root, p["ref"], p["column"], p["row"], p.get("limit"))


@rpc("result.pivot", obj({"project": str, "ref": str, "rows": list_of(str), "cols": list_of(str), "value": str}))
async def result_pivot(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import pivot_svc

    return await asyncio.to_thread(pivot_svc.pivot, _root(p), p["ref"], p["rows"], p["cols"], p["value"])


@rpc("result.bins", obj({"project": str, "ref": str, "column": str}, {"bins": int}))
async def result_bins(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import pivot_svc

    return await asyncio.to_thread(pivot_svc.bins, _root(p), p["ref"], p["column"], p.get("bins"))


@rpc("result.waterfall", obj({"project": str, "ref": str, "x": str, "value": str}, {"total": str}))
async def result_waterfall(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import pivot_svc

    return await asyncio.to_thread(pivot_svc.waterfall, _root(p), p["ref"], p["x"], p["value"], p.get("total"))
