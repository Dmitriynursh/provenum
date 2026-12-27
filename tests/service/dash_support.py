"""Общее для тестов дашборда 0.4.0: проект с базой или файлами, анализ с шагами, дашборд с плитками, пересчёт."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pg_support import pg_cfg, pg_info
from svc_client import Service


def pg_project(svc: Service, tmp_path: Path, tz: str = "Asia/Almaty") -> dict[str, Any]:
    info = pg_info()
    proj = svc.op("project.create", {"name": "Дашборд", "parent": str(tmp_path / "docs"), "timezone": tz})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    return proj


def csv_project(svc: Service, tmp_path: Path, rows: list[str], header: str = "id;region;cust;amount;day", name: str = "Продажи", tz: str = "Asia/Almaty") -> dict[str, Any]:
    """Проект с одним файлом (таблица `prodazhi`): числа целые, чтобы загрузка не задавала вопросов о разделителях."""
    proj = svc.op("project.create", {"name": "Файлы", "parent": str(tmp_path / "docs"), "timezone": tz})
    f = tmp_path / "data.csv"
    f.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    spec = {"path": insp["path"], "name": name, "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"], "answers": {}}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            spec[k] = insp[k]
    svc.op("file.import", {"project": proj["path"], **spec}, timeout=300)
    return proj


def add_steps(svc: Service, proj: dict[str, Any], title: str, steps: list[dict[str, Any]], params: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    a = svc.op("analysis.create", {"project": proj["path"], "title": title})
    if params:
        svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": params})
    for s in steps:
        svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", **s}})
    got = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})
    return a, got["steps"]


def tile(i: int, step: dict[str, Any], aid: str, **extra: Any) -> dict[str, Any]:
    return {"id": f"t{i}", "stepId": step["id"], "analysisId": aid, "title": step["title"],
            "at": {"x": (i % 2) * 6, "y": (i // 2) * 4, "w": 6, "h": 4}, "params": {}, "ignores": [], **extra}


def refresh(svc: Service, proj: dict[str, Any], did: str, live: dict[str, Any] | None = None) -> dict[str, Any]:
    p: dict[str, Any] = {"project": proj["path"], "dashboard": did}
    if live is not None:
        p["live"] = live
    done = svc.job(svc.op("dashboard.refresh", p)["job"], 600)
    assert "error" not in done, done
    q: dict[str, Any] = {"project": proj["path"], "dashboard": did}
    if live is not None:
        q["live"] = live
    return svc.call("dashboard.get", q)


def num(x: Any) -> float:
    return float(x)
