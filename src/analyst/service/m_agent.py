"""Команды агента, модели и журнала: agent.*, edit.accept/reject, model.*, journal.*."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from analyst.service import agent_svc as ag
from analyst.service import dash_chat as dc
from analyst.service import dashboards as dsh
from analyst.service.dbs import TurnJournal
from analyst.service import model_svc as ms  # noqa: F401
from analyst.service import projects as pj
from analyst.service import analyses as an
from analyst.service.errors import ServiceError
from analyst.service.rpc import Context, rpc
from analyst.service.schema import any_, enum, list_of, obj, opt
from analyst.service.util import utc_z
from analyst.service.i18n import T

PLAN = obj({"id": str, "text": str, "status": enum("todo", "doing", "done", "removed")})


@rpc("agent.start", obj({"project": str, "text": str, "mode": enum("ask", "work"),
                          "attach": list_of(obj({"kind": enum("step", "table", "source", "tile"), "id": str}, {"source": str}))}, {"analysis": str, "dashboard": str, "replaces": str}), op=True)
async def agent_start(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    if not p["text"].strip():
        raise ServiceError("bad_request", T("s_m_agent_001"))
    for a in p["attach"]:  # две записи: step и source — только kind и id; table — ещё source (старое окно его не присылало: допустимо, если источник один)
        if a["kind"] != "table" and "source" in a:
            raise ServiceError("bad_request", T("s_m_agent_010", kind=a["kind"]))
    dash = p.get("dashboard") or ""
    if bool(dash) == bool(p.get("analysis")) or any((a["kind"] == "tile") != bool(dash) for a in p["attach"] if a["kind"] in ("tile", "step")):
        raise ServiceError("bad_request", T("s_chat_where"))  # ход живёт либо в анализе, либо на дашборде
    turn = await ag.start(ctx, root, p.get("analysis") or "", p["text"].strip(), p["mode"], p["attach"], dash, p.get("replaces") or "")
    return turn.view()


@rpc("agent.turns", obj({"project": str, "dashboard": str}))
async def agent_turns(ctx: Context, p: dict[str, Any]) -> Any:
    """Разговор дашборда. У анализа он приходит вместе с самим анализом."""
    root = pj.norm(p["project"])
    pj.load_doc(root)
    dsh.load(root, p["dashboard"])
    ag.recover(ctx, root)
    return ag.load_turns(root, dc.key_of(p["dashboard"]))


@rpc("agent.decide", obj({"project": str, "turn": str, "accept": bool}, {"skip": list_of(str), "text": str}), op=True, immediate=True)
async def agent_decide(ctx: Context, p: dict[str, Any]) -> Any:
    t = ag.find_turn(ctx, p["turn"])
    ag.decide_board(ctx, t, p["accept"], p.get("skip") or [], (p.get("text") or "").strip()[:1000])
    return t.view()


@rpc("agent.undo", obj({"project": str, "dashboard": str, "turn": str}), op=True)
async def agent_undo(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    pj.require_trusted(ctx, root)
    turn = ag.undo_boards(ctx, root, p["dashboard"], p["turn"])
    return {"turn": turn, "dashboard": dsh.view(root, dsh.load(root, p["dashboard"]))}


@rpc("agent.steer", obj({"project": str, "turn": str, "text": str}), op=True, immediate=True)
async def agent_steer(ctx: Context, p: dict[str, Any]) -> Any:
    t = ag.find_turn(ctx, p["turn"])
    if not p["text"].strip():
        raise ServiceError("bad_request", T("s_m_agent_002"))
    text = p["text"].strip()
    t.steer.append(text)
    # дополнение хранится в ходе (activity) и в журнале сразу, а не когда модель его прочтёт: переживает остановку и перезапуск
    t.activity.append({"id": f"steer-{len(t.activity)}", "kind": "think", "title": T("s_m_agent_003"), "detail": text[:500], "status": "done", "seconds": None})
    TurnJournal(ag.get_journal(ctx, t.root), t.id, lambda: datetime.now(timezone.utc)).append("steer.received", text=text)
    ag.emit_turn(ctx, t, force=True)
    return t.view()


@rpc("agent.plan", obj({"project": str, "turn": str, "plan": list_of(PLAN)}), op=True, immediate=True)
async def agent_plan(ctx: Context, p: dict[str, Any]) -> Any:
    t = ag.find_turn(ctx, p["turn"])
    t.plan = [dict(i) for i in p["plan"]]
    t.steer.append(T("s_agent_plan_changed") + " " + "; ".join(f"[{i['status']}] {i['text']}" for i in t.plan))
    ag.emit_turn(ctx, t, force=True)
    return t.view()


@rpc("agent.stop", obj({"project": str, "turn": str}), op=True, immediate=True)
async def agent_stop(ctx: Context, p: dict[str, Any]) -> Any:
    t = ag.find_turn(ctx, p["turn"])
    if t.task is not None:
        t.task.cancel()
        import asyncio

        await asyncio.gather(t.task, return_exceptions=True)
    return t.view()


@rpc("agent.answer", obj({"project": str, "turn": str, "option": str}, {"text": str}), op=True, immediate=True)
async def agent_answer(ctx: Context, p: dict[str, Any]) -> Any:
    t = ag.find_turn(ctx, p["turn"])
    if t.waiting is None or t.question is None:
        raise ServiceError("conflict", T("s_m_agent_004"))
    options = {o["id"]: o["label"] for o in t.question["options"]}
    if p["option"] not in options and not p.get("text"):
        raise ServiceError("bad_request", T("s_m_agent_005"))
    answer = (p.get("text") or "").strip() or options[p["option"]]
    if not t.waiting.done():
        t.waiting.set_result(answer)
    return t.view()


@rpc("edit.accept", obj({"project": str, "analysis": str, "edit": str}), op=True)
async def edit_accept(ctx: Context, p: dict[str, Any]) -> Any:
    return ag.decide_edit(ctx, pj.norm(p["project"]), p["analysis"], p["edit"], True)


@rpc("edit.reject", obj({"project": str, "analysis": str, "edit": str}), op=True)
async def edit_reject(ctx: Context, p: dict[str, Any]) -> Any:
    return ag.decide_edit(ctx, pj.norm(p["project"]), p["analysis"], p["edit"], False)


# --- журнал ------------------------------------------------------------------------------------------------------------------


def _turn_summary(recs: list[dict[str, Any]]) -> dict[str, Any]:
    meta = next((r for r in recs if r["kind"] == "service.turn"), {})
    start = next((r for r in recs if r["kind"] == "turn.start"), {})
    end = next((r for r in recs if r["kind"] == "turn.end"), None)
    sent = sum(1 for r in recs if r["kind"] == "model.sent")
    status = {"answered": "answered", "declined": "declined", "limit": "limit", "error": "error", "stopped": "stopped"}.get(end["status"], "error") if end else "running"
    return {
        "id": recs[0]["turn"], "analysisId": meta.get("analysis", ""), **({"dashboardId": meta["dashboard"]} if meta.get("dashboard") else {}), "text": meta.get("text", start.get("task", "")), "status": status,
        "startedAt": utc_z(recs[0]["t"]), "usage": ag.usage_view(end.get("usage") if end else None),
        "queries": sum(1 for r in recs if r["kind"] == "tool.call" and r["name"] in ("query_run", "step_write", "dashboard_change")),
        "sentSummary": T("s_m_agent_006", sent=sent),
    }


@rpc("journal.list", obj({"project": str, "offset": int, "limit": int}))
async def journal_list(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    ag.recover(ctx, root)
    if p["offset"] < 0 or not 1 <= p["limit"] <= 200:
        raise ServiceError("bad_request", T("s_m_agent_007"))
    if not (root / ".local" / "journal.db").is_file():
        return {"turns": [], "total": 0}
    db = ag.get_journal(ctx, root)
    turns = list(reversed(db.turns()))
    page = turns[p["offset"]: p["offset"] + p["limit"]]
    return {"turns": [_turn_summary(db.records(t)) for t in page], "total": len(turns)}


@rpc("journal.sent", obj({"project": str, "turn": str}))
async def journal_sent(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    if not (root / ".local" / "journal.db").is_file():
        raise ServiceError("not_found", T("s_m_agent_008"))
    recs = ag.get_journal(ctx, root).records(p["turn"])
    if not recs:
        raise ServiceError("not_found", T("s_m_agent_009"))
    out = []
    level = next((int(r["level"]) for r in recs if r["kind"] == "turn.start" and "level" in r), 2)  # уровень, на котором шёл ход
    calls = [r for r in recs if r["kind"] == "model.call"]
    for i, r in enumerate([r for r in recs if r["kind"] == "model.sent"]):
        usage = (calls[i].get("usage") if i < len(calls) else None) or {}
        content = r["system"] + "\n\n" + "\n\n".join(f"[{m['role']}] {m['content'] if isinstance(m['content'], str) else json.dumps(m['content'], ensure_ascii=False)}" for m in r["messages"])
        out.append({"at": utc_z(r["t"]), "model": r.get("model", ""), "level": level, "tokens": int(usage.get("input_tokens", 0)), "content": content})
    return out
