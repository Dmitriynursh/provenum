"""Проекты: создание, открытие, список, доверие, образ проекта для окна."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from analyst.service import yamlio
from analyst.service.errors import ServiceError
from analyst.service.files import ProjectFiles, write_json_atomic
from analyst.service.rpc import Context
from analyst.service.trust import TrustStore
from analyst.service.util import folder_name, now
from analyst.service import i18n
from analyst.service.i18n import T
from analyst.text.templates import PROJECT_NOTES

VERSION = "0.4.1"
FORMAT = 1
PROJECT_ORDER = ("format", "id", "name", "timezone", "demo", "sources", "limits")
DEFAULT_LIMITS = {"query_seconds": 60, "rows": 1_000_000, "turn_money": "0.5", "month_money": "20"}


def trust_store(ctx: Context) -> TrustStore:
    return ctx.services.setdefault("trust", TrustStore(ctx.paths))


def norm(path: str | Path) -> Path:
    return Path(os.path.abspath(str(path)))


def files_of(root: Path) -> ProjectFiles:
    return ProjectFiles(root)


def load_doc(root: Path) -> dict[str, Any]:
    text = files_of(root).read("project.yaml")
    if text is None:
        raise ServiceError("not_found", T("s_projects_001"), T("s_projects_002"))
    try:
        doc = yamlio.load(text)
    except Exception:  # noqa: BLE001 - YAML не разобрался
        raise ServiceError("bad_request", T("s_projects_003"), T("s_projects_004")) from None
    if not isinstance(doc, dict):
        raise ServiceError("bad_request", T("s_projects_005"))
    if int(doc.get("format", 1)) > FORMAT:
        raise ServiceError("format_newer", T("s_projects_006"), T("s_projects_007"))
    doc.setdefault("sources", [])
    doc.setdefault("limits", dict(DEFAULT_LIMITS))
    doc.setdefault("timezone", "UTC")
    doc.setdefault("id", uuid.uuid4().hex[:12])
    return doc


def dump_doc(doc: dict[str, Any]) -> str:
    return yamlio.dump(yamlio.ordered({**doc, "format": FORMAT}, PROJECT_ORDER))


def save_doc(ctx: Context, root: Path, doc: dict[str, Any], label: str) -> None:
    was = trust_store(ctx).is_trusted(root)
    files_of(root).apply({"project.yaml": dump_doc(doc)}, label, now())
    trust_store(ctx).refresh_if(root, was)


# --- список проектов -------------------------------------------------------------------------------------


def _read_list(ctx: Context) -> list[dict[str, Any]]:
    if ctx.paths.projects.is_file():
        try:
            return json.loads(ctx.paths.projects.read_text(encoding="utf-8"))
        except ValueError:
            return []
    return []


def remember(ctx: Context, root: Path, name: str, opened: bool) -> None:
    items = [i for i in _read_list(ctx) if os.path.normcase(i["path"]) != os.path.normcase(str(root))]
    prev = next((i for i in _read_list(ctx) if os.path.normcase(i["path"]) == os.path.normcase(str(root))), None)
    items.insert(0, {"path": str(root), "name": name, "openedAt": now() if opened else (prev or {}).get("openedAt")})
    write_json_atomic(ctx.paths.projects, items)


def forget(ctx: Context, root: Path) -> None:
    items = [i for i in _read_list(ctx) if os.path.normcase(i["path"]) != os.path.normcase(str(root))]
    write_json_atomic(ctx.paths.projects, items)
    trust_store(ctx).forget(root)


def cards(ctx: Context) -> list[dict[str, Any]]:
    out = []
    for item in _read_list(ctx):
        root = Path(item["path"])
        kind, demo, name = "empty", False, item.get("name", root.name)
        missing = not (root / "project.yaml").is_file()
        if not missing:
            try:
                doc = load_doc(root)
                types = {s.get("type") for s in doc["sources"]}
                kind = "empty" if not types else ("mixed" if len(types) > 1 else ("database" if "postgres" in types else "files"))
                demo, name = bool(doc.get("demo")), doc.get("name", name)
            except ServiceError:
                missing = False
        out.append({"path": item["path"], "name": name, "kind": kind, "openedAt": item.get("openedAt"), "missing": missing, "demo": demo})
    return out


# --- создание и открытие ---------------------------------------------------------------------------------


def check_timezone(name: str) -> str:
    from analyst.service.util import known_timezone

    if not known_timezone(name):
        raise ServiceError("bad_request", T("s_projects_008", p1=name[:40]), T("s_projects_009"))
    return name


def create(ctx: Context, name: str, parent: str | None, timezone: str, *, demo: bool = False) -> Path:
    timezone = check_timezone(timezone)
    name = name.strip()
    if not name or len(name) > 100:
        raise ServiceError("bad_request", T("s_projects_010"))
    base = norm(parent) if parent else ctx.paths.documents
    root = base / folder_name(name)
    if root.exists() and any(root.iterdir()):
        raise ServiceError("exists", T("s_projects_011"), T("s_projects_012"))
    for sub in ("knowledge", "analyses", "dashboards", "sources", "checks", ".local"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    doc: dict[str, Any] = {
        "format": FORMAT, "id": uuid.uuid4().hex[:12], "name": name,
        "timezone": timezone,
    }
    if demo:
        doc["demo"] = True
    doc.update({"sources": [], "limits": dict(DEFAULT_LIMITS)})
    from analyst.service.files import write_atomic

    write_atomic(root / "project.yaml", dump_doc(doc))
    write_atomic(root / "PROJECT.md", PROJECT_NOTES.get(i18n.lang(), PROJECT_NOTES["ru"]))
    write_atomic(root / ".gitignore", ".local/\n")
    trust_store(ctx).trust(root)  # проект создала сама программа
    remember(ctx, root, name, opened=True)
    return root


def open_project(ctx: Context, path: str) -> Path:
    root = norm(path)
    if not root.is_dir():
        raise ServiceError("not_found", T("s_projects_013"), T("s_projects_014"))
    doc = load_doc(root)
    files_of(root).recover()
    (root / ".local").mkdir(exist_ok=True)
    remember(ctx, root, str(doc.get("name", root.name)), opened=True)
    return root


def require_trusted(ctx: Context, root: Path) -> None:
    if not trust_store(ctx).is_trusted(root):
        raise ServiceError(
            "not_trusted", T("s_projects_015"),
            T("s_projects_016"),
        )
