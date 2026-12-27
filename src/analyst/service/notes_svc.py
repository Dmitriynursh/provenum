"""Знания, которые человек пишет сам, заранее или по ходу работы: `knowledge/notes.json`.

Это свободный текст («выручку считаем без возвратов»): его читает модель вместе с указаниями проекта, проверки чисел его не понимают,
поэтому расчёты от него не устаревают. Знание может относиться ко всему проекту, к таблице или к колонке; о скрытой колонке модель не узнаёт.
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service.errors import ServiceError
from analyst.service.i18n import T
from analyst.service.rpc import Context
from analyst.service.util import now

NOTES = "knowledge/notes.json"
MAX_CHARS = 1000  # всё уходит модели с каждым вопросом: длинные тексты стоили бы денег в каждом ходе
MAX_NOTES = 100


def load(root: Path) -> list[dict[str, Any]]:
    text = pj.files_of(root).read(NOTES)
    if not text:
        return []
    try:
        items = json.loads(text)["notes"]
        return [n for n in items if isinstance(n, dict) and isinstance(n.get("id"), str) and isinstance(n.get("text"), str) and n["text"].strip()]
    except (ValueError, KeyError, TypeError):
        raise ServiceError("bad_request", T("s_note_broken"), T("s_note_broken_fix")) from None


def _save(ctx: Context, root: Path, notes: list[dict[str, Any]], label: Any) -> None:
    was = pj.trust_store(ctx).is_trusted(root)
    pj.files_of(root).apply({NOTES: json.dumps({"format": 1, "notes": notes}, ensure_ascii=False, indent=1) + "\n"}, label, now())
    pj.trust_store(ctx).refresh_if(root, was)


def view(doc: dict[str, Any], n: dict[str, Any]) -> dict[str, Any]:
    source = str(n.get("source") or "")
    gone = bool(source) and all(e["id"] != source for e in sv.entries(doc))  # источник удалён: модель такое знание не читает
    return {
        "id": n["id"], "source": source, "table": str(n.get("table") or ""), "kind": "rule", "text": n["text"],
        "status": "confirmed", "basis": str(T("s_note_orphan")) if gone else "", "affectsNumbers": False, "note": True, **({"column": n["column"]} if n.get("column") else {}),
    }


def listing(root: Path, doc: dict[str, Any], search: str | None) -> list[dict[str, Any]]:
    needle = (search or "").strip().lower()
    return [view(doc, n) for n in load(root) if not needle or needle in " ".join(str(n.get(k) or "") for k in ("text", "table", "column")).lower()]


def save(ctx: Context, root: Path, doc: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    text = " ".join(p["text"].split())
    if not text:
        raise ServiceError("bad_request", T("s_note_empty"))
    if len(text) > MAX_CHARS:
        raise ServiceError("too_large", T("s_note_long", n=len(text), limit=MAX_CHARS))
    notes = load(root)
    if p.get("id"):
        note = next((n for n in notes if n["id"] == p["id"]), None)
        if note is None:
            raise ServiceError("not_found", T("s_knowledge_svc_006"))
        note.update(text=text, at=now())
    else:
        if len(notes) >= MAX_NOTES:
            raise ServiceError("too_large", T("s_note_many", limit=MAX_NOTES))
        note = {"id": f"n-{secrets.token_hex(4)}", "text": text, "at": now()}
        if p.get("table"):
            sv.find(doc, p.get("source") or "")  # таблица без источника ни о чём не говорит
            note |= {"source": p["source"], "table": p["table"], **({"column": p["column"]} if p.get("column") else {})}
        notes.append(note)
    _save(ctx, root, notes, T("s_note_saved"))
    return view(doc, note)


def delete(ctx: Context, root: Path, note_id: str) -> None:
    notes = load(root)
    rest = [n for n in notes if n["id"] != note_id]
    if len(rest) == len(notes):
        raise ServiceError("not_found", T("s_knowledge_svc_006"))
    _save(ctx, root, rest, T("s_note_deleted"))


def _bare(name: str) -> str:
    return name.lower().removeprefix("main.")


def for_model(root: Path, doc: dict[str, Any], su: Any) -> list[str]:
    """Строки для модели: общие и те, что относятся к источнику хода; о скрытых колонках нет ни слова."""
    mine = set(su.entry.get("file_ids") or []) | {su.source_id, su.entry["id"]}
    hidden = {_bare(h) for h in su.hidden}
    out = []
    for n in load(root):
        table, column = str(n.get("table") or ""), str(n.get("column") or "")
        if n.get("source") and n["source"] not in mine:  # чужой или удалённый источник: что у него скрыто, уже не узнать
            continue
        if column and _bare(f"{table}.{column}") in hidden:
            continue
        where = f"{table}.{column}" if column else table
        out.append(f"[{where}] {n['text']}" if where else n["text"])
    return out
