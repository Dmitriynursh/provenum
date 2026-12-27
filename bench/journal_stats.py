"""Что видно в журнале хода о проверках и форме результатов: итоги или строки, почему строки, какие проверки сорвались.

Берётся событие журнала `check` (его пишет `src/analyst/agent/runtime.py`):
  shape         "aggregate" или "rows";
  shape_reason  причина «строки»: начинается с тега `[check/connection]`, `[check/timeout]`, `[size]`, `[form]`, `[parse]`;
  findings[].evidence.probe_failed  теги сорванной проверки по данным: connection, timeout, budget, denied, sql, no_probe, internal.

Сбой стенда — это сорванная проверка (probe_failed не пуст или строки из-за сбоя связи/времени проверки). Попытка с таким сбоем
помечается, но исход не меняется и из счёта не убирается (bench/report.py).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

REASON_NAMES = {
    "check/connection": "сбой связи с базой",
    "check/timeout": "сбой: время проверки",
    "size": "размер",
    "form": "форма",
    "parse": "разбор запроса",
}
STAND = ("сбой связи с базой", "сбой: время проверки")
_TAG = re.compile(r"^\s*\[([a-z/_]+)\]")


def reason_kind(reason: str) -> str:
    m = _TAG.match(reason or "")
    if not m:
        return "другое"
    return REASON_NAMES.get(m.group(1), "другое")


def summarize_journal(path: str | Path | None) -> dict[str, Any] | None:
    """None — журнала нет (заглушка, ход не начинался)."""
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    results = aggregate = rows = 0
    reasons: Counter[str] = Counter()
    failed: Counter[str] = Counter()
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("kind") != "check":
            continue
        results += 1
        if r.get("shape") == "aggregate":
            aggregate += 1
        else:
            rows += 1
            reasons[reason_kind(str(r.get("shape_reason") or ""))] += 1
        for f in r.get("findings") or ():
            for tag in (f.get("evidence") or {}).get("probe_failed") or ():
                failed[str(tag)] += 1
    failed_total = sum(failed.values())
    return {
        "results": results, "aggregate": aggregate, "rows": rows, "row_reasons": dict(reasons),
        "probe_failed": dict(failed), "probes_failed_total": failed_total,
        "stand_failure": bool(failed_total or any(reasons.get(k) for k in STAND)),
    }
