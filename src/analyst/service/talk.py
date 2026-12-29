"""Разговор (0.6.0): черновик ответа, пока модель пишет, и память о прошлых вопросах.

Черновик не ответ: проверок ещё не было, поэтому на месте каждого числа, которого не называл человек, стоит пустая ссылка `{{}}`,
окно рисует её серой заглушкой. Память — справка для модели: что уже спрашивали и что ответили. Проверенными эти числа для нового
ответа не считаются, повторить их без нового запроса нельзя.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

BLANK = "{{}}"
MAX_TURNS = 6
WITH_SQL = 2  # запросы только у последних ответов: их обычно и продолжают
MAX_ANSWER, MAX_QUESTION, MAX_SQL = 1500, 600, 1500
_TEXT = re.compile(r'"(?:text|declined)"\s*:\s*"((?:[^"\\]|\\.)*)', re.S)


def _unescape(raw: str) -> str:
    """Строка из недописанного JSON: оборванная на середине `\\u12` в конце отбрасывается."""
    for cut in range(0, 7):
        try:
            return str(json.loads(f'"{raw[: len(raw) - cut]}"', strict=False))
        except ValueError:
            continue
    return ""


def draft_view(raw: str, allowed: Any, *, whole: bool = False) -> str:
    """Текст, который уже можно показать. `allowed` — числа из вопроса и имена таблиц (AllowedNumbers)."""
    from analyst.agent.answer import PLACEHOLDER, find_foreign_numbers

    body = raw.lstrip()
    if body.startswith(("{", "```")):
        text = "\n\n".join(_unescape(m) for m in _TEXT.findall(body))
    else:
        text = body
        if (at := text.find('{"')) >= 0:  # перед ответом модель написала вступление
            text = "\n\n".join([text[:at].rstrip("` \njson"), *(_unescape(m) for m in _TEXT.findall(text[at:]))])
    if not whole:
        text = re.sub(r"\{\{[^{}]*\}?$|\{$|(?<!\w)[\d.,\u00a0 ]*\d[\d.,]*$", "", text)  # ссылка или число ещё не дописаны
    parts = PLACEHOLDER.split(text)[::2]  # имена ссылок человеку ничего не говорят
    out = []
    for part in parts:
        for token in sorted(set(find_foreign_numbers(part, allowed)), key=len, reverse=True):
            part = re.sub(rf"(?<!\w){re.escape(token)}(?!\w)", BLANK, part, flags=re.IGNORECASE)
        # чего правило не узнало, но с цифрами, — тоже закрыто: лучше лишняя заглушка, чем непроверенное число
        left = find_foreign_numbers(part, allowed)
        out.append(re.sub(r"\d[\d\u00a0 .,]*", BLANK, part) if left and any(ch.isdigit() for x in left for ch in x) else part)
    return BLANK.join(out).strip()


def note_view(text: str, allowed: Any) -> str:
    """Что модель сказала между действиями («смотрю таблицу продаж»). Готовый ответ сюда не попадает."""
    text = text.strip()
    return "" if not text or text.startswith(("{", "```")) else draft_view(text, allowed, whole=True)[:600]


def _filled(answer: dict[str, Any]) -> str:
    text = answer.get("text", "")
    for name, r in answer.get("refs", {}).items():
        unit = f" {r['unit']}" if r.get("unit") else ""
        text = re.sub(r"\{\{\s*" + re.escape(name) + r"\s*\}\}", lambda _m, v=f"{r.get('display', '')}{unit}": v, text)
    return text


def _mentions(text: str, names: set[str]) -> bool:
    return bool(names and names & set(re.findall(r"\w+", text.lower())))


def history(folder: Path, turn: str, replaced: str, level: int, hidden: set[str]) -> tuple[list[dict[str, Any]], list[str]]:
    """(записи для модели от старых к новым, вопросы человека).

    Ответ и запрос идут модели, только если она и сейчас вправе такое видеть: их ход шёл на уровне не выше нынешнего и в них нет скрытых колонок.
    """
    rows = []
    for f in folder.glob("*.json") if folder.is_dir() else ():
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data["id"] != turn and data.get("status") not in ("running", "waiting"):
            rows.append(data)
    gone = {r.get("replaces") for r in rows} | {replaced}
    rows = sorted((r for r in rows if r["id"] not in gone), key=lambda r: (r["startedAt"], r.get("_seq", 0), r["id"]))[-MAX_TURNS:]
    out: list[dict[str, Any]] = []
    for i, r in enumerate(rows):
        item: dict[str, Any] = {"question": r["text"][:MAX_QUESTION], "status": r["status"]}
        answer = r.get("answer") or {}
        text = _filled(answer) or (r.get("reason", "") if r["status"] == "declined" else "")
        sql = next((a["detail"] for a in reversed(r.get("activity", [])) if a["kind"] in ("query", "write") and a["status"] == "done" and re.match(r"\s*(?:with|select|\()", a["detail"], re.I)), "")
        columns = " ".join(str(x.get("column", "")) for x in answer.get("refs", {}).values())
        if r.get("_level") is not None and r["_level"] <= level and not _mentions(f"{text} {sql} {columns}", hidden):
            if text:
                item["answer"] = text[:MAX_ANSWER] + ("…" if len(text) > MAX_ANSWER else "")
            if sql and len(sql) <= MAX_SQL and i >= len(rows) - WITH_SQL:
                item["sql"] = sql
        out.append(item)
    return out, [r["text"] for r in rows]


def history_text(items: list[dict[str, Any]]) -> str:
    from analyst.agent.tools import dump, frame_text
    from analyst.agent.words import W

    return "\n\n" + W("tlk_head") + "\n" + frame_text("\n".join(dump(i) for i in items)) if items else ""
