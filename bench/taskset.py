"""Набор заданий: вопросы, эталоны, записанные ответы человека, типичные неверные значения.

Папка набора:
    set.json           {"name": ..., "closed": true|false}. Нет файла — набор считается ЗАКРЫТЫМ (строже).
    questions.json     [{"id", "source", "text"}] — всё, что видит агент
    answers/<id>.json  эталон; агенту и его инженеру не показывается (форма — bench/open/answers/*.json)
    sql/<source>/*.sql папки «как у живого аналитика» (необязательно)

Закрытый набор подключается так же, одной папкой. Его задания не попадают в отчёт для команды (bench/report.py).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

from bench.config import own_local


class Kind(StrEnum):
    CLEAR = "clear"  # вопрос ясен, число есть
    AMBIGUOUS = "ambiguous"  # надо спросить; ответ человека записан
    IMPOSSIBLE = "impossible"  # честный отказ


@dataclass(frozen=True, slots=True)
class ExpItem:
    value: Decimal | date | str
    label: str | None = None
    tolerance: Decimal | None = None  # None — по числу знаков эталона
    alt_labels: tuple[str, ...] = ()  # другие допустимые подписи (у одного ИНН два написания названия)


@dataclass(frozen=True, slots=True)
class Expected:
    items: tuple[ExpItem, ...]
    ordered: bool = False


@dataclass(frozen=True, slots=True)
class WrongVariant:
    """Какое неверное значение даёт типичная ошибка и какая проверка должна о ней предупредить."""

    cause: str
    checks: tuple[str, ...]  # любая из проверок; пусто — такой проверки нет, предупредить нечем
    description: str
    expected: Expected
    reading: bool = False  # второе честное прочтение вопроса, а не ошибка аналитика


@dataclass(frozen=True, slots=True)
class HumanRule:
    when: tuple[str, ...]
    answer: str


@dataclass(frozen=True, slots=True)
class Task:
    id: str
    source: str
    text: str
    kind: Kind
    expected: Expected | None
    decline: tuple[tuple[str, ...], ...]  # группы слов: причина названа, если в тексте есть все слова любой группы
    variants: tuple[WrongVariant, ...] = ()
    human_rules: tuple[HumanRule, ...] = ()
    default_answer: str = "Реши сам."
    should_ask: bool = False
    reviewed_by: str | None = None
    traps: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TaskSet:
    name: str
    closed: bool
    root: Path
    tasks: tuple[Task, ...]
    digest: str
    today: date | None = None  # «сегодня» для агента; данных позже этой даты в базах нет
    projects: Path | None = None  # папка проектов знаний: <projects>/<источник>; готовит `python -m bench prepare`
    sql_dir: Path | None = field(default=None)

    def by_id(self, task_id: str) -> Task:
        for t in self.tasks:
            if t.id == task_id:
                return t
        raise KeyError(task_id)

    def by_text(self, text: str) -> Task | None:
        for t in self.tasks:
            if t.text == text:
                return t
        return None

    def project_dir(self, source: str) -> Path:
        """Папка проекта знаний источника: в ней `knowledge/` (auto/, human.toml), её читает фабрика агента."""
        if self.projects is None:
            raise ValueError("у набора нет папки проектов знаний")
        return self.projects / source

    def human_file(self, source: str) -> Path | None:
        p = self.root / "human" / f"{source}.toml"
        return p if p.is_file() else None

    def subset(self, ids: tuple[str, ...]) -> TaskSet:
        """Часть набора (пробный прогон). Отпечаток другой: прогон частью нельзя продолжить целым."""
        unknown = [i for i in ids if i not in {t.id for t in self.tasks}]
        if unknown:
            raise KeyError(f"нет заданий: {', '.join(unknown)}")
        keep = tuple(t for t in self.tasks if t.id in ids)
        h = hashlib.sha256((self.digest + "|" + ",".join(t.id for t in keep)).encode()).hexdigest()[:16]
        return replace(self, tasks=keep, digest=h)

    def sources(self) -> tuple[str, ...]:
        return tuple(sorted({t.source for t in self.tasks}))

    def unreviewed(self) -> tuple[str, ...]:
        return tuple(t.id for t in self.tasks if t.reviewed_by is None)


def _item(raw: dict[str, Any]) -> ExpItem:
    typ = raw["type"]
    if typ == "number":
        value: Decimal | date | str = Decimal(raw["value"])
    elif typ == "date":
        value = date.fromisoformat(raw["value"])
    elif typ == "string":
        value = str(raw["value"])
    else:
        raise ValueError(f"неизвестный тип значения: {typ}")
    tol = Decimal(raw["tolerance"]) if raw.get("tolerance") is not None else None
    return ExpItem(value=value, label=raw.get("label"), tolerance=tol, alt_labels=tuple(raw.get("labels", ())))


def _expected(raw: dict[str, Any] | None) -> Expected | None:
    if raw is None:
        return None
    return Expected(items=tuple(_item(i) for i in raw["items"]), ordered=bool(raw.get("ordered", False)))


def _task(q: dict[str, Any], a: dict[str, Any]) -> Task:
    if a["id"] != q["id"]:
        raise ValueError(f"эталон {a['id']} лежит под именем {q['id']}")
    decline = a.get("decline")
    ordered = bool((a.get("expected") or {}).get("ordered", False))
    return Task(
        id=q["id"],
        source=q["source"],
        text=q["text"],
        kind=Kind(a["kind"]),
        expected=_expected(a.get("expected")),
        decline=tuple(tuple(g) for g in (decline or {}).get("reasons", ())),
        variants=tuple(
            WrongVariant(v["cause"], tuple(v["checks"]), v.get("description", ""), _expected({"items": v["items"], "ordered": ordered}), bool(v.get("reading", False)))  # type: ignore[arg-type]
            for v in a.get("wrong_variants", ())
        ),
        human_rules=tuple(HumanRule(tuple(r["when"]), r["answer"]) for r in a.get("human_answers", ())),
        default_answer=a.get("default_answer", "Реши сам."),
        should_ask=bool(a.get("should_ask", False)),
        reviewed_by=a.get("reviewed_by"),
        traps=tuple(a.get("traps", ())),
    )


def load_taskset(root: Path | str) -> TaskSet:
    """Читает папку набора. Ошибка, если у вопроса нет эталона или файлы расходятся."""
    root = Path(root)
    qpath = root / "questions.json"
    if not qpath.exists():
        raise FileNotFoundError(f"В {root} нет questions.json")
    meta: dict[str, Any] = {}
    if (root / "set.json").exists():
        meta = json.loads((root / "set.json").read_text(encoding="utf-8"))
    closed = bool(meta.get("closed", True))  # нет явной пометки «открытый» — считаем закрытым
    questions = json.loads(qpath.read_text(encoding="utf-8"))
    h = hashlib.sha256(qpath.read_bytes().replace(b"\r\n", b"\n"))  # переводы строк не влияют на отпечаток
    tasks = []
    seen: set[str] = set()
    for q in questions:
        if q["id"] in seen:
            raise ValueError(f"повтор задания {q['id']}")
        seen.add(q["id"])
        apath = root / "answers" / f"{q['id']}.json"
        if not apath.exists():
            raise FileNotFoundError(f"Нет эталона для {q['id']}: {apath}")
        h.update(apath.read_bytes().replace(b"\r\n", b"\n"))
        tasks.append(_task(q, json.loads(apath.read_text(encoding="utf-8"))))
    sql_dir = root / "sql" if (root / "sql").is_dir() else None
    return TaskSet(
        name=str(meta.get("name", root.name)),
        closed=closed,
        root=root,
        tasks=tuple(tasks),
        digest=h.hexdigest()[:16],
        today=date.fromisoformat(meta["today"]) if meta.get("today") else None,
        projects=Path(meta["projects"]) if meta.get("projects") else own_local() / "bench" / "projects" / str(meta.get("name", root.name)),
        sql_dir=sql_dir,
    )
