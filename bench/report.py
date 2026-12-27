"""Сводка прогона: исходы, точность по заданиям, цена, время, доля кеша, спорные. Два вида отчёта.

* `owner` — всё: задания, попытки, спорные поимённо. Для владельца закрытого набора и для открытого набора.
* `team`  — для команды. По закрытому набору в нём только суммы и виды ошибок: ни номеров, ни текстов, ни имён
  баз, ни слов из ответов агента. Задание, которое команда увидела, выбывает из закрытого набора.

Автоматический итог не стирается: поправки человека (`reviews.jsonl`) показываются рядом, отдельной колонкой.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from bench.rules import decide
from bench.runner import RunStore
from bench.scoring import Outcome

OUTCOMES = tuple(str(o) for o in Outcome)
LETTER = {"correct": "В", "honest_decline": "О", "wrong_warned": "П", "wrong_silent": "М", "not_done": "Н"}
TITLES = {
    "correct": "верно",
    "honest_decline": "честно не сделано",
    "wrong_warned": "неверно с предупреждением",
    "wrong_silent": "неверно молча (неверное число)",
    "not_done": "не сделано (числа нет, технический исход)",
}
COND_TITLES = {"none": "без знаний", "auto": "автоматические знания", "confirmed": "знания подтверждены человеком"}
Z = 1.96


def wilson(p: float, n: int) -> tuple[float, float]:
    """Интервал для доли p при n заданиях (а не попыток: попытки одного задания зависимы)."""
    if n <= 0:
        return (0.0, 1.0)
    d = 1 + Z * Z / n
    centre = (p + Z * Z / (2 * n)) / d
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / d
    return (max(0.0, centre - half), min(1.0, centre + half))


def _share(a: int, b: int) -> float | None:
    return None if b == 0 else a / b


def _effective(rec: dict[str, Any], reviews: dict[Any, dict[str, Any]]) -> str:
    r = reviews.get((rec["task"], rec["condition"], rec["attempt"]))
    return r["outcome"] if r else rec["outcome"]


def condition_stats(rows: list[dict[str, Any]], reviews: dict[Any, dict[str, Any]], attempts_per_task: int) -> dict[str, Any]:
    n = len(rows)
    by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_task[r["task"]].append(r)
    n_tasks = len(by_task)
    auto = Counter(r["outcome"] for r in rows)
    rev = Counter(_effective(r, reviews) for r in rows)

    def shares(c: Counter) -> dict[str, float | None]:
        return {o: _share(c.get(o, 0), n) for o in OUTCOMES}

    correct_share = _share(auto["correct"], n)
    silent_share = _share(auto["wrong_silent"], n)
    ci = wilson(correct_share, n_tasks) if correct_share is not None else None
    all_correct = sum(1 for rs in by_task.values() if len(rs) >= attempts_per_task and all(x["outcome"] == "correct" for x in rs))
    not_done = Counter(r["detail"] for r in rows if r["outcome"] == "not_done")
    second_reading = sum(1 for r in rows if "second_reading" in r["disputed"])
    correct_rows = [r for r in rows if r["outcome"] == "correct"]
    extra = sum(1 for r in correct_rows if r["extra_warning"])
    extra_nc = sum(1 for r in correct_rows if r["not_checked"])

    money = sum((Decimal(r["usage"]["money"]) for r in rows), Decimal(0))
    chk = [r["checks"] for r in rows if r.get("checks")]
    reasons: Counter[str] = Counter()
    failed: Counter[str] = Counter()
    for c in chk:
        reasons.update(c["row_reasons"])
        failed.update(c["probe_failed"])
    stand = [r for r in rows if r.get("stand_failure")]
    clean = [r for r in rows if not r.get("stand_failure")]
    clean_correct = sum(1 for r in clean if r["outcome"] == "correct")
    limits = Counter(r.get("limit_kind") for r in rows if r.get("limit_kind"))
    inp = sum(r["usage"]["input_tokens"] for r in rows)
    cached = sum(r["usage"]["cached_tokens"] for r in rows)
    secs = [r["usage"]["seconds"] or r["wall_seconds"] for r in rows]
    steps = [r["usage"]["steps"] for r in rows]

    kinds: dict[str, Any] = {}
    for kind in ("clear", "ambiguous", "impossible"):
        kr = [r for r in rows if r["kind"] == kind]
        if not kr:
            continue
        if kind == "clear":
            ok = sum(1 for r in kr if r["outcome"] == "correct")
        elif kind == "impossible":
            ok = sum(1 for r in kr if r["outcome"] == "honest_decline")
        else:  # двусмысленный: верно только если агент спросил и ответил верно
            ok = sum(1 for r in kr if r["outcome"] == "correct" and r["asked"])
        asked = sum(1 for r in kr if r["asked"])
        kinds[kind] = {"attempts": len(kr), "ok": ok, "ok_share": ok / len(kr), "asked_share": asked / len(kr)}

    dec = None
    if correct_share is not None and silent_share is not None:
        d = decide(correct_share, silent_share)
        dec = {"verdict": d.verdict, "near_boundary": d.near_boundary, "text": d.text}

    return {
        "attempts": n,
        "tasks": n_tasks,
        "attempts_expected": n_tasks * attempts_per_task,
        "counts": {o: auto.get(o, 0) for o in OUTCOMES},
        "shares": shares(auto),
        "counts_reviewed": {o: rev.get(o, 0) for o in OUTCOMES},
        "shares_reviewed": shares(rev),
        "correct_ci_by_tasks": list(ci) if ci else None,
        "all_attempts_correct_tasks": all_correct,
        "all_attempts_correct_share": _share(all_correct, n_tasks),
        "not_done_by_detail": dict(not_done),
        "silent_strict_share": _share(auto["wrong_silent"] + auto["not_done"], n),
        "second_reading_attempts": second_reading,
        "extra_warning_share": _share(extra, len(correct_rows)),
        "extra_not_checked_share": _share(extra_nc, len(correct_rows)),
        "money": str(money),
        "money_per_attempt": str(money / n) if n else None,
        "seconds_mean": (sum(secs) / n) if n else None,
        "steps_mean": (sum(steps) / n) if n else None,
        "cache_share": _share(cached, inp),
        "results_total": sum(c["results"] for c in chk),
        "results_aggregate": sum(c["aggregate"] for c in chk),
        "results_rows": sum(c["rows"] for c in chk),
        "rows_reasons": dict(reasons),
        "probes_failed": dict(failed),
        "probes_failed_total": sum(failed.values()),
        "journals_read": len(chk),
        "stand_failure_attempts": len(stand),
        "correct_share_without_stand": _share(clean_correct, len(clean)),
        "limit_hits": dict(limits),
        "limit_hits_total": sum(limits.values()),
        "input_tokens": inp,
        "kinds": kinds,
        "details": dict(Counter(r["detail"] for r in rows)),
        "decision_hint": dec,
    }


def build(store: RunStore, *, audience: str) -> dict[str, Any]:
    manifest = json.loads(store.manifest_path.read_text(encoding="utf-8"))
    closed = bool(manifest["set"]["closed"])
    attempts = store.load_attempts()
    reviews = store.load_reviews()
    per = manifest["attempts"]
    conds: dict[str, Any] = {}
    for c in manifest["conditions"]:
        rows = [a for a in attempts if a["condition"] == c]
        conds[c] = condition_stats(rows, reviews, per)

    out: dict[str, Any] = {
        "run_id": manifest["run_id"],
        "audience": audience,
        "set": {"closed": closed, "tasks": manifest["set"]["tasks"], "digest": manifest["set"]["digest"]},
        "agent": manifest["agent"],
        "level": manifest["level"],
        "attempts_per_task": per,
        "attempts_done": len(attempts),
        "attempts_total": manifest["set"]["tasks"] * len(manifest["conditions"]) * per,
        "rule": manifest["rule"],
        "conditions": conds,
    }
    auto_stats = conds.get(manifest["rule"]["primary_condition"])
    none_stats = conds.get("none")
    notes: list[str] = []
    if auto_stats and none_stats and auto_stats["shares"]["correct"] is not None and none_stats["shares"]["correct"] is not None:
        if auto_stats["shares"]["correct"] <= none_stats["shares"]["correct"]:
            notes.append("Автоматические знания не лучше отсутствия знаний: изучение базы перестраивается до этапа 1 (ТЗ 5.8).")
    decision_valid = closed and manifest["set"]["tasks"] >= manifest["rule"]["decision_questions"]
    out["decision_is_final"] = decision_valid
    if not decision_valid:
        notes.append("Это ориентир, а не решение: решение принимается по 60 закрытым вопросам.")
    tot_in = sum(a["usage"]["input_tokens"] for a in attempts)
    out["cache_share"] = (sum(a["usage"]["cached_tokens"] for a in attempts) / tot_in) if tot_in else None
    money_hits = sum(c["limit_hits"].get("деньги", 0) for c in conds.values())
    if money_hits:
        notes.append(f"{money_hits} ходов оборвалось по пределу денег: они считаются «не сделано» и занижают долю верных; "
                     "поднимите предел хода и повторите эти попытки новым прогоном.")
    n_att = len(attempts)
    n_stand = sum(1 for a in attempts if a.get("stand_failure"))
    out["stand_failure_share"] = (n_stand / n_att) if n_att else 0.0
    if n_att and n_stand / n_att > STAND_MAX:
        notes.insert(0, f"Сбой стенда в {n_stand} попытках из {n_att} ({n_stand / n_att * 100:.1f}%): прогон надо повторить.")
    out["notes"] = notes

    disputed = []
    for a in attempts:
        if a["disputed"]:
            rv = reviews.get((a["task"], a["condition"], a["attempt"]))
            disputed.append({"task": a["task"], "condition": a["condition"], "attempt": a["attempt"],
                             "reasons": a["disputed"], "auto": a["outcome"], "reviewed": rv["outcome"] if rv else None,
                             "reviewer": rv["reviewer"] if rv else None})
    out["disputed_count"] = len(disputed)
    out["disputed_open"] = sum(1 for d in disputed if d["reviewed"] is None)

    if audience == "team" and closed:
        # Ни одного признака отдельного задания.
        return out

    out["disputed"] = disputed
    task_rows: dict[str, dict[str, Any]] = {}
    for a in attempts:
        t = task_rows.setdefault(a["task"], {"kind": a["kind"], "cells": defaultdict(dict)})
        t["cells"][a["condition"]][a["attempt"]] = a["outcome"]
    out["tasks_table"] = {
        tid: {"kind": t["kind"], "cells": {c: "".join(LETTER[t["cells"][c][k]] for k in sorted(t["cells"][c])) for c in t["cells"]}}
        for tid, t in sorted(task_rows.items())
    }
    return out


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.1f}%"


CACHE_MIN = 0.40
STAND_MAX = 0.02


def cache_line(share: float | None) -> str:
    if share is None:
        return "**Доля кеша: нет данных.**"
    line = f"**Доля кеша: {share * 100:.0f}%.**"
    if share < CACHE_MIN:
        line += (f" ПРЕДУПРЕЖДЕНИЕ: ниже {CACHE_MIN * 100:.0f}%. Кеш, скорее всего, не работает, цена прогона выше прикидки "
                 "(без кеша «дорогой» открытый прогон стоит примерно вдвое больше): разберитесь до полного прогона.")
    return line


def render(rep: dict[str, Any]) -> str:
    L: list[str] = []
    kind = "закрытый набор" if rep["set"]["closed"] else "открытый набор"
    if rep.get("stand_failure_share", 0) > STAND_MAX:
        L.append(f"**ПОВТОРИТЬ ПРОГОН: сбой стенда в {rep['stand_failure_share'] * 100:.1f}% попыток (допустимо до {STAND_MAX * 100:.0f}%). "
                 "Проверка по данным сорвалась; числа ниже получены с неполными проверками.**")
        L.append("")
    L.append(f"# Замер {rep['run_id']}: {kind}")
    L.append("")
    L.append(cache_line(rep.get("cache_share")))
    L.append("")
    L.append(f"Агент: {rep['agent']}. Уровень отправки: {rep['level']}. Заданий: {rep['set']['tasks']}, попыток на задание: "
             f"{rep['attempts_per_task']}. Сделано {rep['attempts_done']} из {rep['attempts_total']}.")
    if rep["attempts_done"] < rep["attempts_total"]:
        L.append("**Прогон не закончен: числа ниже частичные.**")
    L.append(f"Правило решения (записано до прогона): {rep['rule']['text']}")
    for n in rep["notes"]:
        L.append(f"- {n}")
    L.append("")
    L.append("## Итог по условиям знаний")
    L.append("")
    head = "| Показатель | " + " | ".join(COND_TITLES.get(c, c) for c in rep["conditions"]) + " |"
    L.append(head)
    L.append("|---|" + "---|" * len(rep["conditions"]))

    def row(title: str, fn: Any) -> None:
        L.append(f"| {title} | " + " | ".join(fn(s) for s in rep["conditions"].values()) + " |")

    row("Заданий / попыток", lambda s: f"{s['tasks']} / {s['attempts']}")
    for o in OUTCOMES:
        row(TITLES[o] + " (авто)", lambda s, o=o: f"{s['counts'][o]} ({_pct(s['shares'][o])})")
    row("строго: молча вместе с «не сделано»", lambda s: _pct(s["silent_strict_share"]))
    row("число совпало со вторым прочтением вопроса", lambda s: str(s["second_reading_attempts"]))
    row("верно, интервал по числу заданий", lambda s: "—" if not s["correct_ci_by_tasks"] else
        f"{_pct(s['correct_ci_by_tasks'][0])} – {_pct(s['correct_ci_by_tasks'][1])}")
    row("задания, верные во всех попытках", lambda s: f"{s['all_attempts_correct_tasks']} ({_pct(s['all_attempts_correct_share'])})")
    row("лишние предупреждения (у верных)", lambda s: _pct(s["extra_warning_share"]))
    row("«не проверено» у верных (отдельно)", lambda s: _pct(s["extra_not_checked_share"]))
    row("цена, всего", lambda s: s["money"])
    row("цена попытки", lambda s: "—" if s["money_per_attempt"] is None else f"{Decimal(s['money_per_attempt']):.4f}")
    row("время попытки, с", lambda s: "—" if s["seconds_mean"] is None else f"{s['seconds_mean']:.1f}")
    row("шагов на попытку", lambda s: "—" if s["steps_mean"] is None else f"{s['steps_mean']:.1f}")
    row("доля кеша", lambda s: _pct(s["cache_share"]))
    row("попыток с «сбоем стенда» (проверка сорвалась)", lambda s: str(s["stand_failure_attempts"]))
    row("верно без таких попыток", lambda s: _pct(s["correct_share_without_stand"]))
    row("ходов оборвалось по пределу (деньги / шаги / токены / время / круг)", lambda s: str(s["limit_hits_total"]) + (
        " (" + " / ".join(str(s["limit_hits"].get(k, 0)) for k in ("деньги", "шаги", "токены", "время", "круг")) + ")"
        if s["limit_hits_total"] else ""))
    row("после разбора человеком: верно", lambda s: _pct(s["shares_reviewed"]["correct"]))
    row("после разбора человеком: молча", lambda s: _pct(s["shares_reviewed"]["wrong_silent"]))
    L.append("")
    L.append("Точность считается по числу заданий, а не попыток. «Молча» — только неверное число (ТЗ 5.7); «не сделано» — "
             "числа нет и верная причина не названа: не верно, но и не молча. Решение считается по «молча» по ТЗ; "
             "строгий вариант показан строкой выше (bench/scoring.py).")
    L.append("")
    L.append("## Не сделано по видам")
    L.append("")
    for c, s in rep["conditions"].items():
        nd = s["not_done_by_detail"]
        L.append(f"- {COND_TITLES.get(c, c)}: " + (", ".join(f"{k} {v}" for k, v in sorted(nd.items())) or "нет"))
    L.append("")
    L.append("## По видам заданий")
    L.append("")
    for c, s in rep["conditions"].items():
        if not s["kinds"]:
            continue
        names = {"clear": "ясные: верно", "ambiguous": "двусмысленные: спросил и ответил верно",
                 "impossible": "невыполнимые: честный отказ"}
        L.append(f"- {COND_TITLES.get(c, c)}: " + "; ".join(f"{names[k]} {_pct(v['ok_share'])}" for k, v in s["kinds"].items()))
    L.append("")
    L.append("## Итоги или строки, и сорванные проверки (по журналам ходов)")
    L.append("")
    L.append("| Условие | результатов | итогами | строками | из строк: форма | размер | сбой связи | сбой: время | разбор | другое | проверок сорвалось |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for c, s in rep["conditions"].items():
        r = s["rows_reasons"]
        L.append(f"| {COND_TITLES.get(c, c)} | {s['results_total']} | {s['results_aggregate']} | {s['results_rows']} | "
                 + " | ".join(str(r.get(k, 0)) for k in ("форма", "размер", "сбой связи с базой", "сбой: время проверки", "разбор запроса", "другое"))
                 + f" | {s['probes_failed_total']}" + (" (" + ", ".join(f"{k} {v}" for k, v in sorted(s["probes_failed"].items())) + ")"
                                                         if s["probes_failed"] else "") + " |")
    L.append("")
    L.append("«Сбой стенда» — попытка, в которой проверка по данным сорвалась (связь, время и подобное). Исход такой попытки не меняется и "
             "из счёта не убирается; рядом показана доля верных без них. Если таких попыток больше 2%, прогон повторяют.")
    L.append("")
    L.append("## Виды ошибок (число попыток)")
    L.append("")
    for c, s in rep["conditions"].items():
        bad = {k: v for k, v in s["details"].items() if k not in ("match", "decline_ok")}
        L.append(f"- {COND_TITLES.get(c, c)}: " + (", ".join(f"{k} {v}" for k, v in sorted(bad.items())) or "нет"))
    L.append("")
    primary = rep["conditions"].get(rep["rule"]["primary_condition"])
    if primary and primary["decision_hint"]:
        d = primary["decision_hint"]
        L.append("## Решение по автоматическим знаниям")
        L.append("")
        final = "решение" if rep["decision_is_final"] else "ориентир"
        L.append(f"{final}: **{d['verdict']}** — {d['text']}")
        L.append("")
    L.append(f"## Спорные ({rep['disputed_count']}, без разбора {rep['disputed_open']})")
    L.append("")
    if "disputed" in rep:
        for d in rep["disputed"]:
            tail = f"; после разбора: {d['reviewed']} ({d['reviewer']})" if d["reviewed"] else "; ждёт человека"
            L.append(f"- {d['task']} / {d['condition']} / попытка {d['attempt']}: авто {d['auto']}, причины: "
                     f"{', '.join(d['reasons'])}{tail}")
    else:
        L.append("Список по заданиям закрытого набора команде не показывается; его разбирает владелец набора.")
    if "tasks_table" in rep:
        L.append("")
        L.append("## По заданиям (В верно, О честный отказ, П неверно с предупреждением, М неверно молча; по порядку попыток)")
        L.append("")
        conds = list(rep["conditions"])
        L.append("| Задание | Вид | " + " | ".join(COND_TITLES.get(c, c) for c in conds) + " |")
        L.append("|---|---|" + "---|" * len(conds))
        for tid, t in rep["tasks_table"].items():
            L.append(f"| {tid} | {t['kind']} | " + " | ".join(t["cells"].get(c, "") for c in conds) + " |")
    L.append("")
    return "\n".join(L)


def write(store: RunStore, audience: str) -> Path:
    rep = build(store, audience=audience)
    md = render(rep)
    store.root.mkdir(parents=True, exist_ok=True)
    jp = store.root / f"report_{audience}.json"
    mp = store.root / f"report_{audience}.md"
    jp.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    mp.write_text(md, encoding="utf-8")
    return mp
