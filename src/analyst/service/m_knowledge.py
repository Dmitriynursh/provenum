"""Команды знаний: knowledge.*."""

from __future__ import annotations

from typing import Any

from analyst.service import knowledge_svc as ks
from analyst.service import learn_svc
from analyst.service import notes_svc
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service import views
from analyst.service.rpc import Context, rpc
from analyst.service.errors import from_exception
from analyst.service.i18n import T
from analyst.service.schema import enum, list_of, obj


@rpc("knowledge.scan", obj({"project": str, "source": str}, {"tables": list_of(str)}), op=True)
async def knowledge_scan(ctx: Context, p: dict[str, Any]) -> Any:
    """Изучение по кнопке: названные таблицы, без `tables` — заново все изученные таблицы источника."""
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    pj.require_trusted(ctx, root)
    entry = sv.find(doc, p["source"])
    if entry.get("type") == "postgres":
        sv.pg_config(ctx, doc, entry)  # нет пароля — отказ сразу, а не ошибка задания
    running = ctx.services.setdefault("scan_jobs", {})
    names = p.get("tables")
    key = (str(root), entry["id"], tuple(sorted(names)) if names is not None else None)  # другая таблица — своё задание, оно подождёт очереди
    if running.get(key) in ctx.jobs.running():
        return {"job": running[key]}  # изучение по кнопке уже идёт: возвращается его номер
    if names is None:
        names = learn_svc.learned_tables(root, doc, entry["id"])

    async def run(job: str, progress: Any) -> None:
        try:
            if names:
                learned = await learn_svc.learn(ctx, root, entry["id"], names, lambda text: progress(0, None, text), manual=True)
                if entry.get("type") == "postgres":
                    sv.mark_down(ctx, doc, entry["id"], None)
                progress(1, 1, T("s_knowledge_svc_004", p1=len(learned)))
        except Exception as exc:
            err = from_exception(exc)
            if err.code.startswith("pg_"):
                sv.mark_down(ctx, doc, entry["id"], err.message)
            raise

    job = ctx.jobs.start(run)
    running[key] = job
    return {"job": job}


@rpc("knowledge.prepare", obj({"project": str, "source": str, "sql": str}), op=True)
async def knowledge_prepare(ctx: Context, p: dict[str, Any]) -> Any:
    """Изучить таблицы запроса до запуска. Нужна окну ради даты «данные по»: без неё нечего предложить периоду по умолчанию."""
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    pj.require_trusted(ctx, root)
    if p["source"] != learn_svc.LOCAL:
        sv.find(doc, p["source"])

    async def run(job: str, progress: Any) -> None:
        await learn_svc.for_sql(ctx, root, p["source"], p["sql"], lambda text: progress(0, None, text))  # сбой не роняет: вернётся находкой у шага

    return {"job": ctx.jobs.start(run)}


@rpc("knowledge.list", obj({"project": str}, {"search": str}))
async def knowledge_list(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    found = ks.listing(root, doc, p.get("search"))
    return {**found, "facts": notes_svc.listing(root, doc, p.get("search")) + found["facts"]}  # написанное человеком — первым


@rpc("knowledge.note", obj({"project": str, "text": str}, {"id": str, "source": str, "table": str, "column": str}), op=True)
async def knowledge_note(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    pj.require_trusted(ctx, root)
    fact = notes_svc.save(ctx, root, doc, p)
    ctx.emit({"type": "knowledge.changed", "project": str(root), "source": fact["source"]})
    return fact


@rpc("knowledge.noteDelete", obj({"project": str, "id": str}), op=True)
async def knowledge_note_delete(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    pj.require_trusted(ctx, root)
    notes_svc.delete(ctx, root, p["id"])
    ctx.emit({"type": "knowledge.changed", "project": str(root), "source": ""})
    return {}


@rpc("knowledge.effect", obj({"project": str, "question": str}))
async def knowledge_effect(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import effect_svc

    root = pj.norm(p["project"])
    pj.load_doc(root)
    return {"effect": await effect_svc.effect(ctx, root, p["question"])}


@rpc("knowledge.answer", obj({"project": str, "question": str, "option": str}, {"note": str}), op=True)
async def knowledge_answer(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.require_trusted(ctx, root)
    affected = ks.answer(ctx, root, pj.load_doc(root), p["question"], p["option"], p.get("note", ""))
    return {**views.project_view(ctx, root), "affected": affected}


@rpc("knowledge.unanswer", obj({"project": str, "question": str}), op=True)
async def knowledge_unanswer(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.require_trusted(ctx, root)
    affected = ks.unanswer(ctx, root, pj.load_doc(root), p["question"])
    return {**views.project_view(ctx, root), "affected": affected}


@rpc("knowledge.resolve", obj({"project": str, "fact": str, "action": enum("confirm", "reject", "edit")}, {"text": str}), op=True)
async def knowledge_resolve(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    return ks.resolve(ctx, root, pj.load_doc(root), p["fact"], p["action"], p.get("text"))
