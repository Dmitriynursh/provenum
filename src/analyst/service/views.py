"""Образ проекта для окна (Project из types.ts)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from analyst.service import projects as pj
from analyst.service.rpc import Context


def project_view(ctx: Context, root: Path) -> dict[str, Any]:
    from analyst.service import analyses, knowledge_svc, sources

    doc = pj.load_doc(root)
    files = pj.files_of(root)
    return {
        "path": str(root),
        "name": doc["name"],
        "timezone": doc["timezone"],
        "trusted": pj.trust_store(ctx).is_trusted(root),
        "demo": bool(doc.get("demo")),
        "sources": sources.views(ctx, root, doc),
        "analyses": analyses.cards(ctx, root),
        "dashboards": analyses.dashboard_cards(root),
        "questions": knowledge_svc.question_count(root),
        "notice": __import__("analyst.service.demo_svc", fromlist=["read_notice"]).read_notice(root),
        "canUndo": files.can_undo,
        "canRedo": files.can_redo,
    }
