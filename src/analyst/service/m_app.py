"""Команды программы и проектов: app.*, project.*, edit.undo/redo, job.cancel."""

from __future__ import annotations

import json
import locale
from typing import Any

from analyst.service import projects as pj
from analyst.service import views
from analyst.service.errors import ServiceError
from analyst.service.files import write_json_atomic
from analyst.service.rpc import Context, log, rpc
from analyst.service.schema import enum, obj, opt
from analyst.service.util import computer_timezone, now
from analyst.service import i18n
from analyst.service.i18n import T


def _settings(ctx: Context) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if ctx.paths.settings.is_file():
        try:
            data = json.loads(ctx.paths.settings.read_text(encoding="utf-8"))
        except ValueError:
            data = {}
    lang = data.get("language") or _system_language()
    theme = data.get("theme")  # до 0.5.0 были только светлая, тёмная и «как в системе»
    style = data.get("style") if data.get("style") in STYLES else ("night" if theme == "dark" else "signal")
    follow = data["followDark"] if isinstance(data.get("followDark"), bool) else theme not in ("light", "dark")
    return {"style": style, "followDark": follow, "zoom": data.get("zoom") if data.get("zoom") in ZOOMS else 100, "language": lang if lang in ("ru", "en") else "en", "theme": data.get("theme") if data.get("theme") in ("light", "dark", "system") else "system",
            "textSize": data.get("textSize") if data.get("textSize") in ("normal", "large", "larger") else "normal"}


def _system_language() -> str:
    try:
        import ctypes

        return "ru" if (ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x19 else "en"  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return "ru" if (locale.getlocale()[0] or "").lower().startswith(("ru", "russian")) else "en"


def model_status(ctx: Context) -> dict[str, Any]:
    from analyst.service import model_svc

    return model_svc.status(ctx)


@rpc("app.info", obj())
async def app_info(ctx: Context, p: dict[str, Any]) -> Any:
    return {"version": pj.VERSION, "settings": _settings(ctx), "projects": pj.cards(ctx), "model": model_status(ctx)}


STYLES = ("signal", "night", "polosa")
ZOOMS = (80, 90, 100, 110, 125, 150)


@rpc("app.settings", obj(optional={"language": enum("ru", "en"), "theme": enum("light", "dark", "system"), "textSize": enum("normal", "large", "larger"),
                                  "style": enum(*STYLES), "followDark": bool, "zoom": enum(*ZOOMS), "notify": bool, "hintsOff": bool}, required={}), op=True)
async def app_settings(ctx: Context, p: dict[str, Any]) -> Any:
    s = _settings(ctx)
    if "theme" in p:  # окно прежней версии знает только тему
        s["style"], s["followDark"] = "night" if p["theme"] == "dark" else "signal", p["theme"] == "system"
    s.update({k: v for k, v in p.items() if k in ("language", "theme", "textSize", "style", "followDark", "zoom", "notify", "hintsOff")})
    write_json_atomic(ctx.paths.settings, s)
    i18n.sync(ctx.paths.settings)  # новый язык действует сразу, в том числе для уже посчитанных результатов
    return s


@rpc("project.create", obj({"name": str, "timezone": str}, {"parent": str}), op=True)
async def project_create(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.create(ctx, p["name"], p.get("parent"), p["timezone"])
    return views.project_view(ctx, root)


@rpc("project.open", obj({"path": str}))
async def project_open(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.open_project(ctx, p["path"])
    from analyst.service import analyses

    analyses.drop_orphan_runs(root)
    from analyst.service import live

    live.cleanup(root)  # временный вид (отбор щелчком, провал) с экрана не переживает открытие проекта
    return views.project_view(ctx, root)


@rpc("project.demo", obj({}, {"timezone": str}), op=True)
async def project_demo(ctx: Context, p: dict[str, Any]) -> Any:
    """Учебный проект создаётся сразу, данные, анализ и дашборд грузятся заданием (`job` в ответе). Повторный вызов догружает недостающее."""
    from analyst.service import demo_svc

    lang = _settings(ctx)["language"]
    name = T("s_m_app_001") if lang == "ru" else "Sample project"
    root = ctx.paths.documents / name
    if (root / "project.yaml").is_file():
        root = pj.open_project(ctx, str(root))
    else:
        zone, known = (p["timezone"], True) if p.get("timezone") else computer_timezone()  # окно знает пояс точно; пояс компьютера, а не UTC: «обновлено» совпадает с часами
        if not known:
            log("project.demo: computer time zone not recognised, UTC is used")
        root = pj.create(ctx, name, None, zone, demo=True)
    jobs: dict[str, str] = ctx.services.setdefault("demo_jobs", {})
    job = jobs.get(str(root))
    if job is None and not demo_svc.is_complete(root, lang):
        async def run(job_id: str, progress: Any) -> None:
            try:
                await demo_svc.build(ctx, root, lang, progress)
            finally:
                jobs.pop(str(root), None)
                ctx.emit({"type": "project.changed", "project": str(root)})

        job = ctx.jobs.start(run)
        jobs[str(root)] = job
    view = views.project_view(ctx, root)
    return {**view, "job": job}


@rpc("project.get", obj({"project": str}))
async def project_get(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    return views.project_view(ctx, root)


@rpc("project.rename", obj({"project": str, "name": str}), op=True)
async def project_rename(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    name = p["name"].strip()
    if not name or len(name) > 100:
        raise ServiceError("bad_request", T("s_m_app_002"))
    doc = pj.load_doc(root)
    doc["name"] = name
    pj.save_doc(ctx, root, doc, T("s_m_app_003"))
    pj.remember(ctx, root, name, opened=False)
    return views.project_view(ctx, root)


@rpc("project.timezone", obj({"project": str, "timezone": str}), op=True)
async def project_timezone(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    doc["timezone"] = pj.check_timezone(p["timezone"])
    pj.save_doc(ctx, root, doc, T("s_m_app_004"))
    from analyst.service import sources as sv

    for e in sv.entries(doc):  # границы суток меняются: исполнители источников создаются заново
        sv.drop_executor(ctx, root, e["id"])
    ctx.emit({"type": "project.changed", "project": str(root)})
    return views.project_view(ctx, root)


@rpc("project.trust", obj({"project": str}), op=True)
async def project_trust(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    pj.trust_store(ctx).trust(root)
    return views.project_view(ctx, root)


@rpc("project.forget", obj({"path": str}), op=True)
async def project_forget(ctx: Context, p: dict[str, Any]) -> Any:
    pj.forget(ctx, pj.norm(p["path"]))
    return await app_info(ctx, {})


@rpc("edit.undo", obj({"project": str}), op=True)
async def edit_undo(ctx: Context, p: dict[str, Any]) -> Any:
    return _history(ctx, p["project"], "undo")


@rpc("edit.redo", obj({"project": str}), op=True)
async def edit_redo(ctx: Context, p: dict[str, Any]) -> Any:
    return _history(ctx, p["project"], "redo")


def _history(ctx: Context, project: str, what: str) -> Any:
    root = pj.norm(project)
    pj.load_doc(root)
    was = pj.trust_store(ctx).is_trusted(root)
    files = pj.files_of(root)
    label = files.undo() if what == "undo" else files.redo()
    if label is None:
        raise ServiceError("conflict", T("s_m_app_005") if what == "undo" else T("s_m_app_006"))
    pj.trust_store(ctx).refresh_if(root, was)
    ctx.emit({"type": "project.changed", "project": str(root)})
    return views.project_view(ctx, root)


@rpc("job.cancel", obj({"job": str}), immediate=True)
async def job_cancel(ctx: Context, p: dict[str, Any]) -> Any:
    ctx.jobs.cancel(p["job"])
    return {}
