"""Подготовка знаний для условий «автоматические» и «подтверждено человеком».

`python -m bench prepare [--set папка]`: для каждого источника набора запускает `python -m analyst.knowledge learn`
с папкой `.sql` набора (`<набор>/sql/<источник>`) в `<projects>/<источник>`, затем кладёт файл правок человека
(`<набор>/human/<источник>.toml`) в `<projects>/<источник>/knowledge/human.toml`. Время изучения, число запросов и
отпечатки знаний пишутся в `<projects>/prepare.json`, а в манифест прогона попадают отпечатки: знания изменились
посреди прогона — продолжение отвергается (bench/runner.py).

Отпечатки:
  auto       — auto/*.json и questions.json без отметок времени; файл агента `agent.json` не входит (его дописывает
               сам агент во время хода);
  confirmed  — auto плюс байты human.toml.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from bench.taskset import TaskSet

_VOLATILE = {"checked_at", "at", "seconds", "executed_at", "created_at", "prepared_at"}


def _strip(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _strip(x) for k, x in sorted(v.items()) if k not in _VOLATILE}
    if isinstance(v, list):
        return [_strip(x) for x in v]
    return v


def _hash_json_files(paths: list[Path]) -> hashlib._Hash:
    h = hashlib.sha256()
    for p in paths:
        h.update(p.name.encode())
        h.update(json.dumps(_strip(json.loads(p.read_text(encoding="utf-8"))), ensure_ascii=False, sort_keys=True).encode())
    return h


def fingerprints(project: Path) -> dict[str, str] | None:
    """None — знаний в папке нет (изучение не запускали)."""
    kn = project / "knowledge"
    auto = sorted((kn / "auto").glob("*.json")) if (kn / "auto").is_dir() else []
    if not auto:
        return None
    files = list(auto)
    if (kn / "questions.json").exists():
        files.append(kn / "questions.json")
    h = _hash_json_files(files)
    auto_fp = h.hexdigest()[:16]
    human = kn / "human.toml"
    h.update(human.read_bytes().replace(b"\r\n", b"\n") if human.exists() else b"")
    return {"auto": auto_fp, "confirmed": h.hexdigest()[:16]}


def knowledge_state(ts: TaskSet) -> dict[str, Any] | None:
    """Текущие отпечатки знаний набора по источникам (читаются с диска заново, а не из prepare.json)."""
    if ts.projects is None:
        return None
    out: dict[str, Any] = {}
    for src in ts.sources():
        fp = fingerprints(ts.projects / src)
        if fp is None:
            return None
        out[src] = fp
    return out


def prepare(ts: TaskSet, *, sources: tuple[str, ...] | None = None, timezone: str | None = None) -> dict[str, Any]:
    assert ts.projects is not None
    ts.projects.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    info: dict[str, Any] = {}
    for src in sources or ts.sources():
        proj = ts.projects / src
        cmd = [sys.executable, "-m", "analyst.knowledge", "learn", "--project", str(proj), "--database", src]
        if ts.sql_dir is not None and (ts.sql_dir / src).is_dir():
            cmd += ["--sql-dir", str(ts.sql_dir / src)]
        if timezone:
            cmd += ["--timezone", timezone]
        t0 = time.monotonic()
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        if r.returncode != 0:
            tail = "\n".join((r.stderr or r.stdout).strip().splitlines()[-5:])
            raise RuntimeError(f"изучение {src} не удалось (код {r.returncode}): {tail[:600]}")
        wall = time.monotonic() - t0
        report = json.loads((proj / "knowledge" / "report.json").read_text(encoding="utf-8"))
        human = ts.human_file(src)
        if human is not None:
            (proj / "knowledge" / "human.toml").write_bytes(human.read_bytes())
        fp = fingerprints(proj)
        assert fp is not None
        info[src] = {
            "seconds": report.get("seconds"),
            "wall_seconds": round(wall, 2),
            "queries": report.get("queries"),
            "human_toml": human is not None,
            **{f"{k}_fingerprint": v for k, v in fp.items()},
        }
    (ts.projects / "prepare.json").write_text(json.dumps({"sources": info}, ensure_ascii=False, indent=2), encoding="utf-8")
    return info
