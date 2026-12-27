"""Общие мелочи знаний: имена, номера знаний, запись и чтение фактов в JSON."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from analyst.contracts import Fact, FactKind, FactStatus
from analyst.text import M
from analyst.text import from_json as text_from_json

FORMAT = 1


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def quote_table(full: str) -> str:
    schema, _, name = full.partition(".")
    return f"{quote_ident(schema)}.{quote_ident(name)}"


def fact_id(table: str, kind: FactKind, key: Sequence[Any]) -> str:
    """Постоянный номер: тот же факт при повторном изучении получает тот же номер, и правки человека не теряются."""
    raw = json.dumps([table.lower(), kind.value, [str(k).lower() for k in key]], ensure_ascii=False)
    return "k-" + hashlib.sha1(raw.encode()).hexdigest()[:8]  # noqa: S324 - не для защиты


def fingerprint(columns: Sequence[tuple[str, str]]) -> str:
    raw = ";".join(f"{n}:{t}" for n, t in columns)
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def msg_json(v: Any) -> Any:
    """Ключ и параметры текста, если он из каталога; обычная строка остаётся строкой."""
    return v.to_json() if isinstance(v, M) else str(v)


def fact_to_json(f: Fact) -> dict[str, Any]:
    msg = {"msg": f.text.to_json()} if isinstance(f.text, M) else {}
    return {
        "id": f.id,
        "kind": f.kind.value,
        "text": str(f.text),
        **msg,
        "data": _plain(f.data),
        "status": f.status.value,
        "evidence": [_plain(e) for e in f.evidence],
        "affects_numbers": f.affects_numbers,
    }


def fact_from_json(table: str, d: Mapping[str, Any], lang: str = "ru") -> Fact:
    """Текст — по ключу и параметрам на нужном языке; у старых знаний нет ``msg`` — берётся готовый ``text``."""
    return Fact(
        id=d["id"],
        table=d.get("table", table),
        kind=FactKind(d["kind"]),
        text=text_from_json(d["msg"], lang) if "msg" in d else d["text"],
        data=dict(d.get("data", {})),
        status=FactStatus(d.get("status", "assumed")),
        evidence=tuple(dict(e) for e in d.get("evidence", ())),
        affects_numbers=bool(d.get("affects_numbers", False)),
    )


def _plain(v: Any) -> Any:
    if isinstance(v, Mapping):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        return [_plain(x) for x in v]
    if isinstance(v, datetime):
        return v.isoformat()
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if hasattr(v, "as_tuple"):  # Decimal
        return str(v)
    return v


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
