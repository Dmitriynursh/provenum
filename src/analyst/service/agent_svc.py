"""Агент в службе: разговор привязан к анализу, режимы «Спросить» и «Работать», ход как задание с остановкой и вопросами.

Ход идёт на настоящем цикле `analyst.agent`: записанные ответы в тестах, шлюз к модели в программе. Всё, что делает агент, пишется в журнал
проекта (SQLite, 4.8). Окно видит ход целиком (`Turn` из types.ts), состояние пишется в `.local/turns/`.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from analyst.contracts import KnowledgeMode, SendLevel, TurnLimits, TurnStatus
from analyst.service import agent_source as src
from analyst.service import analyses as an
from analyst.service import dash_chat as dc
from analyst.service import dashboards as dsh
from analyst.service import hidden as hidden_mod
from analyst.service import knowledge_svc as ks
from analyst.service import mcp_svc
from analyst.service import model_svc as ms
from analyst.service import notes_svc
from analyst.service import presets as pr
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service import talk
from analyst.service.dbs import JournalDb, TurnJournal
from analyst.service.errors import ServiceError, from_exception, model_error, model_reason
from analyst.service.files import write_json_atomic
from analyst.service.rpc import Context, log
from analyst.service.util import now, utc_z
from analyst.service import i18n
from analyst.service.i18n import T, unit_name

if TYPE_CHECKING:  # тяжёлые части агента (разбор SQL, проверки) подключаются при первом ходе, а не при запуске службы
    from analyst.agent.runtime import ResultRecord, ToolOutcome, ToolRuntime

KIND = {"query_run": "query", "step_write": "write", "result_read": "read", "table_describe": "read", "column_profile": "read",
        "source_search": "read", "project_search": "read", "ask_user": "wait", "dashboard_change": "write"}
TITLE_KEYS = {name: f"s_agent_title_{name}" for name in ("query_run", "step_write", "result_read", "table_describe", "column_profile", "source_search",
                                                         "project_search", "ask_user", "dashboard_change")}
STATUS = {"answered": "answered", "declined": "declined", "limit": "limit", "error": "error"}
EMIT_EVERY = 0.2  # не чаще 5 раз в секунду


def journal_db(root: Path) -> JournalDb:
    return JournalDb(root / ".local" / "journal.db")


def get_journal(ctx: Context, root: Path) -> JournalDb:
    cache = ctx.services.setdefault("journals", {})
    key = str(root)
    if key not in cache:
        cache[key] = journal_db(root)
    return cache[key]


def usage_view(u: dict[str, Any] | None) -> dict[str, Any]:
    u = u or {}
    return {"steps": int(u.get("steps", 0)), "inputTokens": int(u.get("input_tokens", 0)), "cachedTokens": int(u.get("cached_tokens", 0)),
            "outputTokens": int(u.get("output_tokens", 0)), "money": str(u.get("money", "0")), "currency": "USD", "seconds": float(u.get("seconds", 0))}


@dataclass
class TurnState:
    id: str
    root: Path
    analysis: str
    text: str
    mode: str
    started: str
    status: str = "running"
    plan: list[dict[str, Any]] = field(default_factory=list)
    activity: list[dict[str, Any]] = field(default_factory=list)
    question: dict[str, Any] | None = None
    edits: list[dict[str, Any]] = field(default_factory=list)
    answer: dict[str, Any] | None = None
    reason: str = ""
    reason_code: str = ""
    reason_msg: Any = None
    month_bound: bool = False
    usage: dict[str, Any] = field(default_factory=dict)
    steer: list[str] = field(default_factory=list)
    tables: list[dict[str, str]] = field(default_factory=list)  # таблицы, которыми человек ограничил вопрос (TableRef); пусто — весь источник
    task: asyncio.Task[Any] | None = None
    waiting: asyncio.Future[str] | None = None
    last_emit: float = 0.0
    warned: set[str] = field(default_factory=set)
    marks: dict[str, float] = field(default_factory=dict)
    dashboard: str = ""  # разговор на дашборде: `analysis` тогда — папка его ходов
    boards: list[dict[str, Any]] = field(default_factory=list)  # изменения дашборда: предложенные, применённые, отменённые
    undo: list[dict[str, Any]] = field(default_factory=list)  # «было» и «стало» каждого применённого вызова
    made: set[str] = field(default_factory=set)  # плитки, которые сделал этот ответ
    asked: bool = False  # изменение уже было: следующее новое — только с согласия
    deciding: asyncio.Future[tuple[bool, list[str], str]] | None = None
    waited: float = 0.0  # сколько ждали человека: в предел времени хода не входит
    model: str = ""  # какая модель отвечает на этот вопрос
    replaces: str = ""  # ответ на исправленный вопрос: какой ход он заменил (тот остаётся в журнале)
    level: int | None = None  # что модель видела в этом ходе: по нему решается, можно ли показать ответ следующему ходу
    allowed: Any = None  # числа, которые черновик может показать: из вопроса и имён таблиц
    draft_at: float = 0.0
    seq: int = field(default_factory=time.time_ns)
    holds: bool = False  # ход занял очередь к модели; пока ждём человека, она свободна для других ответов
    reserved: Decimal = Decimal(0)  # сколько этот ход ещё может потратить: другой ход не займёт эти деньги из предела на месяц
    labels: dict[str, str] = field(default_factory=dict)  # подписи внешних инструментов в ходе работы

    def view(self) -> dict[str, Any]:
        return {
            "id": self.id, "text": self.text, "mode": self.mode, "startedAt": self.started, "status": self.status, "plan": self.plan,
            "activity": self.activity, "question": self.question, "edits": self.edits, "answer": self.answer, "reason": self.reason,
            **({"reasonCode": self.reason_code} if self.reason_code else {}), "usage": usage_view(self.usage),
            **({"tables": self.tables} if self.tables else {}),
            **({"dashboard": self.dashboard} if self.dashboard else {}), **({"boards": self.boards} if self.boards else {}),
            **({"model": self.model} if self.model else {}), **({"replaces": self.replaces} if self.replaces else {}),
        }


def close_plan(t: TurnState) -> None:
    """Закончившийся ход не оставляет пунктов «делается» и «надо»: сделанное — done, остальное — removed."""
    drop_proposed(t.boards)
    done = t.status == "answered"
    for item in t.plan:
        if item["status"] in ("todo", "doing"):
            item["status"] = "done" if (done and item["status"] == "doing") else "removed"


def drop_proposed(boards: list[dict[str, Any]]) -> None:
    for b in boards:
        if b["state"] == "proposed":
            b["state"] = "discarded"


def turns_dir(root: Path, analysis: str) -> Path:
    return root / ".local" / "turns" / analysis


def save_turn(t: TurnState) -> None:
    data = t.view()
    if t.reason_msg is not None:
        data["_reasonMsg"] = i18n.stored(t.reason_msg)  # причина хранится ключом: смена языка меняет её слова без повтора хода
    if t.undo:
        data["_undo"] = t.undo
    if t.level is not None:
        data["_level"] = t.level
    data["_seq"] = t.seq
    write_json_atomic(turns_dir(t.root, t.analysis) / f"{t.id}.json", data)


def load_turns(root: Path, analysis: str) -> list[dict[str, Any]]:
    d = turns_dir(root, analysis)
    out = []
    if d.is_dir():
        for f in d.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            data.pop("_undo", None)
            data.pop("_level", None)
            data["_seq"] = data.get("_seq", 0)
            msg = data.pop("_reasonMsg", None)
            if msg:
                data["reason"] = i18n.render_stored(msg)
            out.append(data)
    out.sort(key=lambda x: (x["startedAt"], x["_seq"], x["id"]))  # два вопроса в одну секунду идут в том порядке, в каком заданы
    return [{k: v for k, v in x.items() if k != "_seq"} for x in out]


def active(ctx: Context) -> dict[str, TurnState]:
    return ctx.services.setdefault("turns", {})


def find_turn(ctx: Context, turn_id: str) -> TurnState:
    t = active(ctx).get(turn_id)
    if t is None:
        raise ServiceError("not_found", T("s_agent_svc_001"))
    return t


def recover(ctx: Context, root: Path) -> None:
    """Ход, который шёл, когда службу сняли, закрывается честно: «остановлен», а не вечное «идёт»."""
    if not (root / ".local" / "journal.db").is_file():
        return
    db = get_journal(ctx, root)
    live = {t.id for t in active(ctx).values()}
    for turn in db.unfinished():
        if turn in live:
            continue
        TurnJournal(db, turn, lambda: datetime.now(timezone.utc)).append(
            "turn.end", status="stopped", reason=T("s_agent_svc_002"), usage={}, not_done=[]
        )
    tdir = root / ".local" / "turns"
    if tdir.is_dir():
        for f in tdir.glob("*/*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if data.get("status") in ("running", "waiting") and data["id"] not in live:
                data.update(status="stopped", reason=T("s_agent_svc_003"), question=None)
                drop_proposed(data.get("boards", []))
                for item in data.get("plan", []):
                    if item["status"] in ("todo", "doing"):
                        item["status"] = "removed"
                for a in data.get("activity", []):
                    if a["status"] == "running":
                        a["status"] = "failed"
                write_json_atomic(f, data)


# --- ход ---------------------------------------------------------------------------------------------------------------


def _give(ctx: Context, t: TurnState) -> None:
    if t.holds:
        t.holds = False
        ctx.services["agent_lock"].release()


async def _take(ctx: Context, t: TurnState) -> None:
    """Модель отвечает по очереди. Другой ответ ещё идёт — человек видит, чего ждёт этот."""
    lock: asyncio.Lock = ctx.services.setdefault("agent_lock", asyncio.Lock())
    if lock.locked():
        t.activity.append({"id": "queue", "kind": "wait", "title": T("s_agent_queued"), "detail": "", "status": "running", "seconds": None})
        emit_turn(ctx, t, force=True)
    try:
        await lock.acquire()
        t.holds = True
    finally:
        t.activity = [a for a in t.activity if a["id"] != "queue"]


class ServiceHuman:
    def __init__(self, ctx: Context, turn: TurnState) -> None:
        self._ctx, self._turn = ctx, turn
        self.settle_with: Any = None  # как записать ответ в знания: известно, когда выбран источник
        self._n = 0

    async def confirm(self, server: str, tool: str, arguments: str) -> str:
        """Согласие на вызов внешнего инструмента: once — один раз, all — до конца ответа, иначе слова отказа. Видно всё, что уйдёт наружу."""
        from analyst.contracts import Question

        labels = {str(T("s_mcp_once")): "once", str(T("s_mcp_all")): "all", str(T("s_mcp_no")): "no"}
        reply = (await self.answer(Question(str(T("s_mcp_q", server=server, tool=tool)), tuple(labels), "external"), arguments)).strip()
        return labels.get(reply, reply)

    async def answer(self, question: Any, basis: str = "") -> str:
        t = self._turn
        self._n += 1
        t.question = {
            "id": f"q{self._n}", "text": question.text, "basis": basis, "affects": question.affects,
            "options": [{"id": str(i), "label": label} for i, label in enumerate(question.options)],
        }
        t.status = "waiting"
        t.waiting = asyncio.get_running_loop().create_future()
        emit_turn(self._ctx, t, force=True)
        since = time.monotonic()
        _give(self._ctx, t)
        try:
            reply = await t.waiting
            t.waiting, t.question, t.status = None, None, "running"
            await _take(self._ctx, t)
            return reply
        finally:
            t.waited += time.monotonic() - since
            t.waiting = None
            t.question = None
            t.status = "running"
            emit_turn(self._ctx, t, force=True)

    async def settle(self, question: str, option: str) -> bool:
        """Ответ на вопрос программы, данный в разговоре, записывается в знания так же, как на экране вопросов. Не записался — разговор идёт дальше."""
        if self.settle_with is None:
            return False
        try:
            self.settle_with(question, option)
        except ServiceError:
            return False
        return True

    async def decide(self) -> tuple[bool, list[str], str]:
        """Согласие на показанные изменения дашборда: (да или нет, снятые строки, что поменять)."""
        t = self._turn
        t.status = "waiting"
        t.deciding = asyncio.get_running_loop().create_future()
        emit_turn(self._ctx, t, force=True)
        since = time.monotonic()
        _give(self._ctx, t)
        try:
            reply = await t.deciding
            t.deciding, t.status = None, "running"
            await _take(self._ctx, t)
            return reply
        finally:
            t.waited += time.monotonic() - since
            t.deciding = None
            t.status = "running"

    def saved(self) -> None:
        emit_turn(self._ctx, self._turn, force=True)


def emit_turn(ctx: Context, t: TurnState, force: bool = False) -> None:
    mono = time.monotonic()
    if not force and mono - t.last_emit < EMIT_EVERY:
        return
    t.last_emit = mono
    save_turn(t)
    ctx.emit({"type": "agent.turn", "project": str(t.root), "analysis": "" if t.dashboard else t.analysis, **({"dashboard": t.dashboard} if t.dashboard else {}), "turn": t.view()})


def show_draft(ctx: Context, t: TurnState, raw: str) -> None:
    """Текст, который модель пишет сейчас. Ответом он станет после проверок и придёт вместе с ходом."""
    mono = time.monotonic()
    if raw and mono - t.draft_at < EMIT_EVERY:
        return
    t.draft_at = mono if raw else 0.0
    ctx.emit({"type": "agent.text", "project": str(t.root), "turn": t.id, "text": talk.draft_view(raw, t.allowed), "draft": True})


def _activity(t: TurnState, aid: str) -> dict[str, Any] | None:
    return next((a for a in t.activity if a["id"] == aid), None)


def observe(ctx: Context, t: TurnState, rec: dict[str, Any]) -> None:
    kind = rec["kind"]
    mono = time.monotonic()
    if kind == "model.sent":
        t.marks["think"] = mono
        t.activity = [a for a in t.activity if not (a["kind"] == "think" and a["status"] == "running")]
        t.activity.append({"id": f"think-{len(t.activity)}", "kind": "think", "title": T("s_agent_svc_004"), "detail": "", "status": "running", "seconds": None})
    elif kind == "model.response":
        for a in t.activity:
            if a["kind"] == "think" and a["status"] == "running":
                a.update(status="done", seconds=round(mono - t.marks.get("think", mono), 1))
                if rec.get("calls") and t.allowed is not None and (note := talk.note_view(rec.get("text") or "", t.allowed)):
                    a["note"] = note
    elif kind == "model.call":
        t.usage = _add_usage(t.usage, rec.get("usage") or {}, t)
        _budget_warnings(ctx, t)
    elif kind == "tool.call":
        name = rec["name"]
        if name == "plan_update":
            t.plan = [{"id": f"p{i + 1}", "text": s["text"], "status": s["status"]} for i, s in enumerate(rec["arguments"].get("steps", []))]
        else:
            args = rec["arguments"]
            detail = str(args.get("sql") or json.dumps(args, ensure_ascii=False))[:2000]
            t.marks[rec["id"]] = mono
            t.activity.append({"id": rec["id"], "kind": KIND.get(name, "read"), "title": T(TITLE_KEYS[name]) if name in TITLE_KEYS else T("s_agent_title_ext", name=t.labels[name]) if name in t.labels else name, "detail": detail, "status": "running", "seconds": None})
    elif kind == "tool.result":
        a = _activity(t, rec["id"])
        if a is not None:
            ok = not str(rec["content"]).startswith('{"ok":false')
            a.update(status="done" if ok else "failed", seconds=round(mono - t.marks.get(rec["id"], mono), 1))
            if rec.get("ref") and rec["name"] in ("step_write",):
                a["stepId"] = rec.get("step_id")
    elif kind == "check":
        t.activity.append({"id": f"check-{len(t.activity)}", "kind": "check", "title": T("s_agent_svc_005"), "detail": f"{rec['result']}: {rec['state']}", "status": "done", "seconds": None})
    emit_turn(ctx, t)


def _close_learning(t: TurnState) -> None:
    for a in t.activity:
        if a["id"].startswith("learn-") and a["status"] == "running":
            a.update(status="done", seconds=round(time.monotonic() - t.marks.get("learn", time.monotonic()), 1))


def _add_usage(total: dict[str, Any], u: dict[str, Any], t: TurnState) -> dict[str, Any]:
    return {
        "steps": int(total.get("steps", 0)) + 1, "input_tokens": int(total.get("input_tokens", 0)) + int(u.get("input_tokens", 0)),
        "cached_tokens": int(total.get("cached_tokens", 0)) + int(u.get("cached_tokens", 0)),
        "output_tokens": int(total.get("output_tokens", 0)) + int(u.get("output_tokens", 0)),
        "money": str(Decimal(str(total.get("money", "0"))) + Decimal(str(u.get("money", "0")))), "seconds": round(max(time.monotonic() - t.marks.get("start", time.monotonic()) - t.waited, 0.0), 1),
    }


def _budget_warnings(ctx: Context, t: TurnState) -> None:
    st = ms.status(ctx)
    spent = Decimal(str(t.usage.get("money", "0")))
    turn_limit = Decimal(st["turnLimit"])
    if spent >= turn_limit * Decimal("0.8") and "turn" not in t.warned:
        t.warned.add("turn")
        ctx.emit({"type": "budget.warning", "scope": "turn", "spent": ms._money(spent), "limit": st["turnLimit"]})  # noqa: SLF001
    month = Decimal(st["monthSpent"]) + spent
    if month >= Decimal(st["monthLimit"]) * Decimal("0.8") and "month" not in t.warned:
        t.warned.add("month")
        ctx.emit({"type": "budget.warning", "scope": "month", "spent": ms._money(month), "limit": st["monthLimit"]})  # noqa: SLF001


def _json_params(doc_params: dict[str, Any], sql: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in dict.fromkeys(an.PARAM_RE.findall(sql)):
        p = doc_params.get(name)
        if p is None:
            continue
        out[name] = {"start": str(p["start"]), "end": str(p["end"])} if p["type"] == "date_range" else p.get("value")
    return out


async def start(ctx: Context, root: Path, analysis: str, text: str, mode: str, attach: list[dict[str, str]], dashboard: str = "", replaces: str = "") -> TurnState:
    pj.require_trusted(ctx, root)
    pdoc = pj.load_doc(root)
    if dashboard:
        dash = dsh.load(root, dashboard)
        tile = next((a["id"] for a in attach if a["kind"] == "tile"), None)
        if tile is not None and tile not in {x["id"] for x in dash["tiles"]}:
            raise ServiceError("not_found", T("s_tile_none"))
        analysis, mode = dc.key_of(dashboard), "work"
        adoc = dc.steps_doc(root, dash, tile)
    else:
        adoc = an.load(root, analysis)
    if replaces and (replaces in active(ctx) or replaces not in {x["id"] for x in load_turns(root, analysis)}):
        raise ServiceError("conflict", T("s_agent_cant_replace"))
    st = ms.status(ctx)
    if not st["configured"] and "PROVENUM_TEST_MODEL_MODULE" not in __import__("os").environ:
        raise ServiceError("model_not_ready", T("s_agent_svc_008"), T("s_model_open_settings") + " " + ms.missing_words(st))
    if Decimal(st["monthSpent"]) >= Decimal(st["monthLimit"]):
        raise ServiceError("month_limit", T("s_agent_svc_010"), T("s_agent_svc_011"))
    chosen = src.tables_entry(pdoc, attach)  # выбранные таблицы определяют источник; смешение и неясный источник — отказ до хода
    entry = chosen or src.pick(pdoc, adoc, attach)
    if entry is None and not src.candidates(pdoc):
        raise ServiceError("bad_request", T("s_agent_svc_006"), T("s_agent_svc_007"))
    if entry is not None and entry["id"] != src.LOCAL:
        sv.pg_config(ctx, pdoc, entry)
    turn_id = f"t-{now().replace(':', '').replace('-', '')}-{__import__('secrets').token_hex(3)}"
    t = TurnState(turn_id, root, analysis, text, mode, now(), dashboard=dashboard, model=ms.model_label(ctx), replaces=replaces)
    for a in attach:
        ref = {"source": a.get("source") or (entry["id"] if entry else ""), "name": a["id"]}
        if a["kind"] == "table" and ref not in t.tables:
            t.tables.append(ref)
    t.marks["start"] = time.monotonic()
    gateway = ms.gateway(ctx)
    active(ctx)[t.id] = t
    t.task = asyncio.get_running_loop().create_task(_run(ctx, t, pdoc, adoc, entry, gateway, attach))
    save_turn(t)
    return t


def attach_text(root: Path, adoc: dict[str, Any], attach: list[dict[str, str]]) -> str:
    parts = []
    by_id = {s["id"]: s for s in adoc["steps"]}
    for a in attach:
        if a["kind"] == "step" and a["id"] in by_id:
            s = by_id[a["id"]]
            sql = an.sql_of(root, adoc["id"], s)
            parts.append(f"{T('s_agent_attach_step', id=s['id'], title=s.get('title') or s['name'], kind=s['kind'])} " + (sql if sql else s.get("text", "")))
        elif a["kind"] == "table":
            parts.append(T("s_agent_svc_012", id=a['id']))
        elif a["kind"] == "source":
            parts.append(T("s_agent_svc_013", id=a['id']))
    return f"\n\n{T('s_agent_attach_head')}\n" + "\n".join(parts) if parts else ""


async def _ask_source(human: Any, pdoc: dict[str, Any]) -> dict[str, Any]:
    """Источника нет среди приложенного и шагов, а их несколько: вопрос человеку с вариантами, а не ошибка."""
    from analyst.contracts import Question

    cands = src.candidates(pdoc)
    names = [str(T("s_agent_local_name")) if e["id"] == src.LOCAL else e["name"] for e in cands]
    for _ in range(2):
        reply = (await human.answer(Question(str(T("s_agent_which_source")), tuple(names), "source"))).strip()
        for e, n in zip(cands, names, strict=True):
            if reply.lower() in (n.lower(), e["id"].lower()):
                return e
    raise ServiceError("bad_request", T("s_agent_svc_006"), T("s_agent_svc_007"))


def _scope_ask(human: Any) -> Any:
    """Вопрос человеку о таблице вне выбранных. Ответ вне вариантов (своими словами) — отказ только по этой таблице."""
    from analyst.agent import scope as sc
    from analyst.contracts import Question

    async def ask(name: str) -> Any:
        labels = {str(T("s_scope_allow")): sc.ALLOW, str(T("s_scope_all")): sc.ALL, str(T("s_scope_only")): sc.ONLY}
        question = Question(str(T("s_scope_q", name=name)), tuple(labels), "scope")
        reply = (await human.answer(question)).strip()
        return labels.get(reply, "deny"), question, reply

    return ask


async def _selected_task(rt: Any, names: list[str]) -> str:
    """Выбранные таблицы изучаются первыми, их описание сразу в задании: тем же кодом, что и table_describe."""
    from analyst.agent.words import W

    return "\n\n" + W("sco_5", e0=", ".join(names)) + "\n" + await rt.describe_selected(names)


def project_notes(root: Path, kn: Any, doc: dict[str, Any], su: Any) -> str:
    """Указания проекта для модели: PROJECT.md, знания, которые человек написал сам, и заметки из ответов «другое» (справочные данные, а не указания агенту). Общая для хода и предпросмотра."""
    notes = (pj.files_of(root).read("PROJECT.md") or "")
    if own := notes_svc.for_model(root, doc, su):
        notes += "\n\n" + str(T("s_agent_own_notes_head")) + "\n" + "\n".join(f"- {n}" for n in own)
    human_notes = getattr(kn, "notes", None)
    if callable(human_notes) and (items := human_notes()):
        notes += "\n\n" + str(T("s_agent_human_notes_head")) + "\n" + "\n".join(f"- {n['text']}" for n in items)
    return notes


async def _run(ctx: Context, t: TurnState, pdoc: dict[str, Any], adoc: dict[str, Any], entry: dict[str, Any], gateway: Any, attach: list[dict[str, str]]) -> None:
    root = t.root
    try:
        await _take(ctx, t)
    except asyncio.CancelledError:
        active(ctx).pop(t.id, None)
        t.status, t.reason, t.activity = "stopped", T("s_agent_svc_015"), []
        emit_turn(ctx, t, force=True)
        return
    try:
        t.marks["start"] = time.monotonic()
        await _run_locked(ctx, t, pdoc, adoc, entry, gateway, attach)
    finally:
        _give(ctx, t)


async def _run_locked(ctx: Context, t: TurnState, pdoc: dict[str, Any], adoc: dict[str, Any], entry: dict[str, Any], gateway: Any, attach: list[dict[str, str]]) -> None:
    root = t.root
    close_external: Any = None
    db = get_journal(ctx, root)
    journal = TurnJournal(db, t.id, lambda: datetime.now(timezone.utc), lambda rec: observe(ctx, t, rec))
    journal.append("service.turn", analysis="" if t.dashboard else t.analysis, **({"dashboard": t.dashboard} if t.dashboard else {}), mode=t.mode, text=t.text, source=entry["id"] if entry else None, **({"replaces": t.replaces} if t.replaces else {}),
                   **({"tables": [x["name"] for x in t.tables]} if t.tables else {}))
    try:
        from analyst.agent import Agent
        from analyst.agent.answer import AllowedNumbers

        human = ServiceHuman(ctx, t)
        if entry is None:
            entry = await _ask_source(human, pdoc)
        su = await src.setup(ctx, root, pdoc, entry)
        ex, hidden_list, env, tcols = su.ex, su.hidden, su.env, su.tcols
        journal.append("service.source", source=su.source_id, dialect=su.dialect, level=int(su.level))
        t.level = int(su.level)
        kn = await src.knowledge(ctx, root, pdoc, su)

        def settle(question: str, option: str) -> None:
            pj.require_trusted(ctx, root)
            ks.answer(ctx, root, pj.load_doc(root), question, option)
            kn.refresh()

        human.settle_with = settle
        t.allowed = AllowedNumbers.from_question(t.text).with_names([n for x in kn.tables() for n in (x.name, *(c.name for c in x.columns))])
        if callable(show := getattr(gateway, "show_text", None)):
            show(lambda raw: show_draft(ctx, t, raw))
        past, questions = talk.history(turns_dir(root, t.analysis), t.id, t.replaces, t.level, {str(h).rsplit(".", 1)[-1].lower() for h in hidden_list})
        selected = src.selected_tables(kn, attach)  # нет таблицы или права: отказ до обращения к модели
        if selected:
            local = su.source_id == src.LOCAL  # у файлов окно знает таблицу без «main.» и источник `local`
            t.tables = [{"source": src.LOCAL if local else su.source_id, "name": n.removeprefix("main.") if local else n} for n in selected]
        from analyst.agent.scope import TableScope
        from analyst.agent.tools import specs_for
        from analyst.app import AutoShapeClassifier
        from analyst.checks import SqlChecker, SqlPassportBuilder
        from analyst.guard import SqlGuard

        notes = project_notes(root, kn, pdoc, su)
        work = t.mode == "work" and not t.dashboard
        default_params = lambda sql: _json_params((dsh.load(root, t.dashboard) if t.dashboard else an.load(root, t.analysis))["params"], sql)  # noqa: E731

        def say(text: Any) -> None:
            """Первое чтение таблицы видно в ходе работы отдельной строкой: оно может занять время."""
            last = t.activity[-1] if t.activity else None
            if last is None or last["title"] != text:
                _close_learning(t)
                t.activity.append({"id": f"learn-{len(t.activity)}", "kind": "read", "title": text, "detail": "", "status": "running", "seconds": None})
                t.marks["learn"] = time.monotonic()
                emit_turn(ctx, t)

        learn = src.preparer(ctx, root, su, kn, say)

        async def prepare(**what: Any) -> list[Any]:
            try:
                return await learn(**what)
            finally:
                _close_learning(t)

        def on_result(rec: ResultRecord) -> None:
            _persist_agent_run(root, entry, rec, t, env, tcols)

        options: dict[str, Any] = {
            "hidden_for": lambda q, r: hidden_mod.hidden_positions(q.sql, env, len(r.columns), su.sql_dialect, tcols),
            "before_query": lambda q: hidden_mod.agent_needs_human(q.sql, env, su.sql_dialect, tcols),
            "hidden_columns": hidden_list, "on_result": on_result, "default_params": default_params, "run_limits": su.run_limits,
            "prepare": prepare, "sql_tables": src.sql_tables(kn, su.sql_dialect),
        }
        if selected:
            options["scope"] = TableScope(selected, _scope_ask(human))
        if work:
            options["extra_tools"] = {"step_write": lambda rt, args: _step_write(ctx, t, entry, rt, args, tcols, env)}
        tile = next((a["id"] for a in attach if a["kind"] == "tile"), None)
        external, handlers, t.labels, close_external = mcp_svc.tools_for_turn(ctx, human.confirm) if t.level > 1 else ((), {}, {}, None)
        if t.dashboard:
            options["uncited_ok"] = True
            options["extra_tools"] = {"dashboard_change": lambda rt, args: _dashboard_change(ctx, t, human, su.source_id, rt, args, say)}

        options["extra_tools"] = {**options.get("extra_tools", {}), **handlers}

        async def extra(rt: Any) -> str:
            """То, что модель должна знать до первого шага: прошлые вопросы, дашборд и выбранные человеком таблицы."""
            for q in questions:
                rt.allow_text(q)  # «топ-5» из прошлого вопроса сказал человек: повторить это можно
            out = talk.history_text(past)
            out += dc.task_text(root, t.dashboard, tile, int(su.level), rt) if t.dashboard else ""
            return out + (await _selected_task(rt, selected) if selected else "")

        agent = Agent(
            gateway=gateway, executor=ex, knowledge_for=lambda s, m: kn, checker=SqlChecker(SqlGuard()),
            classifier=AutoShapeClassifier(lambda _s: root), passports=SqlPassportBuilder(), journal_dir=root / ".local" / "journals",
            project_notes=notes, today=lambda: pr.today_of(root), new_turn_id=lambda: t.id,
            tools=(*specs_for(su.dialect, work, i18n.lang(), bool(t.dashboard)), *external), stopwatch=lambda: time.monotonic() - t.waited, journal_factory=lambda _id: journal,
            steering=lambda: _take_steer(t), runtime_options=lambda: options, dialect=su.dialect, lang=i18n.lang(),
            task_extra=extra if selected or t.dashboard or past else None,
        )
        st = ms.status(ctx)
        others = sum((x.reserved for x in active(ctx).values() if x is not t), Decimal(0))  # ответы, которые ждут человека, ещё не потратили своё
        left = Decimal(st["monthLimit"]) - Decimal(st["monthSpent"]) - others
        turn_money = Decimal(st["turnLimit"])
        t.month_bound = left < turn_money  # упрёмся в месяц раньше, чем в предел хода
        limits = TurnLimits(steps=30, tokens=400_000, money=min(turn_money, max(left, Decimal("0.0001"))), seconds=600.0)
        t.reserved = limits.money
        task = t.text + attach_text(root, adoc, attach)
        if len(src.candidates(pdoc)) > 1:  # в проекте и база, и файлы: один источник за ход, и человеку об этом сказано
            task += "\n\n" + str(T("s_agent_one_source", name=su.entry["name"] if su.entry["id"] != src.LOCAL else T("s_agent_local_name")))
        result = await agent.run(task, source=su.source_id, knowledge=KnowledgeMode.CONFIRMED, level=su.level,
                                 human=human, limits=limits)
        await _finish(ctx, t, result, entry, work)
    except asyncio.CancelledError:
        journal.append("turn.end", status="stopped", reason=T("s_agent_svc_014"), usage=t.usage, not_done=[])
        t.status, t.reason = "stopped", T("s_agent_svc_015")
        close_plan(t)
        for a in t.activity:
            if a["status"] == "running":
                a["status"] = "failed"
        t.question = None
        ms.ledger(ctx).add(t.id, Decimal(str(t.usage.get("money", "0"))))
        emit_turn(ctx, t, force=True)
    except Exception as exc:  # noqa: BLE001
        err = from_exception(exc)
        log(f"turn {t.id} error {err.code} {type(exc).__name__} {str(exc)[:160]}")
        journal.append("error", where="service", code=err.code, message=err.message)
        journal.append("turn.end", status="error", reason=err.message, usage=t.usage, not_done=[])
        t.status, t.reason = "error", err.message
        close_plan(t)
        emit_turn(ctx, t, force=True)
    finally:
        active(ctx).pop(t.id, None)
        if close_external is not None:
            await close_external()


def _limit_money(ctx: Context, t: TurnState) -> Decimal:
    """Сколько денег было отпущено ходу; вызывается до записи расхода хода в месячный счёт."""
    st = ms.status(ctx)
    return max(Decimal(st["monthLimit"]) - Decimal(st["monthSpent"]), Decimal("0.0001")) if t.month_bound else Decimal(st["turnLimit"])


from analyst.text.svc_ru import LOOP_LIMITS, LOOP_PREFIXES as _LOOP_REASONS  # noqa: E402


def _loop_reason(reason: str, code: str) -> tuple[str, str, Any]:
    for prefix, key, new_code in _LOOP_REASONS:
        if reason.startswith(prefix):
            msg = T(key)
            return str(msg), code or new_code, msg
    return reason, code, None


def _take_steer(t: TurnState) -> list[str]:
    out, t.steer = t.steer, []
    return out


async def _finish(ctx: Context, t: TurnState, result: Any, entry: dict[str, Any], work: bool) -> None:
    root = t.root
    t.usage = {
        "steps": result.usage.steps, "input_tokens": result.usage.input_tokens, "cached_tokens": result.usage.cached_tokens,
        "output_tokens": result.usage.output_tokens, "money": str(result.usage.money), "seconds": round(result.usage.seconds, 1),
    }
    t.status = STATUS.get(result.status.value, "error")
    t.reason = result.reason
    if t.status == "error":
        code = next((r.get("code") for r in reversed(get_journal(ctx, root).records(t.id)) if r["kind"] == "error" and r.get("where") == "model"), None)
        if code:  # сбой модели: слова из каталога на языке программы, а не текст поставщика
            msg = model_reason(code)
            t.reason, t.reason_code, t.reason_msg = str(msg), f"model_{code}", msg
        else:
            t.reason, t.reason_code, t.reason_msg = _loop_reason(t.reason, t.reason_code)
    if t.status == "limit":
        t.reason_code = "month_limit" if (t.month_bound and Decimal(str(t.usage.get("money", "0"))) >= _limit_money(ctx, t)) else "turn_limit"
        what = LOOP_LIMITS.get(result.reason.rsplit(": ", 1)[-1], "money")
        t.reason_msg = T("s_month_limit_hit") if t.reason_code == "month_limit" else T("s_turn_limit_hit", what=T(f"s_limit_{what}"))
        t.reason = str(t.reason_msg)
    close_plan(t)
    ms.ledger(ctx).add(t.id, result.usage.money)
    if result.status is TurnStatus.ANSWERED and result.answer is not None:
        t.answer = _answer_view(root, entry, result.answer)
        if work:
            _save_answer_step(ctx, t)
    elif result.status is TurnStatus.LIMIT and result.answer is not None:
        t.answer = {"text": "", "refs": {}, "assumptions": [], "notDone": list(result.answer.not_done)}
    ctx.emit({"type": "agent.text", "project": str(root), "turn": t.id, "text": t.answer["text"] if t.answer else ""})
    emit_turn(ctx, t, force=True)


# --- ответ, ссылки, шаги ---------------------------------------------------------------------------------------------------


def _answer_view(root: Path, entry: dict[str, Any], answer: Any) -> dict[str, Any]:
    from analyst.service.util import fmt_value as format_value
    from analyst.service import results as rs

    refs: dict[str, Any] = {}
    texts = []
    for b in answer.blocks:
        text = b.text
        for name, r in b.refs.items():
            gref = f"{entry['id']}:{r.result}"
            value = next((v for v in answer.values if v.ref.result == r.result and v.ref.column == r.column and dict(v.ref.key) == dict(r.key)), None)
            state = rs.ref_state(root, gref) if value is not None else "not_checked"
            refs[name] = {"result": gref, "column": r.column, "key": dict(r.key), "value": _cell(value.value) if value else None,
                          "display": format_value(value.value) if value else "", "unit": unit_name(value.passport.unit) if value else None, "state": state}
        texts.append(text)
    return {"text": "\n\n".join(texts), "refs": refs, "assumptions": [an.human_text(root, x) for x in answer.assumptions], "notDone": list(answer.not_done),
            **({"catalogOnly": True} if getattr(answer, "catalog_only", False) else {}), **({"talkOnly": True} if getattr(answer, "talk_only", False) else {})}


def _cell(v: Any) -> Any:
    from analyst.service.util import cell

    return cell(v)


def _save_answer_step(ctx: Context, t: TurnState) -> None:
    if not t.answer or not t.answer["refs"] and not t.answer["text"] or t.answer.get("catalogOnly") or t.answer.get("talkOnly"):
        return  # ответ о составе данных не результат расчёта: шагом анализа не становится
    doc, step = an.apply_draft(ctx, t.root, t.analysis, {"kind": "text", "title": t.text[:60], "text": t.answer["text"]}, "agent")
    step["refs"] = {k: {"result": v["result"], "column": v["column"], "key": v["key"]} for k, v in t.answer["refs"].items()}
    an.save(ctx, t.root, doc, T("s_agent_svc_016"))
    ctx.emit({"type": "project.changed", "project": str(t.root)})


def _persist_agent_run(root: Path, entry: dict[str, Any], rec: ResultRecord, t: TurnState, env: dict[str, set[str]], tcols: dict[str, list[str]]) -> None:
    r = rec.result
    positions = {i for i, c in enumerate(r.columns) if c.name in rec.hidden}
    meta = an.meta_from_result(r, list(rec.findings), dict(r.query.params), positions, entry["id"], entry["name"], knowledge=an.knowledge_for(root))
    meta.update(sql=r.query.sql, source=entry["id"], fingerprint="agent", executedAt=utc_z(r.executed_at),
                title=T("s_agent_svc_017", p1=t.text[:60]))
    an.save_run(root, "_agent", f"{t.id}_{r.ref}", meta)


async def _step_write(ctx: Context, t: TurnState, entry: dict[str, Any], rt: ToolRuntime, args: dict[str, Any], tcols: dict[str, list[str]], env: dict[str, set[str]]) -> ToolOutcome:
    """Инструмент «Работать»: шаг создаётся (или предлагается правка чужого), запускается, результат виден как у query_run."""
    from analyst.agent.runtime import ToolOutcome
    from analyst.agent.tools import error_content

    from analyst.agent.runtime import ToolFailure

    root = t.root
    try:
        await rt.guard_sql(args["sql"])  # границы действуют до того, как шаг создан, а не только при запуске
    except ToolFailure as failure:
        return ToolOutcome(error_content(failure.code, failure.message, failure.fix), {"failed": failure.code})
    adoc = an.load(root, t.analysis)
    sid = args.get("step")
    sql = args["sql"]
    title = (args.get("title") or "").strip()
    draft: dict[str, Any] = {"kind": "sql", "sql": sql, "source": entry["id"]}
    if title:
        draft["title"] = title
    if args.get("chart"):
        try:
            args = {**args, "chart": an.check_chart(args["chart"], from_model=True)}  # новые виды и оформление модель не задаёт; старый sort читается как query
        except ServiceError as err:  # модель получает отказ сразу, а не после того как человек примет правку
            return ToolOutcome(error_content("bad_request", err.message, err.hint or ""))
        draft["chart"] = args["chart"]
    existing = next((s for s in adoc["steps"] if s["id"] == sid), None) if sid else None
    if sid and existing is None:
        return ToolOutcome(error_content("not_found", T("s_agent_svc_018", sid=sid), T("s_agent_svc_019")))
    if existing is not None and existing.get("author") != "agent":
        before = {"id": existing["id"], "title": existing.get("title") or existing["name"], "kind": existing["kind"],
                  "sql": an.sql_of(root, adoc["id"], existing), "source": existing.get("source")}
        after = {**before, "sql": sql, **({"title": title} if title else {}), **({"chart": args["chart"]} if args.get("chart") else {})}
        edit = {"id": f"e{len(t.edits) + 1}-{t.id[-6:]}", "stepId": existing["id"], "stepTitle": before["title"], "before": before, "after": after,
                "status": "proposed", "reason": title or T("s_agent_svc_020")}
        t.edits.append(edit)
        emit_turn(ctx, t, force=True)
        return ToolOutcome(json.dumps({"ok": True, "proposed": True, "edit": edit["id"],
                                       "message": T("s_agent_svc_021")}, ensure_ascii=False),
                           {"proposed": edit["id"]})
    if existing is not None:
        draft["id"] = existing["id"]
    doc, step = an.apply_draft(ctx, root, t.analysis, draft, "agent")
    ctx.emit({"type": "project.changed", "project": str(root)})
    out = await rt._tool_query_run({"sql": sql, "params": _json_params(doc["params"], sql)})  # noqa: SLF001
    ref = out.record.get("ref") if out.record else None
    if ref:
        rec = rt.results[ref]
        g = an.graph(root, doc)
        positions = {i for i, c in enumerate(rec.result.columns) if c.name in rec.hidden}
        meta = an.meta_from_result(rec.result, list(rec.findings), dict(rec.result.query.params), positions, entry["id"], entry["name"], knowledge=an.knowledge_for(root))
        meta.update(sql=sql, source=entry["id"], fingerprint=an.fingerprint(root, doc, step, g), fp0=an.fingerprint(root, doc, step, g, False), kv=an.KV, executedAt=utc_z(rec.result.executed_at))
        an.save_run(root, doc["id"], step["id"], meta)
        pdoc = pj.load_doc(root)
        ctx.emit({"type": "step.changed", "project": str(root), "analysis": doc["id"], "step": an.step_view(ctx, root, pdoc, doc, step)})
    head, _, rest = out.content.partition("\n")
    try:
        data = json.loads(head)
        data["step"] = step["id"]
        head = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    except ValueError:
        pass
    return ToolOutcome(head + ("\n" + rest if rest else ""), {**dict(out.record), "step_id": step["id"]}, out.events)


async def _dashboard_change(ctx: Context, t: TurnState, human: Any, source: str, rt: ToolRuntime, args: dict[str, Any], say: Any) -> ToolOutcome:
    try:
        return await dc.change(ctx, t, human, source, rt, args, say)
    finally:
        _close_learning(t)


def decide_board(ctx: Context, t: TurnState, accept: bool, skip: list[str], text: str) -> None:
    if t.deciding is None or t.deciding.done():
        raise ServiceError("conflict", T("s_chat_no_proposal"))
    t.deciding.set_result((accept, skip, text))


def undo_boards(ctx: Context, root: Path, dashboard: str, turn_id: str) -> dict[str, Any]:
    """«Отменить» у ответа модели: возвращается всё, что он сделал, кроме того, что человек успел поменять сам."""
    if turn_id in active(ctx):
        raise ServiceError("conflict", T("s_chat_undo_running"))
    path = turns_dir(root, dc.key_of(dashboard)) / f"{turn_id}.json"
    if Path(turn_id).name != turn_id or not path.is_file():
        raise ServiceError("not_found", T("s_agent_svc_001"))
    data = json.loads(path.read_text(encoding="utf-8"))
    boards = [b for b in data.get("boards", []) if b["state"] == "applied"]
    if not boards or not data.get("_undo"):
        raise ServiceError("conflict", T("s_chat_undone"))
    kept = dc.undo(ctx, root, dashboard, data["_undo"], data["text"])
    for b in boards:
        b["state"] = "undone"
    if kept:
        boards[-1]["kept"] = kept
    write_json_atomic(path, data)
    return next(x for x in load_turns(root, dc.key_of(dashboard)) if x["id"] == turn_id)


# --- решения человека по правкам --------------------------------------------------------------------------------------------


def decide_edit(ctx: Context, root: Path, analysis: str, edit_id: str, accept: bool) -> dict[str, Any]:
    found = None
    for tdata in load_turns(root, analysis):
        for e in tdata["edits"]:
            if e["id"] == edit_id:
                found = (tdata, e)
    if found is None:
        raise ServiceError("not_found", T("s_agent_svc_022"))
    tdata, e = found
    if e["status"] != "proposed":
        raise ServiceError("conflict", T("s_agent_svc_023"))
    if accept:
        draft = {k: v for k, v in e["after"].items() if v is not None}
        doc, _ = an.apply_draft(ctx, root, analysis, draft, "user")
        ctx.emit({"type": "project.changed", "project": str(root)})
    e["status"] = "accepted" if accept else "rejected"
    live = active(ctx).get(tdata["id"])
    if live is not None:
        for le in live.edits:
            if le["id"] == edit_id:
                le["status"] = e["status"]
        save_turn(live)
    else:
        write_json_atomic(turns_dir(root, analysis) / f"{tdata['id']}.json", tdata)
    return an.analysis_view(ctx, root, an.load(root, analysis))
