"""Прогон проверок (`SqlChecker`) на эталонных запросах набора и на запросах каждой заложенной ловушки.

Эталонный запрос верен: любое предупреждение или запрет — ложное срабатывание. Запрос ловушки неверен: предупреждение или запрет —
«поймано»; если у ловушки задана проверка, которая должна была её заметить, отдельно считается «поймана нужной проверкой».
Запрос, который защита не пропустила (или который не выполнился), в счёт не входит и перечисляется отдельно.

`python -m bench check-queries --set <папка набора>`; результат — таблица и подробности в `<projects>/query_checks.json`.
Содержимое набора проверкам и ядру не показывают: запуск ничего не пишет им и не меняет их код.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from pathlib import Path
from typing import Any

from analyst.checks import SqlChecker
from analyst.contracts import AnalystError, Author, CheckRequest, CheckState, Limits, Query
from analyst.guard import SqlGuard
from analyst.knowledge.learn import open_knowledge
from analyst.sources import PostgresConfig, PostgresExecutor
from bench.config import load_server_info
from bench.taskset import TaskSet

FIRE = (CheckState.WARNING, CheckState.BLOCKED)


async def _one(ex: PostgresExecutor, knowledge: Any, sql: str, source: str) -> dict[str, Any]:
    q = Query(sql, source, Author.AGENT)
    try:
        res = await ex.run(q, Limits(seconds=60))
    except AnalystError as exc:
        return {"status": "not_run", "why": f"{exc.code.value}: {exc.message[:120]}"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "not_run", "why": type(exc).__name__}
    try:
        findings = await SqlChecker(SqlGuard()).check(CheckRequest(q, knowledge, res, ex))
    except Exception as exc:  # noqa: BLE001
        return {"status": "checker_failed", "why": type(exc).__name__}
    fired = sorted({f.id for f in findings if f.result in FIRE})
    states = {f.id: f.result.value for f in findings if f.result is not CheckState.CLEAN}
    messages = {f.id: f.message[:300] for f in findings if f.result in FIRE}
    probe_failed = sorted({t for f in findings for t in (f.evidence.get("probe_failed") or ())})
    return {"status": "ok", "fired": fired, "states": states, "messages": messages, "probe_failed": probe_failed}


async def run_source(ts: TaskSet, source: str, answers: dict[str, dict[str, Any]], projects: Path) -> list[dict[str, Any]]:
    info = load_server_info()
    assert info is not None
    r = info.reader
    cfg = PostgresConfig(info.host, info.port, source, r.user, r.password, ssl="disable", timezone="UTC")
    proj = projects / source
    ex = PostgresExecutor(cfg, source, proj / "results_checks", SqlGuard())
    knowledge = open_knowledge(proj, "auto")
    out = []
    for tid, a in answers.items():
        if a["source"] != source or not a.get("sql"):
            continue
        ref = await _one(ex, knowledge, a["sql"], source)
        out.append({"task": tid, "kind": "reference", "cause": None, "expected_checks": [], **ref})
        for v in a["wrong_variants"]:
            res = await _one(ex, knowledge, v["sql"], source)
            out.append({"task": tid, "kind": "variant", "cause": v["cause"], "expected_checks": v["checks"],
                        "reading": v.get("reading", False), **res})
    return out


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ref = [r for r in rows if r["kind"] == "reference"]
    var = [r for r in rows if r["kind"] == "variant"]
    ref_ok = [r for r in ref if r["status"] == "ok"]
    var_ok = [r for r in var if r["status"] == "ok"]
    expecting = [r for r in var_ok if r["expected_checks"]]
    ref_fired = {r["task"]: set(r["fired"]) for r in ref_ok}
    beyond = [r for r in var_ok if set(r["fired"]) - ref_fired.get(r["task"], set())]  # сработало то, чего нет на верном запросе
    return {
        "reference": {"total": len(ref), "ran": len(ref_ok), "not_run": [(r["task"], r["why"]) for r in ref if r["status"] != "ok"],
                      "false_alarms": [(r["task"], r["fired"]) for r in ref_ok if r["fired"]],
                      "probe_failed": sum(1 for r in ref_ok if r["probe_failed"])},
        "variants": {"total": len(var), "ran": len(var_ok), "not_run": [(r["task"], r["cause"], r["why"]) for r in var if r["status"] != "ok"],
                     "caught_any": sum(1 for r in var_ok if r["fired"]),
                     "caught_beyond_reference": [(r["task"], r["cause"], sorted(set(r["fired"]) - ref_fired.get(r["task"], set()))) for r in beyond],
                     "missed": [(r["task"], r["cause"], r["expected_checks"]) for r in var_ok if not r["fired"]],
                     "with_expected_check": len(expecting),
                     "caught_by_expected": sum(1 for r in expecting if set(r["fired"]) & set(r["expected_checks"])),
                     "missed_expected": [(r["task"], r["cause"], r["expected_checks"], r["fired"]) for r in expecting
                                         if not set(r["fired"]) & set(r["expected_checks"])],
                     "reading_variants_caught": sum(1 for r in var_ok if r.get("reading") and r["fired"]),
                     "fired_by_check": dict(Counter(c for r in var_ok for c in r["fired"])),
                     "probe_failed": sum(1 for r in var_ok if r["probe_failed"])},
    }


def run(ts: TaskSet, projects: Path | None = None) -> dict[str, Any]:
    projects = projects or ts.projects
    assert projects is not None
    answers = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((ts.root / "answers").glob("*.json"))}
    out: dict[str, Any] = {}
    for src in ts.sources():
        rows = asyncio.run(run_source(ts, src, answers, projects))
        out[src] = {"summary": summarize(rows), "rows": rows}
    (projects / "query_checks.json").write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return out


def render(res: dict[str, Any]) -> str:
    L = ["| База | эталонов выполнено | ложных срабатываний | ловушек выполнено | поймано любой проверкой | из них сверх сработавшего на верном запросе | из них с назначенной проверкой: поймано нужной | пропущено |",
         "|---|---|---|---|---|---|---|"]
    for src, d in res.items():
        s = d["summary"]
        v = s["variants"]
        L.append(f"| {src} | {s['reference']['ran']} из {s['reference']['total']} | {len(s['reference']['false_alarms'])} | "
                 f"{v['ran']} из {v['total']} | {v['caught_any']} | {len(v['caught_beyond_reference'])} | {v['caught_by_expected']} из {v['with_expected_check']} | {len(v['missed'])} |")
    return "\n".join(L)
