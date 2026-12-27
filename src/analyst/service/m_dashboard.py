"""dashboard.* и export.*"""

from __future__ import annotations

from typing import Any

from analyst.service import analyses as an
from analyst.service import build_svc
from analyst.service import dashboards as dsh
from analyst.service import exports as ex
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service import tile_svc
from analyst.service import views
from analyst.service.errors import ServiceError
from analyst.service.m_analysis import PARAM
from analyst.service.rpc import Context, rpc
from analyst.service.schema import any_, enum, list_of, map_of, obj, opt
from analyst.service.i18n import T

TILE = obj({"id": str, "stepId": str, "analysisId": str, "title": str, "at": obj({"x": int, "y": int, "w": int, "h": int}),
            "params": map_of(str), "ignores": list_of(str)},
           {"kind": enum("step", "title", "text"), "text": str, "view": opt(any_), "compare": opt(any_), "page": str, "main": bool})
PAGE = obj({"id": str, "title": str})
PICK = obj({"source": str, "table": str, "date": opt(str), "grain": opt(enum(*build_svc.GRAINS)),
            "measures": list_of(obj({"column": opt(str), "agg": enum(*tile_svc.AGGS)})), "dims": list_of(str)})
FILTER = obj({"id": str, "label": str, "targets": list_of(obj({"source": str, "table": str, "column": str})), "values": list_of(any_)})
WHAT = obj({}, {"analysis": str, "dashboard": str})


PLAN = obj({"date": opt(str), "grain": opt(enum(*build_svc.GRAINS)), "period": opt(obj({"start": str, "end": str})),
            "measures": list_of(obj({"column": opt(str), "agg": enum(*build_svc.AGGS)})), "dims": list_of(str)})


def _root(p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    return root


@rpc("dashboard.create", obj({"project": str, "title": str}), op=True)
async def dashboard_create(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    title = p["title"].strip()
    if not title:
        raise ServiceError("bad_request", T("s_m_dashboard_001"))
    doc = {"id": dsh.new_id(root, title), "title": title, "params": {}, "tiles": []}
    dsh.save(ctx, root, doc, T("s_m_dashboard_002", title=title))
    ctx.emit({"type": "project.changed", "project": str(root)})
    return dsh.view(root, doc)


@rpc("dashboard.options", obj({"project": str, "source": str, "table": str}), op=True)
async def dashboard_options(ctx: Context, p: dict[str, Any]) -> Any:
    """Изучает таблицу, если надо, и отдаёт предложение событием build.options перед job.done."""
    root = _root(p)
    pj.require_trusted(ctx, root)
    doc = pj.load_doc(root)
    entry = sv.file_entry(doc, p["source"], p["table"]) if p["source"] == "local" else sv.find(doc, p["source"])
    if entry.get("type") == "postgres":
        sv.pg_config(ctx, doc, entry)  # нет пароля: отказ сразу, а не ошибка задания

    async def run(job: str, progress: Any) -> None:
        got = await build_svc.options(ctx, root, pj.load_doc(root), p["source"], p["table"], lambda text: progress(0, None, text))
        ctx.emit({"type": "build.options", "job": job, "options": got})

    return {"job": ctx.jobs.start(run)}


@rpc("dashboard.build", obj({"project": str, "source": str, "table": str, "title": str, "plan": PLAN}), op=True)
async def dashboard_build(ctx: Context, p: dict[str, Any]) -> Any:
    """Анализ с шагами и дашборд с плитками одним изменением (одна отмена), потом расчёт заданием."""
    root = _root(p)
    pj.require_trusted(ctx, root)
    made = await build_svc.build(ctx, root, pj.load_doc(root), p)
    ctx.emit({"type": "project.changed", "project": str(root)})
    dash = dsh.load(root, made["dashboard"])

    async def run(job: str, progress: Any) -> None:
        await dsh.refresh(ctx, root, made["dashboard"], progress)

    job = ctx.jobs.start(run)
    return {"dashboard": dsh.view(root, dash), "analysis": made["analysis"], "job": job}


@rpc("dashboard.tile", obj({"project": str, "dashboard": str}, {"tile": str, "pick": PICK, "sql": str, "source": str, "title": str, "page": str, "type": enum(*tile_svc.TYPES)}), op=True)
async def dashboard_tile(ctx: Context, p: dict[str, Any]) -> Any:
    """Собрать плитку на дашборде, поменять её выбор, вид или запрос. Число считает следующий dashboard.refresh с этой плиткой."""
    root = _root(p)
    pj.require_trusted(ctx, root)
    dash = dsh.load(root, p["dashboard"])
    made = await tile_svc.save_tile(ctx, root, dash, p)
    ctx.emit({"type": "dashboard.changed", "project": str(root), "dashboard": dash["id"]})
    ctx.emit({"type": "project.changed", "project": str(root)})
    return {**made, "dashboard": dsh.view(root, dsh.load(root, dash["id"]))}


LIVE = obj({}, {"picks": list_of(obj({"tile": str, "column": str, "value": any_})),
                "drill": map_of(obj({"grain": enum("quarter", "month", "week", "day"), "start": str, "end": str}))})


@rpc("dashboard.get", obj({"project": str, "dashboard": str}, {"live": LIVE}))
async def dashboard_get(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import live as live_mod

    root = _root(p)
    dash = dsh.load(root, p["dashboard"])
    return dsh.view(root, dash, live_mod.build(root, dash, p.get("live")) if p.get("live") else None)


@rpc("dashboard.save", obj({"project": str, "dashboard": str}, {"title": str, "params": list_of(PARAM), "tiles": list_of(TILE), "filters": list_of(FILTER), "pages": list_of(PAGE), "layout": int, "known": list_of(str)}), op=True)
async def dashboard_save(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    doc = dsh.load(root, p["dashboard"])
    dsh.apply_save(root, doc, p)
    dsh.save(ctx, root, doc, T("s_m_dashboard_003", title=doc['title']))
    ctx.emit({"type": "dashboard.changed", "project": str(root), "dashboard": doc["id"]})
    ctx.emit({"type": "project.changed", "project": str(root)})
    return dsh.view(root, doc)


@rpc("dashboard.refresh", obj({"project": str, "dashboard": str}, {"live": LIVE, "tiles": list_of(str)}), op=True)
async def dashboard_refresh(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import live as live_mod

    root = _root(p)
    pj.require_trusted(ctx, root)
    dash = dsh.load(root, p["dashboard"])
    if p.get("live"):
        live_mod.build(root, dash, p["live"])  # щелчок, который вывести нельзя, отказывает сразу, а не ошибкой задания

    async def run(job: str, progress: Any) -> None:
        await dsh.refresh(ctx, root, p["dashboard"], progress, p.get("live"), p.get("tiles"))

    return {"job": ctx.jobs.start(run)}


@rpc("dashboard.copy", obj({"project": str, "dashboard": str}, {"title": str}), op=True)
async def dashboard_copy(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    doc = dsh.copy(ctx, root, p["dashboard"], p.get("title"))
    ctx.emit({"type": "project.changed", "project": str(root)})
    return dsh.view(root, doc)


@rpc("dashboard.delete", obj({"project": str, "dashboard": str}), op=True)
async def dashboard_delete(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    dsh.delete(ctx, root, p["dashboard"])
    ctx.emit({"type": "project.changed", "project": str(root)})
    return views.project_view(ctx, root)


@rpc("export.preview", obj({"project": str, "what": WHAT, "format": enum("html", "xlsx")}))
async def export_preview(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    return ex.preview(ctx, root, p["what"], p["format"])


@rpc("export.create", obj({"project": str, "what": WHAT, "format": enum("html", "xlsx"), "path": str, "includeHidden": bool}, {"charts": list_of(obj({"id": str, "svg": str})), "style": enum("signal", "night", "polosa")}), op=True)
async def export_create(ctx: Context, p: dict[str, Any]) -> Any:
    root = _root(p)
    pj.require_trusted(ctx, root)
    return {"path": ex.create(ctx, root, p["what"], p["format"], p["path"], p["includeHidden"], p.get("charts"), p.get("style") or "signal")}


# --- фильтры (0.4.0) ----------------------------------------------------------------------------------------------------------


TARGET = obj({"source": str, "table": str, "column": str})


@rpc("filter.columns", obj({"project": str, "dashboard": str}))
async def filter_columns(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import filter_svc

    root = _root(p)
    pj.require_trusted(ctx, root)
    return await filter_svc.columns(ctx, root, dsh.load(root, p["dashboard"]))


@rpc("filter.values", obj({"project": str, "target": TARGET}, {"search": str}))
async def filter_values(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import filter_svc

    root = _root(p)
    pj.require_trusted(ctx, root)
    return await filter_svc.values(ctx, root, p["target"], p.get("search"))


@rpc("period.presets", obj({"project": str}))
async def period_presets(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import presets

    return presets.listing(_root(p))
