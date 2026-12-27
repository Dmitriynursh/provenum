"""Хранилище знаний проекта: три слоя файлов и три режима чтения.

Папка ``<проект>/knowledge/``:

- ``auto/<схема.таблица>.json`` — что нашла программа: схема, отпечаток, знания (по одной таблице в файле);
- ``agent.json`` — знания ``ASSUMED``, которые добавил агент (описания, догадки о смысле);
- ``human.toml`` — правки живого аналитика поверх найденного: подтвердить, отклонить, поправить, добавить;
- ``questions.json`` — до 10 вопросов человеку, по убыванию влияния на числа;
- ``report.json`` — итог последнего изучения.

Режимы:

- ``NONE``    — только схема: имена таблиц и колонок, типы, отпечаток. Ни знаний, ни комментариев, ни оценки строк.
- ``AUTO``    — найденное программой и агентом.
- ``CONFIRMED`` — ``AUTO`` плюс слой ``human.toml``.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from analyst.contracts import Column, Fact, FactKind, FactStatus, KnowledgeMode, Question, Table
from analyst.knowledge.model import (
    FORMAT,
    fact_from_json,
    msg_json,
    fact_id,
    fact_to_json,
    now_iso,
)

from analyst.text import from_json as text_from_json, render  # noqa: E402

_MAIN = "main"


@dataclass(frozen=True, slots=True)
class OpenQuestion:
    """Вопрос человеку. ``why`` — на каком основании спрашиваем; ``impact`` — чем больше, тем раньше."""

    id: str
    question: Question
    why: str
    impact: float
    facts: tuple[str, ...] = ()
    table: str = ""
    kind: str = ""  # вид вопроса: «главная дата», «остаток или оборот» …
    subject: str = ""  # объект вопроса (таблица, колонка): вместе с видом даёт постоянный номер
    option_ids: tuple[str, ...] = ()  # постоянные номера вариантов, по порядку совпадают с question.options
    effects: Mapping[str, tuple[Mapping[str, Any], ...]] = field(default_factory=dict)  # вариант -> действия над знаниями
    free_text: tuple[str, ...] = ()  # варианты, которые принимают текст («другое»)
    decisions: Mapping[str, Any] = field(default_factory=dict)  # вариант -> {key, params}: решение одним предложением

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.question.text,
            "options": list(self.question.options),
            "affects": self.question.affects,
            "why": self.why,
            "impact": self.impact,
            "facts": list(self.facts),
            "table": self.table,
            "kind": self.kind,
            "subject": self.subject,
            "option_ids": list(self.option_ids),
            "effects": {k: [dict(x) for x in v] for k, v in self.effects.items()},
            "free_text": list(self.free_text),
            "decisions": {k: v for k, v in self.decisions.items()},
            "msg": {
                "text": msg_json(self.question.text),
                "options": [msg_json(o) for o in self.question.options],
                "affects": msg_json(self.question.affects),
                "why": msg_json(self.why),
            },
        }

    @staticmethod
    def from_json(d: Mapping[str, Any], lang: str = "ru") -> OpenQuestion:
        m = d.get("msg")
        if m is not None:  # новые знания: ключ и параметры; слова подставляются по языку
            question = Question(
                text_from_json(m["text"], lang),
                tuple(text_from_json(o, lang) for o in m["options"]),
                text_from_json(m["affects"], lang),
            )
            why = text_from_json(m["why"], lang)
        else:  # старые знания: готовый текст
            question = Question(d["text"], tuple(d.get("options", ())), d.get("affects", ""))
            why = d.get("why", "")
        return OpenQuestion(
            id=d["id"],
            question=question,
            why=why,
            impact=float(d.get("impact", 0)),
            facts=tuple(d.get("facts", ())),
            table=d.get("table", ""),
            kind=d.get("kind", ""),
            subject=d.get("subject", ""),
            option_ids=tuple(d.get("option_ids", ())),
            effects={k: tuple(v) for k, v in d.get("effects", {}).items()},
            free_text=tuple(d.get("free_text", ())),
            decisions=dict(d.get("decisions", {})),
        )


@dataclass(slots=True)
class _TableRecord:
    name: str
    kind: str
    comment: str
    rows_estimate: int | None
    fingerprint: str
    checked_at: str
    columns: list[dict[str, Any]]
    facts: list[Fact] = field(default_factory=list)


class KnowledgeStore:
    """Реализует протокол ``Knowledge``. Читает файлы при создании; запись — отдельными методами."""

    def __init__(
        self, root: Path | str, mode: KnowledgeMode = KnowledgeMode.AUTO, lang: str = "ru", hidden: Iterable[str] = ()
    ) -> None:
        self.root = Path(root)
        self.hidden = frozenset(h.lower() for h in hidden)  # «таблица.колонка», значения которых модели не показываются
        self.mode = mode
        self.lang = lang  # язык показа текстов из каталога (ru, en)
        self._dir = self.root / "knowledge"
        self._records: dict[str, _TableRecord] = {}
        self._agent: list[Fact] = []
        self._questions: list[OpenQuestion] = []
        self._answers: dict[str, dict[str, Any]] = {}
        self.orphans: list[str] = []  # правки человека, у которых нет знания (таблица изменилась)
        self._load()

    # --- чтение файлов -----------------------------------------------------------

    def _load(self) -> None:
        for p in sorted((self._dir / "auto").glob("*.json")):
            d = json.loads(p.read_text(encoding="utf8"))
            rec = _TableRecord(
                name=d["table"],
                kind=d.get("kind", "r"),
                comment=d.get("comment", "") or "",
                rows_estimate=d.get("rows_estimate"),
                fingerprint=d.get("fingerprint", ""),
                checked_at=d.get("checked_at", ""),
                columns=list(d["columns"]),
            )
            rec.facts = [fact_from_json(rec.name, f, self.lang) for f in d.get("facts", ())]
            self._records[rec.name] = rec
        agent = self._dir / "agent.json"
        if agent.is_file():
            d = json.loads(agent.read_text(encoding="utf8"))
            self._agent = [fact_from_json(f["table"], f, self.lang) for f in d.get("facts", ())]
        a = self._dir / "answers.json"
        if a.is_file():
            self._answers = dict(json.loads(a.read_text(encoding="utf8")).get("answers", {}))
        q = self._dir / "questions.json"
        if q.is_file():
            self._questions = [OpenQuestion.from_json(x, self.lang) for x in json.loads(q.read_text(encoding="utf8"))["questions"]]

    # --- протокол Knowledge ------------------------------------------------------

    def tables(self) -> tuple[Table, ...]:
        out = []
        units = self._literal_units() if self.mode is not KnowledgeMode.NONE else {}
        for rec in self._records.values():
            hidden = self.mode is KnowledgeMode.NONE
            cols = tuple(
                Column(c["name"], c["type"], None if hidden else units.get((rec.name, c["name"])), c.get("nullable", True))
                for c in rec.columns
            )
            out.append(
                Table(
                    name=rec.name,
                    columns=cols,
                    comment="" if hidden else rec.comment,
                    rows_estimate=None if hidden else rec.rows_estimate,
                    fingerprint=rec.fingerprint,
                )
            )
        return tuple(out)

    def facts(self, table: str | None = None) -> tuple[Fact, ...]:
        if self.mode is KnowledgeMode.NONE:
            return ()
        facts = self._all_facts()
        if table is not None:
            facts = [f for f in facts if f.table.lower() == table.lower()]
        return tuple(facts)

    def search(self, text: str, limit: int = 20) -> tuple[Fact | Table, ...]:
        words = [w for w in re.split(r"\W+", text.lower()) if w]
        if not words:
            return ()
        scored: list[tuple[float, int, Fact | Table]] = []
        order = 0
        for t in self.tables():
            hay = (t.name + " " + " ".join(c.name for c in t.columns) + " " + t.comment).lower()
            score = sum(2.0 if w in t.name.lower() else 1.0 for w in words if w in hay)
            if score:
                scored.append((score + 0.5, order, t))
            order += 1
        for f in self.facts():
            hay = (f.text + " " + f.table + " " + json.dumps(f.data, ensure_ascii=False)).lower()
            score = float(sum(1 for w in words if w in hay))
            if score:
                scored.append((score, order, f))
            order += 1
        scored.sort(key=lambda x: (-x[0], x[1]))
        return tuple(item for _, _, item in scored[:limit])

    # --- вопросы -----------------------------------------------------------------

    def questions(self) -> tuple[OpenQuestion, ...]:
        """Вопросы по убыванию влияния. В режиме CONFIRMED те, что человек уже решил, не повторяются."""
        qs = []
        for q in sorted(self._questions, key=lambda q: -q.impact):
            a = self._answers.get(q.id)
            if a is None:
                qs.append(q)
            elif not self._answer_valid(a):  # таблица изменилась: спрашиваем снова и напоминаем прежний ответ
                why = render("why_prev_answer", self.lang, {"label": a.get("label", a["option"]), "why": q.why})
                qs.append(replace(q, why=why))
        if self.mode is KnowledgeMode.CONFIRMED:
            decided = {fid for fid in self._human_decisions()}
            qs = [q for q in qs if not (q.facts and decided.intersection(q.facts))]
        if self.hidden:
            hidden_ids = {f.id for f in self._auto_facts() + self._agent if self._touches_hidden(f)}
            qs = [q for q in qs if not hidden_ids.intersection(q.facts)]
        return tuple(qs[:10])

    # --- слои --------------------------------------------------------------------

    def _auto_facts(self) -> list[Fact]:
        return [f for rec in self._records.values() for f in rec.facts]

    def _all_facts(self) -> list[Fact]:
        facts = self._auto_facts()
        have = {f.id for f in facts}
        for f in self._agent:
            if f.id not in have and f.table in self._records:
                facts.append(f)
                have.add(f.id)
        if self.mode is KnowledgeMode.CONFIRMED:
            facts = self._apply_human(facts)
        if self.hidden:
            facts = [f for f in facts if not self._touches_hidden(f)]
        return facts

    def _touches_hidden(self, f: Fact) -> bool:
        """Знание о скрытой колонке (значения, границы дат, единицы) наружу не выходит: его нет совсем."""
        d = f.data
        cols = {str(d[k]).lower() for k in ("column", "name", "unit_column", "pair", "date", "date_column", "version") if isinstance(d.get(k), str)}
        cols |= {str(c).lower() for k in ("columns", "from", "entity", "empty_columns") for c in (d.get(k) or ()) if isinstance(c, str)}
        if any(f"{f.table}.{c}".lower() in self.hidden for c in cols):
            return True
        parent = str(d.get("to", "")).lower()
        return any(f"{parent}.{str(c).lower()}" in self.hidden for c in (d.get("to_columns") or ()))

    def _literal_units(self) -> dict[tuple[str, str], str]:
        out: dict[tuple[str, str], str] = {}
        for f in self._auto_facts():
            if f.kind is FactKind.UNIT and f.data.get("unit") and f.data.get("column") and f.status is not FactStatus.REJECTED:
                out[(f.table, str(f.data["column"]))] = str(f.data["unit"])
        return out

    # --- слой человека -----------------------------------------------------------

    def _human(self) -> dict[str, Any]:
        p = self._dir / "human.toml"
        if not p.is_file():
            return {}
        return tomllib.loads(p.read_text(encoding="utf8"))

    def _human_decisions(self) -> list[str]:
        h = self._human()
        return [e["fact"] for k in ("confirm", "reject", "edit") for e in h.get(k, ()) if "fact" in e]

    def _apply_human(self, facts: list[Fact]) -> list[Fact]:
        h = self._human()
        by_id = {f.id: f for f in facts}
        self.orphans = []

        def stale(entry: Mapping[str, Any], f: Fact) -> bool:
            fp = entry.get("fingerprint")
            rec = self._records.get(f.table)
            return bool(fp and rec and rec.fingerprint and fp != rec.fingerprint)

        for e in h.get("confirm", ()):
            f = by_id.get(e.get("fact", ""))
            if f is None:
                self.orphans.append(e.get("fact", "?"))
                continue
            st = FactStatus.STALE if stale(e, f) else FactStatus.CONFIRMED
            by_id[f.id] = replace(f, status=st, evidence=f.evidence + (_user_ev(e),))
        for e in h.get("reject", ()):
            f = by_id.get(e.get("fact", ""))
            if f is None:
                self.orphans.append(e.get("fact", "?"))
                continue
            by_id[f.id] = replace(f, status=FactStatus.REJECTED, evidence=f.evidence + (_user_ev(e),))
        for e in h.get("edit", ()):
            f = by_id.get(e.get("fact", ""))
            if f is None:
                self.orphans.append(e.get("fact", "?"))
                continue
            st = FactStatus.STALE if stale(e, f) else FactStatus.CONFIRMED
            by_id[f.id] = replace(
                f,
                text=e.get("text", f.text),
                data=dict(e["data"]) if "data" in e else f.data,
                status=st,
                affects_numbers=bool(e.get("affects_numbers", f.affects_numbers)),
                evidence=f.evidence + (_user_ev(e),),
            )
        for e in h.get("add", ()):
            kind = FactKind(e["kind"])
            data = dict(e.get("data", {}))
            fid = e.get("id") or fact_id(e["table"], kind, _key_of(kind, data))
            by_id[fid] = Fact(
                id=fid,
                table=e["table"],
                kind=kind,
                text=e["text"],
                data=data,
                status=FactStatus.CONFIRMED,
                evidence=(_user_ev(e),),
                affects_numbers=bool(e.get("affects_numbers", False)),
            )
        self._apply_answers(by_id)
        # главная дата у таблицы одна: если человек назвал её, прежние «главные» от программы становятся «другими»
        confirmed_main = {
            f.table: str(f.data.get("column", "")).lower()
            for f in by_id.values()
            if f.kind is FactKind.DATE and f.status is FactStatus.CONFIRMED and str(f.data.get("role", "")).lower() == _MAIN
        }
        for fid, f in list(by_id.items()):
            if (
                f.kind is FactKind.DATE
                and f.status is not FactStatus.CONFIRMED
                and str(f.data.get("role", "")).lower() == _MAIN
                and f.table in confirmed_main
                and str(f.data.get("column", "")).lower() != confirmed_main[f.table]
            ):
                by_id[fid] = replace(
                    f,
                    data={**f.data, "role": "other"},
                    evidence=f.evidence + ({"by": "user", "note": "главной названа другая дата"},),
                )
        return list(by_id.values())

    # --- точный последний день данных ---------------------------------------------------

    def data_until(self, table: str | None = None) -> str | None:
        """Точная последняя дата главной даты: ``"ГГГГ-ММ-ДД"`` или ``None``. Без ``table`` — наибольшая по главным датам таблиц.

        Берётся из ``<проект>/.local/data_until.json`` (пишет изучение; в знания и в выдачу агенту это значение не попадает: там край огрублён).
        Главная дата — та, что названа сейчас (с учётом ответов и правок человека). Нет точного значения (старый проект), колонка скрыта
        или максимум — заглушка из далёкого будущего (9999-12-31): ``None``, а не огрублённая строка."""
        path = self.root / ".local" / "data_until.json"
        try:
            maxes = json.loads(path.read_text(encoding="utf8")).get("tables", {})
        except (OSError, ValueError):
            return None
        wanted = None
        if table is not None:
            wanted = table.lower()
        best: str | None = None
        for f in self.facts():
            if f.kind is not FactKind.DATE or f.status is FactStatus.REJECTED or str(f.data.get("role", "")).lower() != _MAIN:
                continue
            name = f.table
            if wanted is not None and wanted not in (name.lower(), name.lower().rsplit(".", 1)[-1]):
                continue
            col = str(f.data.get("column", ""))
            if f"{name}.{col}".lower() in self.hidden:
                continue
            day = (maxes.get(name) or {}).get(col)
            if day and (best is None or day > best):
                best = day
        return best

    # --- краткое описание для подсказки агента ---------------------------------------

    def brief(self, max_chars: int = 12_000) -> str:
        """Описание таблиц в нескольких строках на таблицу: что за таблица, единица строки, ключ, даты, меры, связи, сомнения.
        Только имена колонок, числа и роли: значений из данных нет совсем (даже тех, что разрешены в знаниях), скрытых колонок нет.
        Помещается в ``max_chars``: бюджет делится по таблицам, лишнее обрезается с пометкой «и ещё N»."""
        facts = [f for f in self.facts() if f.status is not FactStatus.REJECTED]
        tables = sorted(t.name for t in self.tables())
        if not tables:
            return ""
        per = max(max_chars // len(tables) - 1, 120)
        lines = [render("brief_head", self.lang, {"n": len(tables)})]
        for name in tables:
            lines.append(self._brief_table(name, [f for f in facts if f.table == name], facts, per))
        return "\n".join(lines)

    def _brief_table(self, name: str, mine: list[Fact], all_facts: list[Fact], limit: int) -> str:
        L = self.lang

        def r(key: str, **p: Any) -> str:
            return render(key, L, p)

        def cut(names: list[str], k: int = 6) -> str:
            return ", ".join(names[:k]) + (r("brief_more", n=len(names) - k) if len(names) > k else "")

        rec = self._records.get(name)
        rows = rec.rows_estimate if rec else None
        parts = [name + (" " + r("brief_rows", rows=rows) if rows is not None else "") + ":"]
        grain = next((f for f in mine if f.kind is FactKind.GRAIN), None)
        dup = next((f for f in mine if f.kind is FactKind.TABLE and "duplicate_rows" in f.data), None)
        periods = next((f for f in mine if f.kind is FactKind.TABLE and f.data.get("role") == "периоды"), None)
        if dup is not None:
            parts.append(r("brief_dup", n=dup.data["duplicate_rows"]))
        elif grain is not None:
            sure = r("brief_assumed") if grain.status is not FactStatus.VERIFIED and grain.status is not FactStatus.CONFIRMED else ""
            parts.append(r("brief_grain", cols=cut(list(grain.data["columns"])), sure=sure))
        else:
            parts.append(r("brief_no_key"))
        if periods is not None:
            parts.append(r("brief_periods", a=periods.data.get("from", ""), b=periods.data.get("to", "")))
        dates = [f for f in mine if f.kind is FactKind.DATE]
        main = [str(f.data["column"]) for f in dates if f.data.get("role") == "main"]
        other = [str(f.data["column"]) for f in dates if f.data.get("role") != "main"]
        if main or other:
            parts.append(r("brief_dates", list=[*([r("brief_main", col=main[0])] if main else []), *([r("brief_other", cols=cut(other, 4))] if other else [])]))
        meas = [f for f in mine if f.kind is FactKind.MEASURE]
        add = [str(f.data.get("name")) for f in meas if str(f.data.get("additive")) not in ("нет", "не по времени")]
        noadd = [str(f.data.get("name")) for f in meas if str(f.data.get("additive")) in ("нет", "не по времени")]
        units = [str(f.data.get("column")) for f in mine if f.kind is FactKind.UNIT]
        if noadd:
            parts.append(r("brief_noadd", cols=cut(noadd, 5)))
        if units:
            parts.append(r("brief_units", cols=cut(units, 5)))
        rels = [f for f in mine if f.kind is FactKind.RELATION]
        if rels:
            parts.append(r("brief_links", list=cut([str(f.data["to"]) for f in rels], 5)))
        doubts = [
            f for f in mine
            if f.status is FactStatus.ASSUMED and f.kind in (FactKind.RELATION, FactKind.GRAIN, FactKind.KEY) and f.data.get("unique", True) is not False
        ]
        if doubts:
            parts.append(r("brief_doubts", n=len(doubts)))
        decided = [
            text_from_json(a["decision"], L) for a in self._answers.values()
            if a.get("table") == name and a.get("decision") and a["option"] != "other" and self._answer_valid(a)
        ]
        if decided:
            parts.insert(1, r("brief_decisions", list=decided))  # решения человека читаются первыми и не обрезаются
        words = [a["note"] for a in self._answers.values() if a.get("table") == name and a["option"] == "other" and a.get("note")]
        if words:
            parts.insert(1, r("brief_words", list=[f"«{w}»" if L == "ru" else f'"{w}"' for w in words]))
        text = " ".join(parts)
        return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"

    # --- ответы на вопросы программы ---------------------------------------------

    def answers(self) -> dict[str, dict[str, Any]]:
        """Сохранённые ответы: номер вопроса -> {option, label, note, at, effects, fingerprints, kind, subject}."""
        return {k: dict(v) for k, v in self._answers.items()}

    def notes(self, table: str | None = None) -> tuple[dict[str, str], ...]:
        """Заметки из ответов «другое»: для агента; на проверки не влияют."""
        out = []
        for qid, a in self._answers.items():
            if a.get("note") and a["option"] == "other" and (table is None or a.get("table", "").lower() == table.lower()):
                out.append({"question": qid, "table": a.get("table", ""), "text": a["note"], "at": a.get("at", "")})
        return tuple(out)

    def answer(self, question_id: str, option_id: str, note: str = "") -> dict[str, Any]:
        """Ответ человека. Повторный ответ заменяет прежний. Действия варианта применяются в режиме CONFIRMED.

        ``option_id`` — постоянный номер варианта (``OpenQuestion.option_ids``), ``note`` — текст для «другое»."""
        q = next((x for x in self._questions if x.id == question_id), None)
        if q is None:
            raise ValueError(f"вопроса {question_id} нет")
        if option_id not in q.option_ids:
            raise ValueError(f"у вопроса {question_id} нет варианта {option_id}")
        free = option_id in q.free_text
        if free and not note.strip():
            raise ValueError("для варианта «другое» нужен текст")
        effects = [dict(x) for x in q.effects.get(option_id, ())]
        tables = {q.table} | {str(x["table"]) for x in effects if x.get("table")}
        for x in effects:
            fid = x.get("fact")
            owner = next((f.table for f in self._auto_facts() + self._agent if f.id == fid), None)
            if owner:
                tables.add(owner)
        idx = q.option_ids.index(option_id)
        entry = {
            "kind": q.kind,
            "subject": q.subject,
            "table": q.table,
            "option": option_id,
            "label": str(q.question.options[idx]),
            "note": note.strip() if free else "",
            "at": now_iso(),
            "effects": effects,
            "decision": q.decisions.get(option_id),
            "fingerprints": {t: self._records[t].fingerprint for t in tables if t in self._records},
        }
        self._answers[question_id] = entry
        self._write_answers()
        return dict(entry)

    def unanswer(self, question_id: str) -> bool:
        """Отмена ответа: знания возвращаются к найденному программой, вопрос снова открыт."""
        if self._answers.pop(question_id, None) is None:
            return False
        self._write_answers()
        return True

    def _write_answers(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        (self._dir / "answers.json").write_text(
            json.dumps({"format": FORMAT, "answers": self._answers}, ensure_ascii=False, indent=1), encoding="utf8"
        )

    def _answer_valid(self, a: Mapping[str, Any]) -> bool:
        """Ответ подходит, пока отпечатки таблиц те же и знания, на которые он действует, на месте."""
        for t, fp in a.get("fingerprints", {}).items():
            rec = self._records.get(t)
            if rec is None or rec.fingerprint != fp:
                return False
        have = {f.id for f in self._auto_facts() + self._agent}
        return all(x["fact"] in have for x in a.get("effects", ()) if x["op"] != "add")

    def _apply_answers(self, by_id: dict[str, Fact]) -> None:
        for qid, a in self._answers.items():
            status = FactStatus.CONFIRMED if self._answer_valid(a) else FactStatus.STALE
            ev = {"by": "user", "at": a.get("at", ""), "answer": qid, "option": a["option"]}
            for op in a.get("effects", ()):
                fid = op["fact"]
                kind = op["op"]
                if kind == "add":
                    by_id[fid] = Fact(
                        id=fid,
                        table=op["table"],
                        kind=FactKind(op["kind"]),
                        text=text_from_json(op["text"], self.lang),
                        data=dict(op.get("data", {})),
                        status=FactStatus.REJECTED if op.get("status") == "rejected" else status,
                        evidence=(ev,),
                        affects_numbers=bool(op.get("affects_numbers", False)),
                    )
                    continue
                f = by_id.get(fid)
                if f is None:
                    continue
                new_text = text_from_json(op["text"], self.lang) if "text" in op else f.text
                if kind == "reject":
                    by_id[fid] = replace(f, text=new_text, status=FactStatus.REJECTED, evidence=f.evidence + (ev,))
                elif kind == "confirm":
                    by_id[fid] = replace(f, text=new_text, status=status, evidence=f.evidence + (ev,))
                elif kind == "edit":
                    by_id[fid] = replace(
                        f,
                        text=text_from_json(op["text"], self.lang) if "text" in op else f.text,
                        data={**f.data, **op.get("data", {})},
                        status=status,
                        affects_numbers=bool(op.get("affects_numbers", f.affects_numbers)),
                        evidence=f.evidence + (ev,),
                    )

    # --- слой агента -------------------------------------------------------------

    def add_assumed(
        self,
        table: str,
        kind: FactKind,
        text: str,
        data: Mapping[str, Any],
        *,
        affects_numbers: bool = False,
        evidence: Iterable[Mapping[str, Any]] = (),
    ) -> Fact:
        """Агент добавляет знание. Статус всегда ``ASSUMED``; уже найденное программой не заменяется."""
        rec = self._records.get(table)
        if rec is None:
            raise ValueError(f"таблицы {table} нет среди изученных")
        if not text.strip():
            raise ValueError("у знания должен быть текст")
        validate_data(kind, data, {c["name"] for c in rec.columns}, self._records)
        fid = fact_id(table, kind, _key_of(kind, data))
        mine = next((f for f in self._agent if f.id == fid), None)
        found = next((f for f in self._auto_facts() if f.id == fid), None)
        if found is not None:
            # знание, которое нашла программа, агент не заменяет и молча не возвращает: решает человек
            raise ValueError(
                f"Такое знание уже есть: {found.id} [{found.status.value}] {found.text[:80]}. "
                "Агент его не меняет; если оно неверно, предложите правку человеку."
            )
        fact = Fact(
            id=fid,
            table=table,
            kind=kind,
            text=text.strip(),
            data=dict(data),
            status=FactStatus.ASSUMED,
            evidence=tuple(evidence) or ({"by": "ai", "at": now_iso()},),
            affects_numbers=affects_numbers,
        )
        self._agent = [f for f in self._agent if f.id != fid]  # своё прежнее знание агент может переписать
        self._agent.append(fact)
        self._write_agent()
        return fact

    def _write_agent(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        payload = {"format": FORMAT, "facts": [{**fact_to_json(f), "table": f.table} for f in self._agent]}
        (self._dir / "agent.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf8")

    # --- запись слоя человека (помощники) ----------------------------------------

    def human_decide(self, action: str, fact: str, note: str = "") -> None:
        """Добавляет в ``human.toml`` строку «confirm» или «reject». Сразу с отпечатком таблицы."""
        if action not in ("confirm", "reject"):
            raise ValueError("действие — confirm или reject")
        target = next((f for f in self._auto_facts() + self._agent if f.id == fact), None)
        if target is None:
            raise ValueError(f"знания {fact} нет")
        fp = self._records[target.table].fingerprint
        block = f'\n[[{action}]]\nfact = {_s(fact)}\nnote = {_s(note)}\nfingerprint = {_s(fp)}\nat = {_s(now_iso())}\n'
        self._append_human(block)

    def _append_human(self, block: str) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        p = self._dir / "human.toml"
        if not p.is_file():
            p.write_text(HUMAN_TEMPLATE, encoding="utf8")
        with p.open("a", encoding="utf8") as f:
            f.write(block)


HUMAN_TEMPLATE = """# Правки аналитика поверх найденного программой. Читается в режиме «подтверждённое».
# Номер знания (k-xxxxxxxx) смотрите в knowledge/auto/<таблица>.json или в списке вопросов.
format = 1

# Подтвердить:      [[confirm]]  fact = "k-1234abcd"  note = "проверил"
# Отклонить:        [[reject]]   fact = "k-1234abcd"
# Поправить:        [[edit]]     fact = "k-1234abcd"  text = "..."  data = { column = "ordered_at", role = "main" }
# Добавить своё:    [[add]]      table = "dwh.fact_po"  kind = "date"  text = "..."
#                                data = { column = "ordered_at", role = "main" }  affects_numbers = true
"""


def _s(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)


def _user_ev(e: Mapping[str, Any]) -> dict[str, Any]:
    ev: dict[str, Any] = {"by": "user"}
    if e.get("at"):
        ev["at"] = str(e["at"])
    if e.get("note"):
        ev["note"] = e["note"]
    return ev


def _key_of(kind: FactKind, data: Mapping[str, Any]) -> list[Any]:
    if kind in (FactKind.KEY, FactKind.GRAIN):
        return sorted(str(c).lower() for c in data.get("columns", ()))
    if kind is FactKind.RELATION:
        return [*[str(c).lower() for c in data.get("from", ())], data.get("to", ""), *[str(c).lower() for c in data.get("to_columns", ())]]
    if kind is FactKind.TABLE:
        return ["description"]  # у описания агента свой номер: не совпадает с «Строк: N», остатками, курсами, копией
    if kind in (FactKind.DATE, FactKind.UNIT, FactKind.CODE):
        return [str(data.get("column", "")).lower()]
    if kind is FactKind.MEASURE:
        return [str(data.get("name", "")).lower(), str(data.get("sql", ""))]
    if kind is FactKind.RULE:
        return [str(data.get("sql_condition", ""))]
    return []


def validate_data(kind: FactKind, data: Mapping[str, Any], columns: set[str], records: Mapping[str, Any] | None = None) -> None:
    """Состав ``data`` по видам (ТЗ 4.2) и то, что названные колонки есть в таблице. Ошибка — ``ValueError``."""
    cols = {c.lower() for c in columns}

    def need_cols(names: Any, label: str) -> None:
        if not isinstance(names, (list, tuple)) or not names:
            raise ValueError(f"{label}: нужен непустой список колонок")
        for n in names:
            if str(n).lower() not in cols:
                raise ValueError(f"{label}: в таблице нет колонки {n}")

    if kind in (FactKind.KEY, FactKind.GRAIN):
        need_cols(data.get("columns"), "columns")
    elif kind is FactKind.DATE:
        need_cols([data.get("column")], "column")
        if str(data.get("role", "")).lower() not in ("main", "other"):
            raise ValueError("date: role — main или other")
    elif kind is FactKind.UNIT:
        need_cols([data.get("column")], "column")
        if not data.get("unit") and not data.get("unit_column"):
            raise ValueError("unit: нужен unit или unit_column")
        if data.get("unit_column"):
            need_cols([data["unit_column"]], "unit_column")
    elif kind is FactKind.MEASURE:
        if not data.get("name") and not data.get("sql"):
            raise ValueError("measure: нужен name или sql")
        if "additive" not in data:
            raise ValueError("measure: нужен additive")
    elif kind is FactKind.RELATION:
        need_cols(data.get("from"), "from")
        to = data.get("to")
        if records is not None and to not in records:
            raise ValueError(f"relation: таблицы {to} нет среди изученных")
        if records is not None:
            tcols = {c["name"].lower() for c in records[to].columns}
            for n in data.get("to_columns", ()):
                if str(n).lower() not in tcols:
                    raise ValueError(f"relation: в {to} нет колонки {n}")
        if not data.get("to_columns"):
            raise ValueError("relation: нужен to_columns")
        if data.get("type") not in ("many_to_one", "one_to_one", "one_to_many", "many_to_many"):
            raise ValueError("relation: type — many_to_one, one_to_one, one_to_many или many_to_many")
    elif kind is FactKind.CODE:
        need_cols([data.get("column")], "column")
    elif kind is FactKind.RULE:
        if not data.get("sql_condition"):
            raise ValueError("rule: нужен sql_condition")
