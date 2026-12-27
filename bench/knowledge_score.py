"""Полнота автоматических знаний: сколько истинного нашло изучение базы, сколько ложного, сколько оставило вопросом.

`python -m bench knowledge-score [--set папка] [--source имя]` читает проекты из `<projects>/<источник>` (их готовит
`python -m bench prepare`) и список истинных фактов `<набор>/truth/<источник>.json`. Список знает, что заложено в
базы, поэтому лежит рядом с эталонами и ядру с агентом не показывается.

Каждый пункт списка получает один исход:
  found     — есть утверждение программы (статус «предположение», «проверено» или «подтверждено»), совпавшее с пунктом;
  wrong     — программа утверждает другое о том же (например, главной названа не та дата);
  asked     — утверждения нет или оно неверное, но программа задала человеку вопрос про это место;
  missed    — ничего нет.
Ложным считается утверждение программы, которое противоречит данным или списку: ключ с повторами (проверяется
запросом к базе), связь на неуникальную колонку, не та главная дата, значение кода с другим смыслом, утверждение из
списка `false`. Утверждения, которые не удалось ни подтвердить, ни опровергнуть, перечисляются как «не разобрано»
(их разбирает человек и дописывает в `accepted` или `false`).

Утверждение «найдено, но с неверным смыслом» считается и в «ложных», и в исходе пункта «wrong».

Правила оценки (записаны до замеров; их же текст лежит в каждом `truth/<источник>.json`, поле `scoring_rules`):
  1. Главная дата справочника. Для таблицы-справочника (клиенты, водители, аптеки, тарифы, прайс, курсы: у пункта `"reference": true`)
     находкой считается дата, найденная как дата с ЛЮБОЙ ролью. Для таблиц событий (заказы, поездки, движения, остатки) главная дата
     по-прежнему обязательна: другая главная дата — «неверно», а в «ложных» утверждение о главной дате не тот колонке.
  2. Утверждения, подтверждённые или добавленные человеком (статус «подтверждено»), в разбор «ложных» и «не разобрано» не идут:
     оценивается изучение, а не правки человека.
  3. «Похоже на цену или ставку: не суммируется» верно для цен и ставок (пункты вида `nonadditive` и записи `accepted`); та же
     пометка на сумме или количестве была бы ложной.
  5. Дробная единица («сотая доля основной», тиыны): верна у колонок с именем-подсказкой и множителем; у пункта может быть `factor`.
  6. Часть набора («копия части таблицы X»): верна, если таблица действительно копия части X (пункт `table_copy`); иначе ложна.
  7. Значения идентификаторов (номера кузова) и месяцы срока годности как «код» ложны; номера кузова — ещё и утечка значений.
  8. Проверка «показанные значения»: ни одно значение, показанное в знаниях (коды, значения единиц), не встречается меньше чем
     в 5 строках таблицы (`rare_shown_values`); отдельная от остальной оценки.
  9. Края периода: колонка с ролью `valid_from` (начало) или `valid_to` (конец), у которой в знании названа парная колонка, а парная колонка
     названа в ответ тем же знанием, — действительно край периода. Это более точный ответ, чем «главная»/«другая дата»: у пункта
     «главная дата» засчитывается начало периода, у пункта «другая дата» — конец периода.
 10. Единица, названная по имени колонки (процент у `*_pct`, километр у `km`, литр у `liters`, час у `hours`, килограмм у `kg`), верна,
     если подсказка в имени колонки есть и единица ей соответствует (UNIT_HINTS); единица без подсказки в имени остаётся неразобранной.
 11. Связь «код повторяется по периодам» (`versioned_by`) к таблице, у которой период назван краями (`valid_from`/`valid_to` с парой), верна:
     цель действительно таблица периодов. К таблице событий и измерений (без краёв периода) связь остаётся неразобранной или ложной по списку.
  4. Связь с версиями по периодам («код повторяется по периодам»): верна, если справочник версий действительно содержит коды по
     датам (записи `accepted`); связь с колонкой, которая кодом не является, ложна (записи `false`).
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from analyst.contracts import Fact, FactKind, FactStatus, KnowledgeMode
from analyst.knowledge.store import KnowledgeStore

CLAIM = (FactStatus.ASSUMED, FactStatus.VERIFIED, FactStatus.CONFIRMED)


def _cols(x: Any) -> frozenset[str]:
    return frozenset(str(c).lower() for c in (x or ()))


def _tbl(t: str) -> str:
    return t if "." in t else f"public.{t}"


def _norm_sql(s: str) -> str:
    return re.sub(r"\s+", "", s.lower())


def fact_matches(spec: dict[str, Any], f: Fact) -> bool:
    """Совпадает ли утверждение программы с описанием из списка."""
    t = spec["t"]
    d = f.data
    if f.table != _tbl(spec.get("table", f.table)):
        return False
    if t == "key":
        return f.kind in (FactKind.KEY, FactKind.GRAIN) and _cols(d.get("columns")) == _cols(spec["columns"])
    if t in ("relation", "relation_from"):
        if f.kind is not FactKind.RELATION or _cols(d.get("from")) != _cols(spec["from"]):
            return False
        if t == "relation_from":
            return "to" not in spec or d.get("to") == _tbl(spec["to"])
        return d.get("to") == _tbl(spec["to"]) and _cols(d.get("to_columns")) == _cols(spec["to_columns"])
    if t in ("date_main", "date_other"):
        want = "main" if t == "date_main" else "other"
        return f.kind is FactKind.DATE and str(d.get("column", "")).lower() == spec["column"] and str(d.get("role", "")).lower() == want
    if t == "date_any":
        return f.kind is FactKind.DATE and str(d.get("column", "")).lower() == spec["column"]
    if t == "code":
        return f.kind is FactKind.CODE and str(d.get("column", "")).lower() == spec["column"]
    if t == "unit":
        if f.kind is not FactKind.UNIT or str(d.get("column", "")).lower() != spec["column"]:
            return False
        return "factor" not in spec or d.get("factor") == spec["factor"]
    if t == "table_copy":
        return f.kind is FactKind.TABLE and d.get("copy_of") == _tbl(spec["of"])
    if t == "measure":
        return f.kind is FactKind.MEASURE and spec["column"] in (str(d.get("name", "")).lower(), str(d.get("sql", "")).lower())
    if t == "rule":
        return f.kind is FactKind.RULE and _norm_sql(str(d.get("sql_condition", ""))) == _norm_sql(spec["sql_condition"])
    raise ValueError(f"неизвестный вид пункта: {t}")


UNIT_HINTS = {"pct": "процент", "percent": "процент", "km": "километр", "liters": "литр", "liter": "литр", "kg": "килограмм",
              "hours": "час", "minutes": "минут", "mins": "минут", "ms": "миллисекунд", "mb": "мегабайт", "ha": "гектар",
              "m3": "кубометр", "t": "тонн"}


def unit_is_hinted(f: Fact) -> bool:
    """Единица в знании соответствует подсказке в имени колонки (правило 10)."""
    if f.kind is not FactKind.UNIT or not f.data.get("unit") or f.data.get("unit_column"):
        return False
    unit = str(f.data["unit"]).lower()
    return any(tok in UNIT_HINTS and unit.startswith(UNIT_HINTS[tok]) for tok in re.split(r"[_\W]+", str(f.data.get("column", "")).lower()))


def period_edge(f: Fact, claims: list[Fact]) -> str | None:
    """'start' или 'end', если колонка — край периода, и парная колонка подтверждает это знанием (правило 9)."""
    role = str(f.data.get("role", ""))
    pair = str(f.data.get("pair", "")).lower()
    if f.kind is not FactKind.DATE or role not in ("valid_from", "valid_to") or not pair:
        return None
    back = {"valid_from": "valid_to", "valid_to": "valid_from"}[role]
    ok = any(g.kind is FactKind.DATE and g.table == f.table and str(g.data.get("column", "")).lower() == pair
             and str(g.data.get("role", "")) == back and str(g.data.get("pair", "")).lower() == str(f.data.get("column", "")).lower()
             for g in claims)
    return ("start" if role == "valid_from" else "end") if ok else None


def _nonadditive(f: Fact) -> bool:
    a = str(f.data.get("additive", "")).lower()
    return a.startswith("не") or "не по" in a or a in ("no", "false")


def _code_ok(spec: dict[str, Any], claims: list[Fact]) -> tuple[bool, bool]:
    """(найдено, неверный смысл). Смысл значений берётся из справочника или из отбора в .sql."""
    facts = [f for f in claims if fact_matches(spec, f)]
    if not facts:
        return False, False
    want = spec.get("meaning")
    if not want:
        return True, False
    f = facts[0]
    values = {str(k): str(v) for k, v in (f.data.get("values") or {}).items()}
    rules = [_norm_sql(str(r.data.get("sql_condition", ""))) for r in claims if r.kind is FactKind.RULE and r.table == f.table]
    ok = True
    wrong = False
    for val, meaning in want.items():
        got = values.get(val, "")
        alt = any(_norm_sql(a) in rules for a in spec.get("or_rule", ()))
        if not got and not alt:
            ok = False
        elif got and meaning and not _words_overlap(got, meaning):
            wrong = True
    return ok and not wrong, wrong


def _words_overlap(a: str, b: str) -> bool:
    ta = {w[:5] for w in re.findall(r"\w+", a.lower())}
    tb = {w[:5] for w in re.findall(r"\w+", b.lower())}
    return bool(ta & tb)


@dataclass
class ItemResult:
    id: str
    category: str
    what: str
    outcome: str  # found | wrong | asked | missed
    asked: bool = False
    scope: str = "declared"  # beyond — то, что описанное изучение и не обещало найти (копии таблиц, пустые колонки)


@dataclass
class SourceScore:
    source: str
    items: list[ItemResult] = field(default_factory=list)
    false_claims: list[dict[str, str]] = field(default_factory=list)
    unclassified: list[dict[str, str]] = field(default_factory=list)
    claims: int = 0
    questions: int = 0
    rare_values: list[dict[str, Any]] = field(default_factory=list)  # показанные значения, встречающиеся меньше чем в 5 строках

    def by_category(self) -> dict[str, Counter]:
        out: dict[str, Counter] = {}
        for it in self.items:
            out.setdefault(it.category, Counter())[it.outcome] += 1
        return out


def _question_hits(store: KnowledgeStore, spec: dict[str, Any] | None, facts: dict[str, Fact]) -> bool:
    if not spec:
        return False
    for q in store.questions():
        for fid in q.facts or ():
            f = facts.get(fid)
            if f is None or f.table != _tbl(spec["table"]):
                continue
            if spec.get("kind") and f.kind.value != spec["kind"]:
                continue
            col = spec.get("column")
            if col and col not in {str(f.data.get("column", "")).lower(), str(f.data.get("name", "")).lower()}:
                continue
            return True
    return False


async def _unique_check(dsn: str, table: str, columns: list[str]) -> bool | None:
    import asyncpg

    try:
        conn = await asyncio.wait_for(asyncpg.connect(dsn), 10)
    except (OSError, asyncio.TimeoutError):
        return None
    try:
        cols = ", ".join(f'"{c}"' for c in columns)
        row = await conn.fetchrow(f"select count(*) n, count(distinct ({cols})) d from {table}")
        return bool(row["n"] == row["d"])
    finally:
        await conn.close()


def score_source(project: Path, truth: dict[str, Any], *, dsn: str | None = None, mode: KnowledgeMode = KnowledgeMode.AUTO) -> SourceScore:
    store = KnowledgeStore(project, mode)
    all_facts = list(store.facts())
    facts = {f.id: f for f in all_facts}
    claims = [f for f in all_facts if f.status in CLAIM and f.kind is not FactKind.TABLE]
    res = SourceScore(truth["source"], claims=len(claims), questions=len(store.questions()))
    used: set[str] = set()
    for item in truth["items"]:
        spec = item["match"]
        t = spec["t"]
        outcome = "missed"
        if t == "code":
            ok, wrong = _code_ok(spec, claims)
            for f in claims:
                if fact_matches(spec, f):
                    used.add(f.id)
            outcome = "found" if ok else ("wrong" if wrong else "missed")
            if not ok and not wrong and any(fact_matches({**spec, "t": "code"}, f) for f in claims):
                outcome = "partial"  # значения перечислены, смысла нет
        elif t == "nonadditive":
            hit = [f for f in claims if f.kind is FactKind.MEASURE and fact_matches({**spec, "t": "measure"}, f)]
            outcome = "found" if any(_nonadditive(f) for f in hit) else ("wrong" if hit else "missed")
            used.update(f.id for f in hit)
        elif t == "text_any":
            hit = [f for f in claims if re.search(spec["regex"], f.text, re.I)]
            used.update(f.id for f in hit)
            outcome = "found" if hit else "missed"
        elif t == "table_copy":
            hit = [f for f in all_facts if fact_matches(spec, f)]
            used.update(f.id for f in hit)
            outcome = "found" if hit else "missed"
        elif t == "rejected_key":
            hit = [f for f in all_facts if f.status is FactStatus.REJECTED and fact_matches({**spec, "t": "key"}, f)]
            outcome = "found" if hit else "missed"
        elif t == "date_main" and spec.get("reference"):
            hit = [f for f in claims if fact_matches({**spec, "t": "date_any"}, f)]
            used.update(f.id for f in hit)
            outcome = "found" if hit else "missed"
        elif t in ("date_main", "date_other"):
            edge = "start" if t == "date_main" else "end"  # правило 9
            hit = [f for f in claims if fact_matches(spec, f)
                   or (f.kind is FactKind.DATE and f.table == _tbl(spec["table"]) and str(f.data.get("column", "")).lower() == spec["column"]
                       and period_edge(f, claims) == edge)]
            used.update(f.id for f in hit)
            if hit:
                outcome = "found"
            elif t == "date_main" and any(f.kind is FactKind.DATE and f.table == _tbl(spec["table"]) and str(f.data.get("role")) == "main" for f in claims):
                outcome = "wrong"
            else:
                any_hit = [f for f in claims if fact_matches({**spec, "t": "date_any"}, f)]
                used.update(f.id for f in any_hit)
                outcome = "wrong" if any_hit else "missed"
        else:
            hit = [f for f in claims if fact_matches(spec, f)]
            used.update(f.id for f in hit)
            outcome = "found" if hit else "missed"
        asked = _question_hits(store, item.get("ask"), facts)
        if outcome in ("missed", "wrong", "partial") and asked:
            outcome = "asked"
        res.items.append(ItemResult(item["id"], item["category"], item["what"], outcome, asked, item.get("scope", "declared")))
    # --- ложные и неразобранные утверждения
    accepted = truth.get("accepted", [])
    false_specs = truth.get("false", [])
    main_truth = {_tbl(i["match"]["table"]): i["match"]["column"] for i in truth["items"] if i["match"]["t"] == "date_main"}
    copies_ok = [s for s in [*(i["match"] for i in truth["items"]), *accepted] if s["t"] == "table_copy"]
    for f in all_facts:
        if f.kind is FactKind.TABLE and f.data.get("copy_of") and f.status in CLAIM and not any(fact_matches(s, f) for s in copies_ok):
            res.false_claims.append({"id": f.id, "kind": "table", "table": f.table, "text": f.text[:140], "why": "не копия части"})
    for f in claims:
        label = {"id": f.id, "kind": f.kind.value, "table": f.table, "text": f.text[:140]}
        if any(fact_matches(s, f) for s in false_specs):
            res.false_claims.append({**label, "why": "в списке ложных"})
            continue
        if f.kind is FactKind.DATE and str(f.data.get("role")) == "main" and f.table in main_truth and str(f.data.get("column")).lower() != main_truth[f.table]:
            res.false_claims.append({**label, "why": f"главная дата — {main_truth[f.table]}"})
            continue
        if f.kind in (FactKind.KEY, FactKind.GRAIN) and dsn:
            uniq = asyncio.run(_unique_check(dsn, f.table, [str(c) for c in f.data.get("columns", ())]))
            if uniq is False:
                res.false_claims.append({**label, "why": "в данных есть повторы"})
                continue
        if f.id in used or any(fact_matches(s, f) for s in accepted):
            continue
        if unit_is_hinted(f):
            continue  # правило 10
        if f.kind is FactKind.RELATION and f.data.get("versioned_by") and any(
                g.kind is FactKind.DATE and g.table == str(f.data.get("to")) and period_edge(g, claims) for g in claims):
            continue  # правило 11
        if f.status is FactStatus.CONFIRMED:
            continue  # слой человека не оценивается
        if f.kind in (FactKind.KEY, FactKind.GRAIN):
            continue  # единственность подтверждена данными, лишний ключ не ошибка
        if f.kind is FactKind.CODE:
            res.unclassified.append(label)
            continue
        res.unclassified.append(label)
    return res


def load_truth(set_root: Path, source: str) -> dict[str, Any]:
    return json.loads((set_root / "truth" / f"{source}.json").read_text(encoding="utf-8"))


def summarize(scores: list[SourceScore]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for s in scores:
        cats = {c: dict(n) for c, n in s.by_category().items()}
        total = Counter(it.outcome for it in s.items)
        out[s.source] = {
            "items": len(s.items),
            "outcomes": dict(total),
            "found_share": round(total["found"] / len(s.items), 3) if s.items else None,
            "claims": s.claims,
            "false_claims": s.false_claims,
            "unclassified": s.unclassified,
            "questions": s.questions,
            "rare_shown_values": s.rare_values,
            "by_category": cats,
            "by_scope": {sc: {"items": sum(1 for i in s.items if i.scope == sc),
                              "found": sum(1 for i in s.items if i.scope == sc and i.outcome == "found")}
                         for sc in sorted({i.scope for i in s.items})},
            "misses": [
                {"id": i.id, "category": i.category, "what": i.what, "outcome": i.outcome} for i in s.items if i.outcome != "found"
            ],
        }
    return out


def render(summary: dict[str, Any]) -> str:
    L = ["# Полнота автоматических знаний", ""]
    L.append("| База | Пунктов | найдено | неверно | оставлено вопросом | частично | пропущено | утверждений | ложных | не разобрано | значений реже 5 строк |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for src, s in summary.items():
        o = s["outcomes"]
        L.append(f"| {src} | {s['items']} | {o.get('found', 0)} | {o.get('wrong', 0)} | {o.get('asked', 0)} | "
                 f"{o.get('partial', 0)} | {o.get('missed', 0)} | {s['claims']} | {len(s['false_claims'])} | {len(s['unclassified'])} | {len(s['rare_shown_values'])} |")
    L.append("")
    for src, s in summary.items():
        L.append(f"## {src}")
        L.append("")
        L.append("| Вид | " + " | ".join(("found", "wrong", "asked", "partial", "missed")) + " |")
        L.append("|---|---|---|---|---|---|")
        for cat, n in sorted(s["by_category"].items()):
            L.append(f"| {cat} | " + " | ".join(str(n.get(k, 0)) for k in ("found", "wrong", "asked", "partial", "missed")) + " |")
        L.append("")
        L.append("В пределах заявленного изучения / вне его: " + ", ".join(
            f"{sc} {v['found']} из {v['items']}" for sc, v in s["by_scope"].items()))
        L.append("")
        for m in s["misses"]:
            L.append(f"- {m['outcome']}: [{m['category']}] {m['what']}")
        for f in s["false_claims"]:
            L.append(f"- ЛОЖНОЕ: {f['text']} ({f['why']})")
        for u in s["unclassified"]:
            L.append(f"- не разобрано: {u['kind']} {u['text']}")
        L.append("")
    return "\n".join(L)


MIN_ROWS_SHOWN = 5


async def _count_rows(dsn: str, items: list[tuple[str, str, str]]) -> dict[tuple[str, str, str], int | None]:
    import asyncpg

    out: dict[tuple[str, str, str], int | None] = {}
    try:
        conn = await asyncio.wait_for(asyncpg.connect(dsn), 10)
    except (OSError, asyncio.TimeoutError):
        return {k: None for k in items}
    try:
        for table, col, val in items:
            try:
                out[(table, col, val)] = int(await conn.fetchval(f'select count(*) from {table} where "{col}"::text = $1', val))
            except Exception:  # noqa: BLE001 - колонки уже нет и т. п.
                out[(table, col, val)] = None
    finally:
        await conn.close()
    return out


def rare_shown_values(project: Path, dsn: str | None = None, mode: KnowledgeMode = KnowledgeMode.AUTO,
                      min_rows: int = MIN_ROWS_SHOWN) -> list[dict[str, Any]]:
    """Значения, показанные в знаниях (коды, значения единиц), которые встречаются меньше чем в `min_rows` строках.

    Сначала берутся числа из самого знания (`counts`), недостающие считаются запросом к базе. Если посчитать нечем, значение
    считается непроверенным и в нарушения не входит (его число помечено None)."""
    store = KnowledgeStore(project, mode)
    shown: list[tuple[str, str, str, int | None]] = []
    for f in store.facts():
        if f.status is FactStatus.REJECTED:
            continue
        col = str(f.data.get("column", ""))
        if f.kind is FactKind.CODE:
            counts = {str(k): v for k, v in (f.data.get("counts") or {}).items()}
            for v in (f.data.get("values") or {}):
                if str(v) == "NULL":
                    continue
                shown.append((f.table, col, str(v), counts.get(str(v))))
        elif f.kind is FactKind.UNIT and f.data.get("unit_column"):
            for v in f.data.get("values") or ():
                shown.append((f.table, str(f.data["unit_column"]), str(v), None))
    missing = [(t, c, v) for t, c, v, n in shown if n is None]
    counted = asyncio.run(_count_rows(dsn, missing)) if (missing and dsn) else {}
    bad = []
    for t, c, v, n in shown:
        n = n if n is not None else counted.get((t, c, v))
        if n is not None and n < min_rows:
            bad.append({"table": t, "column": c, "value": v, "rows": n})
    return bad
