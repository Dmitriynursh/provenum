"""Программа замера: 3 условия знаний x N попыток x задания. Прерванный прогон продолжается с места остановки.

Папка прогона `.local/bench/runs/<run_id>/` (в своей копии репозитория):
    manifest.json    что запускали: набор (отпечаток), агент, условия, попытки, уровень, правило решения
    attempts.jsonl   по строке на законченную попытку; дописывается и сбрасывается на диск сразу
    reviews.jsonl    поправки человека; автоматический итог не стирается

Порядок обхода: попытка -> условие -> задание. Остановка в любой момент оставляет баланс по заданиям.
Продолжение пропускает уже записанные (задание, условие, попытка); оборванная последняя строка отбрасывается.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from analyst.contracts import (
    AgentRunner,
    KnowledgeMode,
    SendLevel,
    TurnLimits,
    TurnResult,
)
from bench.human import RecordedHuman
from bench.journal_stats import summarize_journal
from bench.prepare import knowledge_state
from bench.rules import RULE
from bench.scoring import AttemptScore, score_attempt
from bench.taskset import Task, TaskSet

CONDITIONS = (KnowledgeMode.NONE, KnowledgeMode.AUTO, KnowledgeMode.CONFIRMED)
Key = tuple[str, str, int]  # (задание, условие, попытка)


def ser(v: Any) -> Any:
    if isinstance(v, Decimal):
        return {"decimal": str(v)}
    if isinstance(v, datetime):
        return {"datetime": v.isoformat()}
    if isinstance(v, date):
        return {"date": v.isoformat()}
    if isinstance(v, bytes):
        return {"bytes": len(v)}
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return {"repr": repr(v)[:200]}


_URL = re.compile(r"\w+://[^\s@]*@[^\s]+")


def scrub(text: str, limit: int = 300) -> str:
    """В сообщении об ошибке не должно остаться адреса с паролем."""
    return _URL.sub("<url>", text)[:limit]


def limit_kind(status: str | None, reason: str) -> str | None:
    """Чем оборван ход: деньги, шаги, токены, время, круг (одинаковые вызовы). None — ход не оборван пределом."""
    if status != "limit":
        return None
    for key, name in (("деньги", "деньги"), ("шаги", "шаги"), ("токены", "токены"), ("время", "время"), ("кругу", "круг")):
        if key in reason:
            return name
    return "другое"


def answer_record(turn: TurnResult) -> dict[str, Any] | None:
    a = turn.answer
    if a is None:
        return None
    return {
        "text": [b.text for b in a.blocks],
        "assumptions": list(a.assumptions),
        "not_done": list(a.not_done),
        "values": [
            {
                "ref": {"result": v.ref.result, "column": v.ref.column, "key": {k: ser(x) for k, x in v.ref.key.items()}},
                "value": ser(v.value),
                "checks": [{"id": f.id, "result": str(f.result), "message": f.message} for f in v.passport.checks],
            }
            for v in a.values
        ],
    }


@dataclass(frozen=True, slots=True)
class RunConfig:
    run_id: str
    conditions: tuple[KnowledgeMode, ...] = CONDITIONS
    attempts: int = 3
    level: SendLevel = SendLevel.AGGREGATES
    limits: TurnLimits = TurnLimits()
    parallel: int = 1
    agent_label: str = "agent"
    budget: Decimal | None = None  # общий предел денег на прогон; при достижении прогон останавливается сам


class RunMismatch(Exception):
    pass


class RunStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifest_path = root / "manifest.json"
        self.attempts_path = root / "attempts.jsonl"
        self.reviews_path = root / "reviews.jsonl"

    # --- манифест
    def open(self, tasks: TaskSet, cfg: RunConfig) -> dict[str, Any]:
        need = {str(c) for c in cfg.conditions} & {"auto", "confirmed"}
        state = knowledge_state(tasks) if need else None
        wanted = {
            "knowledge": ({s: {k: v for k, v in fp.items() if k in need} for s, fp in state.items()} if state else None),
            "set": {"name": tasks.name, "closed": tasks.closed, "digest": tasks.digest, "tasks": len(tasks.tasks)},
            "agent": cfg.agent_label,
            "conditions": [str(c) for c in cfg.conditions],
            "attempts": cfg.attempts,
            "level": int(cfg.level),
            "today": tasks.today.isoformat() if tasks.today else None,
            "rule": RULE,
            # предел хода меняет результат (оборванный ход — «не сделано»), поэтому с другим пределом продолжать нельзя
            "limits": {"steps": cfg.limits.steps, "tokens": cfg.limits.tokens, "money": str(cfg.limits.money),
                       "seconds": cfg.limits.seconds},
        }
        if self.manifest_path.exists():
            have = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            for k, v in wanted.items():
                if have.get(k) != v:
                    raise RunMismatch(f"Прогон {cfg.run_id} начат с другими условиями ({k}). Продолжать нельзя: начните новый.")
            have["budget"] = str(cfg.budget) if cfg.budget is not None else None  # предел можно поднять при продолжении
            self.manifest_path.write_text(json.dumps(have, ensure_ascii=False, indent=2), encoding="utf-8")
            return have
        self.root.mkdir(parents=True, exist_ok=True)
        prep = tasks.projects / "prepare.json" if tasks.projects else None
        manifest = {"run_id": cfg.run_id, "created_at": datetime.now(UTC).isoformat(), **wanted,
                    "budget": str(cfg.budget) if cfg.budget is not None else None,
                    "knowledge_info": (json.loads(prep.read_text(encoding="utf-8")).get("sources") if prep and prep.exists() and need else None),
                    }
        self.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest

    def check_knowledge(self, tasks: TaskSet) -> None:
        """Знания не должны меняться посреди прогона: сверка с отпечатками из манифеста."""
        have = json.loads(self.manifest_path.read_text(encoding="utf-8")).get("knowledge")
        if have is None:
            return
        now = knowledge_state(tasks) or {}
        for src, fps in have.items():
            for k, v in fps.items():
                if now.get(src, {}).get(k) != v:
                    raise RunMismatch("Знания изменились посреди прогона: продолжать нельзя. Верните прежние или начните новый прогон.")

    def spent(self) -> Decimal:
        return sum((Decimal(r["usage"]["money"]) for r in self.load_attempts()), Decimal(0))

    # --- попытки
    def _repair_tail(self, path: Path) -> None:
        """Оборванная последняя строка (прервали во время записи) отбрасывается."""
        if not path.exists():
            return
        data = path.read_bytes()
        if data and not data.endswith(b"\n"):
            cut = data.rfind(b"\n") + 1
            path.write_bytes(data[:cut])

    def load_attempts(self) -> list[dict[str, Any]]:
        self._repair_tail(self.attempts_path)
        out: list[dict[str, Any]] = []
        if self.attempts_path.exists():
            for line in self.attempts_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    out.append(json.loads(line))
        return out

    def done_keys(self) -> set[Key]:
        return {(r["task"], r["condition"], r["attempt"]) for r in self.load_attempts()}

    def append(self, record: dict[str, Any]) -> None:
        with self.attempts_path.open("ab") as f:
            f.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())

    # --- поправки человека
    def add_review(self, review: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        review = {**review, "at": datetime.now(UTC).isoformat()}
        with self.reviews_path.open("ab") as f:
            f.write((json.dumps(review, ensure_ascii=False) + "\n").encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())

    def load_reviews(self) -> dict[Key, dict[str, Any]]:
        self._repair_tail(self.reviews_path)
        out: dict[Key, dict[str, Any]] = {}
        if self.reviews_path.exists():
            for line in self.reviews_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    r = json.loads(line)
                    out[(r["task"], r["condition"], r["attempt"])] = r  # последняя поправка действует
        return out


async def run_attempt(
    agent: AgentRunner, task: Task, condition: KnowledgeMode, attempt: int, cfg: RunConfig
) -> dict[str, Any]:
    human = RecordedHuman(task)
    t0 = time.monotonic()
    turn: TurnResult | None = None
    failure: str | None = None
    error_text = ""
    try:
        turn = await asyncio.wait_for(
            agent.run(task.text, source=task.source, knowledge=condition, level=cfg.level, human=human, limits=cfg.limits),
            timeout=cfg.limits.seconds + 60,
        )
    except TimeoutError:
        failure, error_text = "limit", "время вышло"
    except Exception as exc:  # сбой агента — это результат попытки, а не конец прогона
        failure, error_text = "error", f"{type(exc).__name__}: {scrub(str(exc))}"
    wall = time.monotonic() - t0
    score: AttemptScore = score_attempt(task, turn, failure=failure)
    usage = turn.usage if turn is not None else None
    checks = summarize_journal(turn.journal) if turn is not None else None
    return {
        "checks": checks,
        "stand_failure": bool(checks and checks["stand_failure"]),
        "task": task.id,
        "condition": str(condition),
        "attempt": attempt,
        "at": datetime.now(UTC).isoformat(),
        "kind": str(task.kind),
        "limit_kind": limit_kind(str(turn.status) if turn is not None else failure, turn.reason if turn is not None else error_text),
        "status": str(turn.status) if turn is not None else failure,
        "reason": scrub(turn.reason, 500) if turn is not None else error_text,
        "outcome": str(score.outcome),
        "detail": str(score.detail),
        "no_number": score.no_number,
        "cause": score.cause,
        "warned_by": list(score.warned_by),
        "marks": list(score.marks),
        "not_checked": list(score.not_checked),
        "extra_warning": score.extra_warning,
        "disputed": list(score.disputed),
        "asked": [
            {"question": e.question, "options": list(e.options), "answer": e.answer, "rules": list(e.rules)} for e in human.exchanges
        ],
        "usage": {
            "steps": usage.steps if usage else 0,
            "input_tokens": usage.input_tokens if usage else 0,
            "cached_tokens": usage.cached_tokens if usage else 0,
            "output_tokens": usage.output_tokens if usage else 0,
            "money": str(usage.money) if usage else "0",
            "seconds": usage.seconds if usage else 0.0,
        },
        "wall_seconds": round(wall, 3),
        "journal": str(turn.journal) if turn is not None else None,
        "answer": answer_record(turn) if turn is not None else None,
    }


async def run_bench(
    tasks: TaskSet,
    agent: AgentRunner,
    store: RunStore,
    cfg: RunConfig,
    *,
    stop_after: int | None = None,
    on_attempt: Callable[[dict[str, Any], int, int], None] | None = None,
) -> dict[str, int]:
    """Выполняет недостающие попытки. `stop_after` — остановиться после стольких НОВЫХ попыток (для проверки продолжения).

    Исключения KeyboardInterrupt и CancelledError не перехватываются: всё, что уже записано, остаётся.
    """
    store.open(tasks, cfg)
    done = store.done_keys()
    plan: list[tuple[Task, KnowledgeMode, int]] = [
        (t, c, n) for n in range(1, cfg.attempts + 1) for c in cfg.conditions for t in tasks.tasks
        if (t.id, str(c), n) not in done
    ]
    total = len(tasks.tasks) * len(cfg.conditions) * cfg.attempts
    already = total - len(plan)
    if stop_after is not None:
        plan = plan[:stop_after]
    sem = asyncio.Semaphore(max(1, cfg.parallel))
    lock = asyncio.Lock()
    finished = 0
    spent = store.spent()
    inflight = 0
    stopped: str | None = None
    cap = cfg.limits.money  # столько может стоить одна попытка, и не больше: пределы хода проверяет код

    async def one(task: Task, cond: KnowledgeMode, n: int) -> None:
        nonlocal finished, spent, inflight, stopped
        async with sem:
            async with lock:
                if stopped:
                    return
                store.check_knowledge(tasks)
                if cfg.budget is not None and spent + (inflight + 1) * cap > cfg.budget:
                    stopped = "budget"  # следующая попытка могла бы выйти за предел
                    return
                inflight += 1
            try:
                rec = await run_attempt(agent, task, cond, n, cfg)
            finally:
                async with lock:
                    inflight -= 1
        async with lock:
            store.append(rec)
            spent += Decimal(rec["usage"]["money"])
            finished += 1
            if on_attempt:
                on_attempt(rec, already + finished, total)

    if cfg.parallel <= 1:
        for item in plan:
            await one(*item)
            if stopped:
                break
    else:
        await asyncio.gather(*(one(*item) for item in plan))
    return {"total": total, "already_done": already, "ran_now": finished, "left": total - already - finished,
            "stopped": stopped, "spent": str(spent)}
