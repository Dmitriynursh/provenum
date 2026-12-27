"""Знания проекта: список, вопросы (не больше 10), подтверждение, отклонение, правка. Само изучение — `learn_svc`.

Здесь чтение знаний, отпечатки, фильтр скрытых колонок и ответы человека.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from analyst.contracts import FactKind, FactStatus, KnowledgeMode
from analyst.knowledge import KnowledgeStore
from analyst.knowledge import fields as F
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service import yamlio
from analyst.service.errors import ServiceError
from analyst.service.files import write_json_atomic
from analyst.service.rpc import Context
from analyst.service.util import now
from analyst.service import i18n
from analyst.service.i18n import T

ANSWERS = "knowledge/answers.yaml"
_BASIS = {"data": "s_basis_data", "user": "s_basis_user", "sql_file": "s_basis_sql", "sql": "s_basis_sql", "ai": "s_basis_ai", "name": "s_basis_name", "declared": "s_basis_declared"}


def has_knowledge(root: Path) -> bool:
    return any((root / "knowledge" / "auto").glob("*.json"))


def store(root: Path, mode: KnowledgeMode = KnowledgeMode.CONFIRMED) -> KnowledgeStore | None:
    return KnowledgeStore(root, mode, i18n.lang()) if has_knowledge(root) else None


def open_questions(root: Path) -> list[Any]:
    st = store(root)
    return list(st.questions()) if st is not None else []


_FP_CACHE: dict[str, tuple[Any, str]] = {}


def knowledge_fp(root: Path) -> str:
    """Отпечаток знаний проекта: найденное, решения человека и ответы. Меняется ответом, правкой, новым изучением с другими фактами."""
    kd = root / "knowledge"
    if not kd.is_dir():
        return "none"
    stamp = tuple(sorted((str(p.relative_to(kd)), p.stat().st_mtime_ns, p.stat().st_size) for p in kd.rglob("*") if p.is_file()))
    cached = _FP_CACHE.get(str(root))
    if cached and cached[0] == stamp:
        return cached[1]
    import hashlib

    st = KnowledgeStore(root, KnowledgeMode.CONFIRMED, "ru")
    h = hashlib.sha256()
    for f in sorted(st.facts(), key=lambda f: f.id):
        h.update(json.dumps([f.id, f.table, f.kind.value, f.text, f.status.value, dict(f.data), f.affects_numbers], ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
    h.update(json.dumps(st.answers(), ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
    fp = h.hexdigest()[:16]
    _FP_CACHE[str(root)] = (stamp, fp)
    return fp


_FP_PARTS: dict[str, tuple[Any, list[tuple[str, str, str]], dict[Any, str]]] = {}


def tables_fp(root: Path, sql: str, dialect: str) -> str:
    """Отпечаток знаний о таблицах одного запроса: что о них найдено и решено человеком, связи между ними и полнота изучения.
    Знания о других таблицах (и связи с ними) сюда не входят: изучение новой таблицы не делает прежние результаты устаревшими."""
    import hashlib

    from analyst.service import learn_svc as ls

    names = ls.tables_of(sql, dialect)
    if names is None:
        return knowledge_fp(root)  # запрос не разобрался: какие таблицы он читает, неизвестно
    whole = knowledge_fp(root)
    st = ls.state(root)["tables"]
    stamp = (whole, tuple(sorted((t, r["state"]) for t, r in st.items())))
    hit = _FP_PARTS.get(str(root))
    if hit is None or hit[0] != stamp:
        parts: list[tuple[str, str, str]] = []
        if has_knowledge(root):
            kn = KnowledgeStore(root, KnowledgeMode.CONFIRMED, "ru")
            for f in sorted(kn.facts(), key=lambda f: f.id):
                data = json.dumps(dict(f.data), ensure_ascii=False, sort_keys=True, default=str)
                parts.append((f.table, data, json.dumps([f.id, f.kind.value, f.text, f.status.value, f.affects_numbers], ensure_ascii=False)))
            for qid, a in sorted(kn.answers().items()):
                parts.append((str(a.get("table") or ""), json.dumps(a, ensure_ascii=False, sort_keys=True, default=str), qid))
        hit = (stamp, parts, {})
        _FP_PARTS[str(root)] = hit
    known = {p[0] for p in hit[1]} | set(st)
    mine = frozenset(ls.resolve(names, known))
    if mine not in hit[2]:
        others = known - mine
        h = hashlib.sha256()
        for table, data, rest in hit[1]:
            if table in mine and not ls._mentions(data, others):  # noqa: SLF001
                h.update((table + data + rest).encode("utf-8"))
        h.update(json.dumps(sorted((t, st[t]["state"]) for t in mine if t in st and st[t]["state"] == "partial")).encode("utf-8"))
        hit[2][mine] = h.hexdigest()[:16]
    return hit[2][mine]


def question_count(root: Path) -> int:
    return len(open_questions(root))


def data_until(root: Path, source: str | None = None) -> str | None:
    """Точная последняя дата данных («ГГГГ-ММ-ДД») или None: считает ядро (`KnowledgeStore.data_until`), огрублённого значения здесь нет.
    С `source` — по таблицам этого источника, без — по всем."""
    st = store(root)
    if st is None:
        return None
    if source is None:
        return st.data_until()
    owners = _owners(root)
    ends = [d for t, o in owners.items() if o == source and (d := st.data_until(t))]
    return max(ends) if ends else None


# --- образ для окна ----------------------------------------------------------------------------------------------


def _owner_of(root: Path, doc: dict[str, Any], table: str) -> str:
    scan = root / ".local" / "scan.json"
    if scan.is_file():
        try:
            owner = json.loads(scan.read_text(encoding="utf-8")).get(table)
            if owner:
                return owner
        except ValueError:
            pass
    pg = [e["id"] for e in sv.entries(doc) if e.get("type") == "postgres"]
    return pg[0] if pg else "local"


CHECK_WORDS = ("distinct_rows", "unique", "shape_model_check")  # внутренние названия проверок знаний: человеку они называются словами


def _basis(evidence: Any) -> str:
    parts: list[str] = []
    for e in evidence or ():
        label = T(_BASIS[str(e.get("by", ""))]) if str(e.get("by", "")) in _BASIS else str(e.get("by", ""))
        check = e.get("check")
        detail = e.get("basis") or e.get("note") or (T(f"s_check_word_{check}") if check in CHECK_WORDS else check) or ""
        parts.append(f"{label}: {detail}" if detail else label)
    return "; ".join(dict.fromkeys(parts)) or T("s_knowledge_svc_001")


def _human(root: Path, text: str) -> str:
    from analyst.service import analyses as an

    return an.human_text(root, text)


def fact_uses(root: Path) -> dict[str, int] | None:
    """Сколько шагов анализов опирается на каждое знание: по сохранённым результатам (то, чем пользовались проверки). Результатов нет — None."""
    from analyst.service import analyses as an

    counts: dict[str, int] = {}
    seen = 0
    for aid in an.list_ids(root):
        try:
            doc = an.load(root, aid)
        except ServiceError:
            continue
        for st in doc["steps"]:
            if st.get("kind") != "sql":
                continue
            run = an.read_run(root, aid, st["id"])
            if not run or run.get("error"):
                continue
            seen += 1
            for fid in {i for f in run.get("findings", []) for i in ((f.get("evidence") or {}).get("facts") or [])}:
                counts[fid] = counts.get(fid, 0) + 1
    return counts if seen else None


def fact_view(root: Path, doc: dict[str, Any], f: Any, uses: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "id": f.id, "source": _owner_of(root, doc, f.table), "table": _human(root, f.table), "kind": f.kind.value, "text": _human(root, f.text),
        "status": f.status.value, "basis": _human(root, _basis(f.evidence)), "affectsNumbers": bool(f.affects_numbers),
        **({"uses": uses.get(f.id, 0)} if uses is not None else {}),
    }


def _option_ids(q: Any) -> list[str]:
    return list(q.option_ids) if q.option_ids else [str(i) for i in range(len(q.question.options))]


def answer_changes(st: KnowledgeStore, entry: dict[str, Any]) -> list[str]:
    """Что изменилось в знаниях от ответа: готовые фразы на языке программы."""
    texts = {f.id: f.text for f in st.facts()}
    out = []
    for op in entry.get("effects", ()):
        kind = op.get("op")
        text = texts.get(op.get("fact"), "") or (i18n.render_stored(op["text"]) if op.get("text") else str(op.get("fact", "")))
        if kind in ("confirm", "reject", "edit", "add"):
            out.append(str(T(f"s_ans_{kind}", text=text)))
    return out


def question_view(q: Any, st: KnowledgeStore | None = None, answer: dict[str, Any] | None = None, previous: str | None = None,
                  root: Path | None = None) -> dict[str, Any]:
    ids = _option_ids(q)
    h = (lambda t: _human(root, t)) if root is not None else (lambda t: t)
    out: dict[str, Any] = {
        "id": q.id, "text": h(q.question.text), "basis": h(q.why), "affects": h(q.question.affects),
        "options": [{"id": oid, "label": h(str(label)), **({"freeText": True} if oid in q.free_text else {})} for oid, label in zip(ids, q.question.options, strict=False)],
    }
    if answer is not None and st is not None:
        out["answer"] = {"option": answer["option"], "label": answer.get("label", ""), **({"note": answer["note"]} if answer.get("note") else {}),
                         "at": answer.get("at", ""), "changed": answer_changes(st, answer)}
    if previous:
        out["previous"] = previous
    return out


def listing(root: Path, doc: dict[str, Any], search: str | None) -> dict[str, Any]:
    st = store(root)
    if st is None:
        return {"facts": [], "questions": []}
    needle = (search or "").strip().lower()
    order = {k: i for i, k in enumerate(FactKind)}
    facts = sorted(st.facts(), key=lambda f: (f.table, order[f.kind], f.id))
    if needle:
        facts = [f for f in facts if needle in f.text.lower() or needle in f.table.lower()]
    saved = st.answers()
    open_q = list(st.questions())
    open_ids = {q.id for q in open_q}
    cancelled = _cancelled(root)
    questions = [question_view(q, st, None, saved[q.id].get("label") if q.id in saved else cancelled.get(q.id), root) for q in open_q]
    for q in st._questions:  # noqa: SLF001 - отвеченные вопросы тоже показываются, их можно изменить или отменить
        a = saved.get(q.id)
        if a is not None and q.id not in open_ids and st._answer_valid(a):  # noqa: SLF001
            questions.append(question_view(q, st, a, None, root))
    uses = fact_uses(root)
    return {"facts": [fact_view(root, doc, f, uses) for f in facts], "questions": questions}


def _owners(root: Path) -> dict[str, str]:
    p = root / ".local" / "scan.json"
    if p.is_file():
        try:
            return dict(json.loads(p.read_text(encoding="utf-8")))
        except ValueError:
            return {}
    return {}


def forget_tables(root: Path, tables: set[str]) -> None:
    """Источник убран: знания о его таблицах и вопросы по ним уходят вместе с ним."""
    auto = root / "knowledge" / "auto"
    for t in tables:
        (auto / f"{t}.json").unlink(missing_ok=True)
    qfile = root / "knowledge" / "questions.json"
    if qfile.is_file():
        data = json.loads(qfile.read_text(encoding="utf-8"))
        data["questions"] = [q for q in data.get("questions", []) if q.get("table") not in tables]
        qfile.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf8")
    owners = _owners(root)
    if owners:
        (root / ".local" / "scan.json").write_text(json.dumps({t: o for t, o in owners.items() if t not in tables}, ensure_ascii=False), encoding="utf-8")


# --- изучение ---------------------------------------------------------------------------------------------------


def _columns_of(f: Any) -> set[str]:
    d = f.data
    cols: set[str] = set()
    for key in (F.COLUMN, F.UNIT_COLUMN):
        if d.get(key):
            cols.add(f"{f.table}.{d[key]}")
    for key in (F.COLUMNS, F.FROM):
        cols |= {f"{f.table}.{c}" for c in d.get(key, ())}
    if d.get(F.TO):
        cols |= {f"{d[F.TO]}.{c}" for c in d.get(F.TO_COLUMNS, ())}
    return cols


def drop_hidden(learned: Any, hidden: set[str]) -> int:
    """Скрытая колонка не должна оставить следов в знаниях: ни значений кодов, ни границ дат."""
    if not hidden:
        return 0
    lowered = {h.lower() for h in hidden}
    dropped = 0
    for out in learned.tables.values():
        keep = []
        for f in out.facts:
            if {c.lower() for c in _columns_of(f)} & lowered:
                dropped += 1
            else:
                keep.append(f)
        out.facts = keep
    return dropped


def scrub_hidden(root: Path, tables: set[str], hidden: set[str]) -> bool:
    """То же для знаний, уже лежащих на диске: факты о скрытых колонках и вопросы только по ним. True — что-то убрано."""
    from analyst.knowledge.model import fact_from_json

    gone: set[str] = set()
    for t in tables:
        path = root / "knowledge" / "auto" / f"{t}.json"
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        bad = {f["id"] for f in doc.get("facts", []) if {c.lower() for c in _columns_of(fact_from_json(t, f))} & hidden}
        if bad:
            write_json_atomic(path, {**doc, "facts": [f for f in doc["facts"] if f["id"] not in bad]})
            gone |= bad
    qfile = root / "knowledge" / "questions.json"
    if gone and qfile.is_file():
        data = json.loads(qfile.read_text(encoding="utf-8"))
        data["questions"] = [q for q in data.get("questions", []) if not q.get("facts") or not set(q["facts"]) <= gone]
        write_json_atomic(qfile, data)
    return bool(gone)


# --- решения человека --------------------------------------------------------------------------------------------


def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return repr(v)
    return json.dumps(str(v), ensure_ascii=False)


def _inline(d: dict[str, Any]) -> str:
    return "{ " + ", ".join(f"{k} = {_toml_value(v)}" for k, v in d.items() if not isinstance(v, dict | list)) + " }"


HUMAN = "knowledge/human.toml"


def _human_text(root: Path, block: str) -> dict[str, str | None]:
    """Решение человека дописывается в human.toml через историю проекта, поэтому его можно отменить."""
    from analyst.knowledge.store import HUMAN_TEMPLATE

    current = pj.files_of(root).read(HUMAN)
    return {HUMAN: (current if current is not None else HUMAN_TEMPLATE) + block}


def resolve(ctx: Context, root: Path, doc: dict[str, Any], fact_id: str, action: str, text: str | None) -> dict[str, Any]:
    st = store(root, KnowledgeMode.AUTO)
    if st is None:
        raise ServiceError("not_found", T("s_knowledge_svc_005"))
    target = next((f for f in st.facts() if f.id == fact_id), None)
    if target is None:
        raise ServiceError("not_found", T("s_knowledge_svc_006"))
    fp = st._records[target.table].fingerprint  # noqa: SLF001
    if action in ("confirm", "reject"):
        block = f'\n[[{action}]]\nfact = {_toml_value(fact_id)}\nnote = ""\nfingerprint = {_toml_value(fp)}\nat = {_toml_value(now())}\n'
        label = T("s_knowledge_svc_007") if action == "confirm" else T("s_knowledge_svc_008")
    else:
        if not text or not text.strip():
            raise ServiceError("bad_request", T("s_knowledge_svc_009"))
        block = f'\n[[edit]]\nfact = {_toml_value(fact_id)}\ntext = {_toml_value(text.strip())}\nfingerprint = {_toml_value(fp)}\nat = {_toml_value(now())}\n'
        label = T("s_knowledge_svc_010")
    was = pj.trust_store(ctx).is_trusted(root)
    pj.files_of(root).apply(_human_text(root, block), label, now())
    pj.trust_store(ctx).refresh_if(root, was)
    ctx.emit({"type": "knowledge.changed", "project": str(root), "source": _owner_of(root, doc, target.table)})
    new = store(root)
    assert new is not None
    return fact_view(root, doc, next(f for f in new.facts() if f.id == fact_id), fact_uses(root))


def answer(ctx: Context, root: Path, doc: dict[str, Any], question: str, option: str, note: str = "") -> int:
    """Ответ человека (KnowledgeStore.answer). Возвращает, сколько шагов и плиток стали устаревшими; пересчёта нет."""
    st = store(root)
    if st is None or not any(q.id == question for q in st._questions):  # noqa: SLF001
        raise ServiceError("not_found", T("s_knowledge_svc_011"))
    before = stale_items(root)
    was = pj.trust_store(ctx).is_trusted(root)
    q0 = next(x for x in st._questions if x.id == question)  # noqa: SLF001
    if option in q0.free_text and not note.strip():
        raise ServiceError("bad_request", T("s_ans_need_text"))
    try:
        st.answer(question, option, note)
    except ValueError:
        raise ServiceError("bad_request", T("s_knowledge_svc_012")) from None
    pj.trust_store(ctx).refresh_if(root, was)
    _set_cancelled(root, question, None)
    q = next(x for x in st._questions if x.id == question)  # noqa: SLF001
    ctx.emit({"type": "knowledge.changed", "project": str(root), "source": _owner_of(root, doc, q.table)})
    return len(stale_items(root) - before)


def _cancelled_path(root: Path) -> Path:
    return root / ".local" / "cancelled_answers.json"


def _cancelled(root: Path) -> dict[str, str]:
    p = _cancelled_path(root)
    if p.is_file():
        try:
            return dict(json.loads(p.read_text(encoding="utf-8")))
        except ValueError:
            return {}
    return {}


def _set_cancelled(root: Path, question: str, label: str | None) -> None:
    data = _cancelled(root)
    if label:
        data[question] = label
    else:
        data.pop(question, None)
    p = _cancelled_path(root)
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def unanswer(ctx: Context, root: Path, doc: dict[str, Any], question: str) -> int:
    st = store(root)
    if st is None:
        raise ServiceError("not_found", T("s_knowledge_svc_011"))
    before = stale_items(root)
    was = pj.trust_store(ctx).is_trusted(root)
    label = (st.answers().get(question) or {}).get("label")
    if not st.unanswer(question):
        raise ServiceError("not_found", T("s_ans_no_answer"))
    pj.trust_store(ctx).refresh_if(root, was)
    _set_cancelled(root, question, label)  # отменённый ответ виден в вопросе как previous
    ctx.emit({"type": "knowledge.changed", "project": str(root), "source": "local"})
    return len(stale_items(root) - before)


def stale_items(root: Path) -> set[tuple[str, str, str]]:
    """Шаги и плитки, у которых есть результат и он устарел."""
    from analyst.service import analyses as an
    from analyst.service import dashboards as dsh

    out: set[tuple[str, str, str]] = set()
    for aid in an.list_ids(root):
        try:
            doc = an.load(root, aid)
            g = an.graph(root, doc)
        except ServiceError:
            continue
        memo: dict[str, bool] = {}
        for st in doc["steps"]:
            if st.get("kind") == "sql" and an.read_run(root, aid, st["id"]) is not None and an.is_stale(root, doc, st, g, memo):
                out.add(("step", aid, st["id"]))
    for did in dsh.ids(root):
        try:
            dash = dsh.load(root, did)
        except ServiceError:
            continue
        for tile in dash["tiles"]:
            try:
                if dsh.status(root, dash, tile)["stale"]:
                    out.add(("tile", did, tile["id"]))
            except ServiceError:
                continue
    return out
