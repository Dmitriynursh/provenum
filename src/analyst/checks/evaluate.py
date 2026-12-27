"""Измерение проверок на примерах, записанных данными.

Запуск:  uv run python -m analyst.checks.evaluate [--cases ПАПКА] [--verbose]

Печатает по каждой проверке: долю найденного среди примеров «должна сработать» и долю
сработавшего зря среди примеров «должна промолчать». Это доли на СОБСТВЕННЫХ примерах
автора проверок, а не настоящая точность: примеры не взяты из чужих запросов и не
слепые. Настоящую долю даст только прогон на открытом наборе замеров.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from analyst.checks.checker import ALL_CHECK_IDS, SqlChecker
from analyst.contracts import (
    STAGE0_CHECKS,
    Author,
    CheckRequest,
    CheckState,
    Column,
    DateRange,
    Fact,
    FactKind,
    FactStatus,
    GuardDecision,
    Query,
    Result,
    Table,
    Verdict,
)

DEFAULT_CASES = Path(__file__).resolve().parents[3] / "tests" / "checks" / "cases"
FIRING = (CheckState.WARNING, CheckState.BLOCKED)


class CaseKnowledge:
    """Знания из данных примеров. Без фактов tables() всё равно отдаёт схему."""

    def __init__(self, tables: tuple[Table, ...], facts: tuple[Fact, ...]) -> None:
        self._tables = tables
        self._facts = facts

    def tables(self) -> tuple[Table, ...]:
        return self._tables

    def facts(self, table: str | None = None) -> tuple[Fact, ...]:
        if table is None:
            return self._facts
        return tuple(f for f in self._facts if f.table == table)

    def search(self, text: str, limit: int = 20) -> tuple[Fact | Table, ...]:
        return ()


class CaseGuard:
    def __init__(self, decision: GuardDecision | Exception) -> None:
        self._decision = decision

    def decide(self, query: Query) -> GuardDecision:
        if isinstance(self._decision, Exception):
            raise self._decision
        return self._decision


def load_knowledge(cases_dir: Path) -> dict[str, CaseKnowledge]:
    raw = json.loads((cases_dir / "knowledge.json").read_text(encoding="utf-8"))
    tables = tuple(
        Table(t["name"], tuple(Column(c[0], c[1], nullable=(c[2] if len(c) > 2 else True)) for c in t["columns"])) for t in raw["tables"]
    )
    facts = tuple(
        Fact(
            id=f["id"],
            table=f["table"],
            kind=FactKind(f["kind"]),
            text=f["text"],
            data=f["data"],
            status=FactStatus(f["status"]),
            affects_numbers=f.get("affects_numbers", False),
        )
        for f in raw["facts"]
    )
    sets: dict[str, CaseKnowledge] = {}
    for name, patch in raw["sets"].items():
        if patch.get("no_facts"):
            sets[name] = CaseKnowledge(tables, ())
            continue
        status = patch.get("set_status", {})
        extra = patch.get("set_data", {})
        patched = tuple(
            Fact(
                id=f.id,
                table=f.table,
                kind=f.kind,
                text=f.text,
                data={**f.data, **extra.get(f.id, {})},
                status=FactStatus(status[f.id]) if f.id in status else f.status,
                affects_numbers=f.affects_numbers,
            )
            for f in facts
        )
        sets[name] = CaseKnowledge(tables, patched)
    return sets


def make_result(query: Query, *, truncated: bool = False, column: str = "amount") -> Result:
    return Result(
        ref="r-0001",
        query=query,
        columns=(Column(column, "numeric(18,2)", unit="KZT"),),
        rows=1_000_000 if truncated else 1,
        truncated=truncated,
        executed_at=datetime(2026, 12, 25, 10, 20, tzinfo=UTC),
        duration_ms=5,
        fingerprint="sha256:test",
        path=Path("r-0001.parquet"),
    )


def build_request(case: dict[str, Any], knowledge: CaseKnowledge) -> CheckRequest:
    params: dict[str, Any] = {}
    for key, value in (case.get("params") or {}).items():
        params[key] = DateRange(date.fromisoformat(value[0]), date.fromisoformat(value[1]))
    query = Query(case["sql"], "warehouse", Author.AGENT, params)
    result = make_result(query, truncated=bool(case["truncated"])) if "truncated" in case else None
    return CheckRequest(query, knowledge, result=result)


def build_guard(case: dict[str, Any]) -> CaseGuard | None:
    spec = case.get("guard")
    if spec is None:
        return CaseGuard(GuardDecision(Verdict.ALLOW, "ok"))
    if spec == "missing":
        return None
    if spec == "raises":
        return CaseGuard(RuntimeError("guard unavailable"))
    return CaseGuard(
        GuardDecision(
            Verdict(spec["verdict"]), spec["code"], spec.get("message", ""), spec.get("fix", "")
        )
    )


@dataclass
class Outcome:
    case_id: str
    check: str
    expect: CheckState
    actual: CheckState
    message: str
    why: str
    ms: float

    @property
    def kind(self) -> str:
        if self.expect in FIRING:
            return "fire"
        if self.expect is CheckState.CLEAN:
            return "silent"
        return "honest"

    @property
    def ok(self) -> bool:
        if self.kind == "fire":
            return self.actual in FIRING
        return self.actual is self.expect

    @property
    def exact(self) -> bool:
        return self.actual is self.expect


@dataclass
class Stats:
    check: str
    outcomes: list[Outcome] = field(default_factory=list)

    def of(self, kind: str) -> list[Outcome]:
        return [o for o in self.outcomes if o.kind == kind]

    @property
    def found(self) -> tuple[int, int]:
        fire = self.of("fire")
        return sum(o.ok for o in fire), len(fire)

    @property
    def false_alarms(self) -> tuple[int, int]:
        silent = self.of("silent")
        return sum(o.actual in FIRING for o in silent), len(silent)

    @property
    def silent_not_checked(self) -> int:
        return sum(o.actual is CheckState.NOT_CHECKED for o in self.of("silent"))

    @property
    def honest(self) -> tuple[int, int]:
        honest = self.of("honest")
        return sum(o.ok for o in honest), len(honest)


def load_cases(cases_dir: Path) -> list[tuple[str, list[dict[str, Any]]]]:
    loaded = []
    for path in sorted(cases_dir.glob("ch*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        loaded.append((raw["check"], raw["cases"]))
    return loaded


def run_cases(cases_dir: Path = DEFAULT_CASES) -> dict[str, Stats]:
    knowledge = load_knowledge(cases_dir)
    stats: dict[str, Stats] = {cid: Stats(cid) for cid in ALL_CHECK_IDS}
    for check_id, cases in load_cases(cases_dir):
        for case in cases:
            request = build_request(case, knowledge[case.get("knowledge", "full")])
            checker = SqlChecker(build_guard(case), ids=ALL_CHECK_IDS)
            started = time.perf_counter()
            findings = checker.check_text(request)
            elapsed = (time.perf_counter() - started) * 1000
            by_id = {f.id: f for f in findings}
            if len(findings) != len(ALL_CHECK_IDS) or set(by_id) != set(ALL_CHECK_IDS):
                raise AssertionError(f"{case['id']}: expected exactly {len(ALL_CHECK_IDS)} findings")
            finding = by_id[check_id]
            stats[check_id].outcomes.append(
                Outcome(
                    case["id"],
                    check_id,
                    CheckState(case["expect"]),
                    finding.result,
                    finding.message,
                    case["why"],
                    elapsed,
                )
            )
    return stats


def _pct(part: int, total: int) -> str:
    return "  —  " if total == 0 else f"{100 * part / total:5.1f}%"


def render(stats: dict[str, Stats], verbose: bool = False) -> str:
    lines = [
        "Rates on the checks author's OWN examples; this is not real accuracy.",
        "Target from the spec: found >= 90 %, false alarms <= 5 %.",
        "",
        f"{'check':<9}{'should fire':>12}{'found':>7}{'rate':>8}   "
        f"{'silent':>8}{'false':>7}{'rate':>8}{'unchk.':>8}   {'honest':>9}{'max ms':>9}",
    ]
    for check_id in ALL_CHECK_IDS:
        st = stats[check_id]
        if not st.outcomes:
            continue
        f_ok, f_all = st.found
        s_bad, s_all = st.false_alarms
        h_ok, h_all = st.honest
        slowest = max(o.ms for o in st.outcomes)
        lines.append(
            f"{check_id:<9}{f_all:>12}{f_ok:>7}{_pct(f_ok, f_all):>8}   "
            f"{s_all:>8}{s_bad:>7}{_pct(s_bad, s_all):>8}{st.silent_not_checked:>8}   "
            f"{f'{h_ok}/{h_all}':>9}{slowest:>9.1f}"
        )
    misses = [o for st in stats.values() for o in st.outcomes if not o.ok or (verbose and not o.exact)]
    if misses:
        lines += ["", "Mismatches with expectations:"]
        for o in misses:
            lines.append(f"  {o.case_id}: expected {o.expect.value}, got {o.actual.value}. {o.why}")
            if o.message:
                lines.append(f"      {o.message}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rates of found and false alarms per check")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--verbose", action="store_true", help="also show inexact outcomes")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(render(run_cases(args.cases), args.verbose))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
