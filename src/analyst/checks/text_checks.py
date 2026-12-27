"""Проверки по тексту SQL и знаниям (шаг 1). К данным они не ходят.

Каждая функция получает разобранную модель запроса и сам запрос и возвращает одну находку.
Правило: без доказательства из данных не выше предупреждения (кроме Ч-09 и Ч-12, где
запрет ставит подтверждённое знание или признак обрезки от исполнителя).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope, ScopeType

from analyst.checks.know import is_not_over_time
from analyst.text import M
from analyst.checks import answers, row_dups
from analyst.knowledge.answers import question_id
from analyst.checks.know import MIXED_UNITS_KIND
from analyst.checks.temporal import limited, temporal_info
from analyst.checks.model import (
    Model,
    Origin,
    Pred,
    conjuncts,
    conjuncts_nnf,
    param_name,
    params_in,
    unwrap_column,
    walk_level,
)
from analyst.knowledge import fields as F
from analyst.contracts import (
    CheckRequest,
    CheckState,
    DateRange,
    FactKind,
    FactStatus,
    Finding,
)

_MONEY_NAME = re.compile(
    r"amount|sum|price|cost|total|revenue|sales|value|cash|fee|salary|payment|paid|"
    r"сумма|стоимость|цена|выручка|оплата|зарплата|налог",
    re.IGNORECASE,
)
_CURRENCY_NAME = re.compile(r"^(currency|curr|ccy|currency_code|currency_id|валюта|unit|uom)$", re.I)
_RATE_NAME = re.compile(r"rate|курс|fx|conversion", re.IGNORECASE)
_BALANCE_NAME = re.compile(
    r"balance|on_hand|stock|remain|saldo|inventory|headcount|остат|численност",
    re.IGNORECASE,
)
_DATE_LITERAL = re.compile(r"^\s*\d{4}-\d{2}-\d{2}")


def _finding(
    check_id: str,
    state: CheckState,
    message: str = "",
    fix: str = "",
    **evidence: Any,
) -> Finding:
    return Finding(check_id, state, message, fix, {k: v for k, v in evidence.items() if v})


def _clean(check_id: str, facts: set[str] | None = None) -> Finding:
    return Finding(check_id, CheckState.CLEAN, evidence={"facts": sorted(facts)} if facts else {})


def _no_knowledge_hint(m: Model) -> Any:
    """Приписка к тексту, если знаний нет совсем: `M` или пустая строка (подставляется параметром `hint`)."""
    return "" if m.kn.any_facts else M("no_knowledge_hint")


def _note(code: str | None) -> Any:
    """Пометка о причине (`Uniq.note`) как сообщение каталога."""
    return M("note_" + code) if code else M("note_no_knowledge")


def _aggregates(m: Model, kinds: tuple[type[exp.Expression], ...]) -> Iterator[
    tuple[Scope, exp.Expression, exp.Window | None]
]:
    for scope in m.select_scopes:
        for node, win in walk_level(scope.expression):
            if isinstance(node, kinds):
                yield scope, node, win


def _agg_columns(agg: exp.Expression) -> list[exp.Column]:
    return [c for c in agg.find_all(exp.Column) if not isinstance(c.this, exp.Star)]


def _is_distinct(agg: exp.Expression) -> bool:
    return isinstance(agg.this, exp.Distinct)


def _agg_label(agg: exp.Expression) -> str:
    return agg.sql(dialect="postgres")[:80]


def _group_columns(m: Model, scope: Scope) -> list[tuple[exp.Column, bool]]:
    """Колонки GROUP BY (номера столбцов раскрыты). Второе — стоит ли над колонкой функция."""
    sel = scope.expression
    group = sel.args.get("group") if isinstance(sel, exp.Select) else None
    if not group:
        return []
    projections = list(sel.expressions)
    result: list[tuple[exp.Column, bool]] = []
    for g in group.expressions:
        target = g
        if isinstance(g, exp.Literal) and not g.is_string:
            idx = int(g.this) - 1
            if not 0 <= idx < len(projections):
                continue
            target = projections[idx]
            if isinstance(target, exp.Alias):
                target = target.this
        col, wrapped = unwrap_column(target)
        if col is not None:
            result.append((col, wrapped))
    return result


def _grouping_origins(
    m: Model, scope: Scope, win: exp.Window | None
) -> list[tuple[Origin, bool]]:
    cols: list[tuple[exp.Column, bool]] = []
    if win is not None:
        for part in win.args.get("partition_by") or []:
            col, wrapped = unwrap_column(part)
            if col is not None:
                cols.append((col, wrapped))
    else:
        cols = _group_columns(m, scope)
    out = []
    for col, wrapped in cols:
        origin = m.resolve(col, scope)
        if origin is not None:
            out.append((origin, wrapped))
    return out


def _level_columns(node: exp.Expression) -> list[exp.Column]:
    return [
        n for n, _w in walk_level(node) if isinstance(n, exp.Column) and not isinstance(n.this, exp.Star)
    ]


def expand_origins(
    m: Model, scope: Scope, col: exp.Column, depth: int = 0
) -> list[tuple[exp.Column, Scope, Origin | None]]:
    """Настоящие колонки, из которых сложена колонка. Вычисляемая колонка подзапроса раскрывается в его
    колонки; колонка схлопнутого подзапроса (итог, группа) — пустой список (она проверяется у себя).
    None вместо происхождения — колонку не удалось привязать."""
    origin = m.resolve(col, scope)
    if origin is None:
        return [(col, scope, None)]
    if origin.table is not None:
        return [(col, scope, origin)]
    last = origin.leaf
    _node, source = m.sources(last.scope)[last.alias]
    if (
        depth < 5
        and isinstance(source, Scope)
        and not source.is_set_operation
        and isinstance(source.expression, exp.Select)
        and not m.is_collapsing(source)
    ):
        expr = m.projection_expr(last.scope, last.alias, last.column)
        if expr is not None:
            out: list[tuple[exp.Column, Scope, Origin | None]] = []
            for inner_col in _level_columns(expr):
                out.extend(expand_origins(m, source, inner_col, depth + 1))
            return out
    return []


def _unrec_mentions(m: Model, leaf_key: tuple[int, str], column: str) -> bool:
    """Колонка стоит в условии, которое проверки не разбирают (OR, NOT, CASE, булева функция)."""
    for sc in m.select_scopes:
        for node, _outer in m.unrecognized(sc):
            for c in _level_columns(node):
                o = m.resolve(c, sc)
                if o is not None and o.leaf_key == leaf_key and o.column == column:
                    return True
    return False


def _or_pins(m: Model, leaf_key: tuple[int, str], column: str) -> set[str] | None:
    """Если колонка зафиксирована цепочкой OR из равенств константам — множество этих значений."""
    for sc in m.select_scopes:
        for node, _outer in m.unrecognized(sc):
            parts = _disjuncts(node)
            if len(parts) < 2:
                continue
            preds = [m.pred_of(sc, d) for d in parts]
            if all(p is not None and _single_pin(m, sc, p, leaf_key, column) for p in preds):
                return {p.others[0].sql() for p in preds if p is not None}
    return None


def _having_mentions(m: Model, scope: Scope, leaf_key: tuple[int, str], column: str) -> bool:
    having = scope.expression.args.get("having") if isinstance(scope.expression, exp.Select) else None
    if having is None:
        return False
    for c in _level_columns(having):
        o = m.resolve(c, scope)
        if o is not None and o.leaf_key == leaf_key and o.column == column:
            return True
    return False


def _single_pin(m: Model, scope: Scope, pred: Pred, leaf_key: tuple[int, str], column: str) -> bool:
    if not (pred.op == "=" or (pred.op == "in" and len(pred.others) == 1)):
        return False
    o = m.resolve(pred.col, scope)
    return o is not None and o.leaf_key == leaf_key and o.column == column


# --- Ч-02 -----------------------------------------------------------------------------


def _single_row_source(m: Model, scope: Scope, alias: str) -> bool:
    _node, source = m.sources(scope)[alias]
    if not isinstance(source, Scope) or source.is_set_operation or not isinstance(source.expression, exp.Select):
        return False
    sel = source.expression
    return not sel.args.get("group") and not sel.args.get("distinct") and m.is_collapsing(source)


def _fan_from(m: Model, scope: Scope, root: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    multiplied: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    if len(m.sources(scope)) < 2:
        return multiplied, unknown
    seen = {root}
    queue = [root]
    while queue:
        parent = queue.pop(0)
        for child, entry in m.neighbours(scope, parent).items():
            if child in seen:
                continue
            seen.add(child)
            queue.append(child)
            cols = entry[child]
            uniq = m.unique_by(scope, child, cols)
            label = uniq.table or child
            detail = {
                "parent": parent,
                "child": label,
                "columns": sorted(cols),
                "facts": list(uniq.facts),
                "note": _note(uniq.note),
                "note_code": uniq.note,
                "scope": scope,
                "root_alias": root,
            }
            if uniq.state is False:
                multiplied.append(detail)
            elif uniq.state is None:
                unknown.append(detail)
    for alias in m.sources(scope):
        if alias not in seen and not _single_row_source(m, scope, alias):
            unknown.append(
                {
                    "parent": root,
                    "child": alias,
                    "columns": [],
                    "facts": [],
                    "note": M("note_unconnected"),
                    "note_code": "unconnected",
                    "scope": scope,
                    "root_alias": root,
                }
            )
    return multiplied, unknown


def _count_star(m: Model, scope: Scope, agg: exp.Expression, multiplied_all: list[dict[str, Any]], unknown_all: list[dict[str, Any]]) -> None:
    """COUNT(*) над соединением считает строки соединения. Если есть таблица, которую остальные не размножают, это счёт её строк
    (обычное «строк деталей»). Если размножена каждая (две «многие» стороны разом), счёт не про какую-то одну таблицу: предупреждение."""
    first_mult: dict[str, Any] | None = None
    first_unknown: dict[str, Any] | None = None
    for alias in m.sources(scope):
        mult, unk = _fan_from(m, scope, alias)
        if not mult and not unk:
            return
        if mult and first_mult is None:
            first_mult = {**mult[0], "root": m.physical_name(m.sources(scope)[alias][0]) if isinstance(m.sources(scope)[alias][0], exp.Table) else alias}
        if not mult and unk and first_unknown is None:
            first_unknown = {**unk[0]}
    label = _agg_label(agg)
    if first_unknown is not None and first_mult is None:
        unknown_all.append({**first_unknown, "aggregate": label})
    elif first_mult is not None:
        multiplied_all.append({**first_mult, "aggregate": label})


def _dup_text(d: dict[str, Any]) -> tuple[Any, Any]:
    kind = d["kind"]
    if kind == "raw":
        return M("dup_rows", agg=d["aggregate"], table=d["table"], dup=d["dup"], rows=d["rows"]), M("fix_dup_rows")
    if kind == "answered":
        return M("dup_rows_answer", agg=d["aggregate"], table=d["table"], dup=d["dup"], rows=d["rows"]), M("fix_dup_rows")
    if kind == "against_answer":
        return M("dup_removed_answer", agg=d["aggregate"], table=d["table"], dup=d["dup"], rows=d["rows"]), M("fix_dup_removed")
    if kind == "subset":
        return M("dup_subset", agg=d["aggregate"], table=d["table"], column=d["column"], cols=", ".join(d["cols"])), M("fix_dup_subset")
    if kind == "distinct_measure":
        return M("dup_distinct_measure", agg=d["aggregate"], table=d["table"], column=d["column"]), M("fix_dup_distinct")
    if kind == "subset_unknown":
        return M("dup_subset_unknown", agg=d["aggregate"], table=d["table"], column=d["column"]), M("fix_dup_subset")
    if kind == "overlap_no":
        return M("dup_overlap_no", agg=d["aggregate"], table=d["table"], other=d["other"]), M("fix_dup_overlap_no")
    if kind == "overlap":
        key = "dup_overlap_answer" if d["policy"] == "distinct" else "dup_overlap"
        return M(key, agg=d["aggregate"], table=d["table"], other=d["other"], rows=d["rows"]), M("fix_dup_overlap")
    if d.get("how") == "assumed_key":
        return M("dup_unproven_assumed", agg=d["aggregate"], table=d["table"]), M("fix_dup_unproven_assumed")
    return M("dup_unproven", agg=d["aggregate"], table=d["table"]), M("fix_dup_unproven")


def check_fanout(m: Model, request: CheckRequest) -> Finding:
    """Ч-02 по тексту: сумма над стороной, которую соединение с неуникальной стороной размножает."""
    multiplied_all: list[dict[str, Any]] = []
    unknown_all: list[dict[str, Any]] = []
    facts: set[str] = set()
    candidates = m.candidates.setdefault("Ч-02", [])
    for scope, agg, _win in _aggregates(m, (exp.Sum, exp.Avg, exp.Count)):
        if _is_distinct(agg):
            continue
        cols = _agg_columns(agg)
        if not cols:
            if isinstance(agg, exp.Count) and len(m.sources(scope)) > 1:
                _count_star(m, scope, agg, multiplied_all, unknown_all)
            continue
        results: list[tuple[str, dict[str, Any]]] = []
        seen_roots: set[tuple[Any, ...]] = set()
        for col in cols:
            for c, sc, origin in expand_origins(m, scope, col):
                if origin is None:
                    if len(m.sources(sc)) > 1:
                        results.append(("unknown", {"note": M("note_column_unresolved", col=c.sql()), "columns": []}))
                    continue
                marker = tuple((s.scope_key, s.alias) for s in origin.steps) + (origin.column,)
                if marker in seen_roots:
                    continue
                seen_roots.add(marker)
                mult: list[dict[str, Any]] = []
                unk: list[dict[str, Any]] = []
                for step in origin.steps:
                    a, b = _fan_from(m, step.scope, step.alias)
                    mult += a
                    unk += b
                base = {"measure": c.sql(), "root": origin.table, "column": origin.column, "agg": agg}
                if mult:
                    results.append(("multiplied", {**mult[0], **base}))
                elif unk:
                    results.append(("unknown", {**unk[0], **base}))
                else:
                    results.append(("ok", {}))
        if not results:
            continue
        for _, d in results:
            facts.update(d.get("facts", []))
        if any(s == "ok" for s, _ in results):
            continue
        agg_label = _agg_label(agg)
        # зерно выражения неизвестно, если у одной из колонок размножение не решается: честно «не проверено»
        unk = next((d for s, d in results if s == "unknown"), None)
        pick = next((d for s, d in results if s == "multiplied"), None) if unk is None else None
        if pick is not None:
            multiplied_all.append({**pick, "aggregate": agg_label})
            candidates.append({**pick, "state": "multiplied", "aggregate": agg_label})
        else:
            d = unk if unk is not None else results[0][1]
            unknown_all.append({**d, "aggregate": agg_label})
            candidates.append({**d, "state": "unknown", "aggregate": agg_label})
    if multiplied_all and str(multiplied_all[0].get("note_code", "")).startswith("boundary"):
        d = multiplied_all[0]
        return _finding(
            "Ч-02",
            CheckState.WARNING,
            M("fan_boundary", agg=d["aggregate"], root=d["root"] or M("word_fact"), note=d["note"]),
            M("fix_strict_end"),
            facts=sorted(facts),
            found=[_public(x) for x in multiplied_all[:5]],
        )
    if multiplied_all:
        d = multiplied_all[0]
        cols = ", ".join(d["columns"])
        msg = M("fan_duplicated", agg=d["aggregate"], root=d["root"] or M("word_source"), child=d["child"], cols=cols)
        fix = M("fix_collapse", child=d["child"], cols=cols)
        return _finding(
            "Ч-02", CheckState.WARNING, msg, fix, facts=sorted(facts), found=[_public(x) for x in multiplied_all[:5]]
        )
    dups = row_dups.find(m)
    dup_warn = [d for d in dups if d["kind"] in ("raw", "answered", "against_answer", "subset", "distinct_measure", "overlap", "overlap_no")]
    dup_unproven = [d for d in dups if d["kind"] in ("unproven", "subset_unknown")]
    dup_decided = [d for d in dups if d["kind"] in ("decided", "overlap_decided", "overlap_different")]
    if dup_warn:
        d = dup_warn[0]
        if d.get("fact"):
            facts.add(d["fact"])
        msg, fix = _dup_text(d)
        return _finding("Ч-02", CheckState.WARNING, msg, fix, facts=sorted(facts), found=dup_warn[:5],
                        question=question_id("duplicate_rows", d["table"]) if d["kind"] == "raw" else "")
    if dup_unproven:
        d = dup_unproven[0]
        if d.get("fact"):
            facts.add(d["fact"])
        msg, fix = _dup_text(d)
        return _finding("Ч-02", CheckState.NOT_CHECKED, msg, fix, facts=sorted(facts), found=dup_unproven[:5])
    if unknown_all:
        d = unknown_all[0]
        what = d.get("child") or d.get("note") or ""
        msg = M(
            "fan_unknown_by" if d.get("columns") else "fan_unknown",
            agg=d["aggregate"],
            note=d.get("note") or M("note_no_knowledge"),
            what=what,
            cols=", ".join(d.get("columns") or []),
            hint=_no_knowledge_hint(m),
        )
        return _finding(
            "Ч-02",
            CheckState.NOT_CHECKED,
            msg,
            M("fix_study_keys"),
            facts=sorted(facts),
        )
    if dup_decided:
        facts.update(d["fact"] for d in dup_decided)
        decisions = [{"kind": "duplicates", "table": t, "answer": "count_all"} for t in dict.fromkeys(d["table"] for d in dup_decided if d["kind"] == "decided")]
        decisions += [{"kind": "union", "table": d["table"], "other": d["other"], "answer": "all"} for d in dup_decided if d["kind"] == "overlap_decided"]
        decisions += [{"kind": "different", "table": d["table"], "other": d["other"]} for d in dup_decided if d["kind"] == "overlap_different"]
        return _finding("Ч-02", CheckState.CLEAN, facts=sorted(facts), decisions=decisions)
    return _clean("Ч-02", facts)


def _public(detail: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in detail.items() if k not in ("scope", "agg", "root_alias")}


# --- Ч-03 -----------------------------------------------------------------------------


def _leaf_view(m: Model, scope: Scope, alias: str, cols: set[str]) -> tuple[str, set[str], set[str], tuple[int, str]] | str | None:
    """(таблица, колонки в её именах, закреплённые колонки), "collapsed" или None."""
    node, source = m.sources(scope)[alias]
    if not isinstance(source, Scope):
        table = m.physical_name(node)
        if table is None:
            return None
        return table, set(cols), m.pins(scope, alias), (id(scope.expression), alias)
    if source.is_set_operation or not isinstance(source.expression, exp.Select):
        return None
    if m.is_collapsing(source):
        return "collapsed"
    if len(m.sources(source)) != 1 or source.expression.args.get("joins"):
        return None
    mapped: set[str] = set()
    leaf = None
    for col in cols:
        origin = m.resolve_in(scope, alias, col)
        if origin.table is None or len(origin.steps) < 2:
            continue
        mapped.add(origin.leaf.column)
        leaf = origin.leaf
    if leaf is None:
        return None
    node2, source2 = m.sources(leaf.scope)[leaf.alias]
    table = m.physical_name(node2)
    if table is None:
        return None
    return table, mapped, m.pins(leaf.scope, leaf.alias), (leaf.scope_key, leaf.alias)


def check_partial_key(m: Model, request: CheckRequest) -> Finding:
    """Ч-03: соединение покрывает только часть составного ключа стороны, которая должна быть «одной»."""
    flagged: list[dict[str, Any]] = []
    unknown_tables: dict[str, Any] = {}
    facts: set[str] = set()
    for scope in m.select_scopes:
        for (a, b), entry in m.edges(scope).items():
            for side, other in ((a, b), (b, a)):
                view = _leaf_view(m, scope, side, entry[side])
                if view == "collapsed":
                    continue
                other_uniq = m.unique_by(scope, other, entry[other])
                if view is None:
                    if other_uniq.state is not True:
                        unknown_tables[f"src:{side}"] = M("src_opaque", side=side)
                    else:
                        facts.update(other_uniq.facts)
                    continue
                table, cols, pins, leaf_key = view  # type: ignore[misc]
                if other_uniq.state is True:
                    facts.update(other_uniq.facts)
                    continue  # другая сторона «один»: эта — «много», так и должно быть
                keys = m.keys_of(table)
                if not keys:
                    unknown_tables[table] = table
                    continue
                eff = cols | pins
                info = temporal_info(m.kn, table)
                if info is not None and limited(m, leaf_key, info):
                    eff = eff | info.temporal_columns  # версия или период выбраны верным приёмом
                if any(k.columns <= eff for k in keys):
                    facts.update(k.fact.id for k in keys if k.columns <= eff)
                    continue
                for key in keys:
                    if len(key.columns) >= 2 and key.columns & eff:
                        missing = sorted(key.columns - eff)
                        flagged.append(
                            {
                                "table": table,
                                "joined_by": sorted(cols),
                                "key": sorted(key.columns),
                                "missing": missing,
                                "boundary": _note(other_uniq.note) if other_uniq.note.startswith("boundary") else None,
                                "facts": [key.fact.id],
                            }
                        )
                        facts.add(key.fact.id)
                        break
    if flagged:
        d = flagged[0]
        if d.get("boundary"):
            msg = M("part_boundary", table=d["table"], note=d["boundary"])
            fix = M("fix_strict_end")
            return _finding("Ч-03", CheckState.WARNING, msg, fix, facts=sorted(facts), found=flagged[:5])
        msg = M("part_key", table=d["table"], joined=", ".join(d["joined_by"]), tkey=", ".join(d["key"]), missing=", ".join(d["missing"]))
        fix = M("fix_add_key", table=d["table"], missing=", ".join(d["missing"]))
        rate = next((f for f in m.kn.relations_to(d["table"]) if f.data.get(F.VERSIONED_BY) and not f.data.get(F.VERSION_CHOICE)), None)
        return _finding("Ч-03", CheckState.WARNING, msg, fix, facts=sorted(facts), found=flagged[:5],
                        question=question_id("versioned_join", f"{rate.table}->{d['table']}") if rate is not None else "")
    answers_found = answers.version_choice(m)
    mismatch = [d for d in answers_found if d["kind"] == "mismatch"]
    if mismatch:
        d = mismatch[0]
        facts.add(d["fact"])
        key = {"at": "vc_latest_but_at", "const": "vc_const"}.get(d["how"]) if d["policy"] == "latest" else {
            "latest": "vc_at_but_latest", "const": "vc_const", "other_date": "vc_at_other_date"}[d["how"]]
        return _finding(
            "Ч-03", CheckState.WARNING,
            M(key, ptab=d["parent"], date=d.get("date") or "", want=d.get("date_column") or ""),
            M("fix_vc_latest" if d["policy"] == "latest" else "fix_vc_at", ptab=d["parent"], want=d.get("date_column") or ""),
            facts=sorted(facts), found=mismatch[:5],
        )
    if unknown_tables:
        return _finding(
            "Ч-03",
            CheckState.NOT_CHECKED,
            M("part_unknown", names=[unknown_tables[k] for k in sorted(unknown_tables)], hint=_no_knowledge_hint(m)),
            M("fix_study_tables"),
            facts=sorted(facts),
        )
    unsure = [d for d in answers_found if d["kind"] == "unknown"]
    if unsure:
        d = unsure[0]
        facts.add(d["fact"])
        return _finding("Ч-03", CheckState.NOT_CHECKED, M("vc_unknown", ptab=d["parent"]), M("fix_vc_unknown"), facts=sorted(facts))
    return _clean("Ч-03", facts)


# --- Ч-06 -----------------------------------------------------------------------------


def _period_side(name: str) -> tuple[str, str] | None:
    base, _, side = name.rpartition(".")
    if base and side in ("start", "end"):
        return base, side
    return None


def _literal_date_preds(m: Model) -> bool:
    for scope in m.select_scopes:
        for pred in m.preds(scope):
            if pred.op in ("is", "is_not", "in_query", "not_in_query", "like", "not_like"):
                continue
            for other in pred.others:
                for lit in other.find_all(exp.Literal):
                    if lit.is_string and param_name(lit) is None and _DATE_LITERAL.match(lit.this):
                        return True
    return False


def _disjuncts(node: exp.Expression) -> list[exp.Expression]:
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Or):
        return _disjuncts(node.left) + _disjuncts(node.right)
    return [node]


_PERIOD_OPS = {"=", "<>", ">", ">=", "<", "<=", "between"}


def _period_example(request: CheckRequest) -> dict[str, str]:
    """Примеры записи границ периода для совета: имя параметра берётся из запроса."""
    keys = [k for k, v in request.query.params.items() if isinstance(v, DateRange)]
    name = keys[0] if keys else "period"
    return {"start": "{{" + name + ".start}}", "end": "{{" + name + ".end}}"}


def check_period(m: Model, request: CheckRequest) -> Finding:
    problems: list[str] = []
    uncertain: list[str] = []
    names = set(m.parsed.param_names)
    ranges = [k for k, v in request.query.params.items() if isinstance(v, DateRange)]
    for key in ranges:
        referenced = key in names or any(n.startswith(key + ".") for n in names)
        if referenced:
            continue
        if _literal_date_preds(m):
            problems.append(M("per_literals", name=key))
        else:
            problems.append(M("per_unused", name=key))

    if any(key in names or any(n.startswith(key + ".") for n in names) for key in ranges) and isinstance(m.tree, exp.Select):
        from analyst.checks.period_attr import column_period

        for proj in m.tree.expressions:
            inner = proj.this if isinstance(proj, exp.Alias) else proj
            if isinstance(proj, exp.Star) or not any(isinstance(n, exp.AggFunc) for n, _w in walk_level(inner)):
                continue
            if column_period(m, proj.alias_or_name, dict(request.query.params)).status == "none":
                problems.append(M("per_all_time", column=proj.alias_or_name))

    period_leaves: dict[tuple[int, str], str] = {}
    date_leaves: set[tuple[int, str]] = set()
    for scope in m.select_scopes:
        by_base: dict[str, list[tuple[str, Pred]]] = {}
        outer_bases: set[str] = set()
        for pred in m.preds(scope):
            origin = m.resolve(pred.col, scope)
            pnames = [p for p in (_period_side(n) for n in pred.params()) if p]
            if not pred.outer and origin is not None and origin.table is not None:
                if pnames or m.kn.is_dateish(origin.table, origin.column or ""):
                    date_leaves.add(origin.leaf_key)
                if pnames:
                    period_leaves[origin.leaf_key] = origin.table
            for base, side in pnames:
                if pred.outer:
                    outer_bases.add(base)
                elif pred.op not in _PERIOD_OPS:
                    uncertain.append(M("per_op", base=base, op=pred.op))
                else:
                    by_base.setdefault(base, []).append((side, pred))
        for base in sorted(outer_bases - set(by_base)):
            problems.append(M("per_outer_only", base=base))
        unrec_bases: set[str] = set()
        for node, outer in m.unrecognized(scope):
            found = [p for p in (_period_side(n) for n in params_in(node)) if p]
            if not found:
                continue
            base = found[0][0]
            unrec_bases.add(base)
            parts = _disjuncts(node)
            preds = [m.pred_of(scope, d) for d in parts] if len(parts) > 1 else []
            if preds and all(preds):
                cols = {(o.leaf_key, o.column) for p in preds if (o := m.resolve(p.col, scope))}
                sides = {s for p in preds for n in p.params() if (ps := _period_side(n)) for s in [ps[1]]}
                if len(cols) == 1 and sides == {"start", "end"}:
                    problems.append(M("per_or", base=base))
                    continue
            where = M("per_where_on") if outer else M("per_where_cond")
            uncertain.append(M("per_unrec", base=base, where=where))
        for base, items in by_base.items():
            sides = set()
            for side, pred in items:
                sides.add(side)
                label = f"{{{{{base}.{side}}}}}"
                if pred.op == "between":
                    problems.append(M("per_between", base=base))
                elif side == "start":
                    if pred.op in ("<", "<="):
                        problems.append(M("per_swap_start", base=base, label=label, op=pred.op))
                    elif pred.op != ">=":
                        problems.append(M("per_start_op", label=label, op=pred.op))
                else:
                    if pred.op in (">", ">="):
                        problems.append(M("per_swap_end", base=base, label=label, op=pred.op))
                    elif pred.op == "<=":
                        problems.append(M("per_end_le", label=label))
                    elif pred.op != "<":
                        problems.append(M("per_end_op", label=label, op=pred.op))
            between = any(p.op == "between" for _, p in items)
            if not between and sides != {"start", "end"} and base not in unrec_bases:
                have = M("word_start") if "start" in sides else M("word_end")
                problems.append(M("per_one_side", base=base, have=have))
            columns: dict[tuple[str, int, str], set[str]] = {}
            for _side, pred in items:
                origin = m.resolve(pred.col, scope)
                if origin is None or origin.table is None:
                    continue
                columns.setdefault((origin.table, *origin.leaf_key), set()).add(origin.column or "")
            for (table, _sk, _al), cols in columns.items():
                if len(cols) > 1:
                    problems.append(M("per_twice", base=base, table=table, cols=", ".join(sorted(cols))))

    # В запросе есть период, а где-то считается таблица, к которой он не относится ни напрямую, ни через
    # соединение: итоги несопоставимы (разность, доля от общего, суммы разных таблиц).
    if period_leaves:
        memo: dict[tuple[int, str], bool] = {}

        def has(scope: Scope, kind: str) -> bool:
            key = (id(scope.expression), kind)
            if key in memo:
                return memo[key]
            memo[key] = False
            found = bool(_filtered_aliases(scope, kind))
            if not found:
                found = any(
                    isinstance(src, Scope) and has(src, kind) for _n, src in m.sources(scope).values()
                )
            if not found:
                found = any(has(sub, kind) for sub in getattr(scope, "subquery_scopes", []))
            memo[key] = found
            return found

        def _filtered_aliases(scope: Scope, kind: str) -> set[str]:
            out: set[str] = set()
            for pred in m.preds(scope):
                if pred.outer or pred.op in ("is", "is_not"):
                    continue
                origin = m.resolve(pred.col, scope)
                if origin is None or origin.steps[0].scope_key != id(scope.expression):
                    continue
                by_period = any(_period_side(n) for n in pred.params())
                dateish = origin.table is not None and m.kn.is_dateish(origin.table, origin.column or "")
                if by_period or (kind == "date" and dateish):
                    out.add(origin.steps[0].alias)
            return out

        def alias_filtered(scope: Scope, alias: str, kind: str) -> bool:
            if alias in _filtered_aliases(scope, kind):
                return True
            _node, src = m.sources(scope)[alias]
            return isinstance(src, Scope) and has(src, kind)

        def component(scope: Scope, alias: str) -> set[str]:
            seen = {alias}
            queue = [alias]
            while queue:
                cur = queue.pop()
                for nb in m.neighbours(scope, cur):
                    if nb not in seen:
                        seen.add(nb)
                        queue.append(nb)
            return seen

        reported: set[str] = set()
        for scope, agg, _win in _aggregates(m, (exp.Sum, exp.Avg, exp.Count)):
            for col in _agg_columns(agg):
                outer = m.resolve(col, scope)
                if outer is None:
                    continue
                comp = component(scope, outer.steps[0].alias)
                if any(alias_filtered(scope, a, "date") for a in comp):
                    continue
                if any(has(sub, "date") for sub in getattr(scope, "subquery_scopes", [])):
                    continue
                for _c, _sc, origin in expand_origins(m, scope, col):
                    if origin is None or origin.table is None:
                        continue
                    table = origin.table
                    label = _agg_label(agg)
                    if not m.kn.known_table(table):
                        uncertain.append(M("per_nodate", table=table, label=label))
                    elif m.kn.dates(table) or m.kn.date_typed_columns(table):
                        if label not in reported:
                            reported.add(label)
                            problems.append(M("per_mismatch", label=label, table=table))
    if problems:
        unique = list(dict.fromkeys(problems))
        return _finding(
            "Ч-06",
            CheckState.WARNING,
            M("per_problems", list=unique[:3]),
            M("fix_period", **_period_example(request)),
            problems=unique,
        )
    if uncertain:
        unique = list(dict.fromkeys(uncertain))
        return _finding(
            "Ч-06",
            CheckState.NOT_CHECKED,
            M("per_unsure", list=unique[:3]),
            M("fix_period_simple", **_period_example(request)),
            problems=unique,
        )
    return _clean("Ч-06")


# --- Ч-07 -----------------------------------------------------------------------------


def _used_dates(m: Model) -> dict[tuple[str, str], bool]:
    """(таблица, колонка) -> стоит ли колонка в отборе по периоду. Колонки даты в отборах и группировке."""
    used: dict[tuple[str, str], bool] = {}
    for scope in m.select_scopes:
        for pred in m.preds(scope):
            if pred.op in ("is", "is_not", "in_query", "not_in_query") or pred.outer:
                continue
            origin = m.resolve(pred.col, scope)
            if origin is None or origin.table is None or origin.column is None:
                continue
            by_period = any(_period_side(n) for n in pred.params())
            if by_period or m.kn.is_dateish(origin.table, origin.column):
                key = (origin.table, origin.column)
                used[key] = used.get(key, False) or by_period
        for col, _wrapped in _group_columns(m, scope):
            origin = m.resolve(col, scope)
            if origin and origin.table and origin.column and m.kn.is_dateish(origin.table, origin.column):
                used.setdefault((origin.table, origin.column), False)
        # условия внутри агрегата (FILTER, CASE) тоже выбирают дату: `SUM(x) FILTER (WHERE ship_date >= …)`
        sel = scope.expression
        if isinstance(sel, exp.Select):
            for proj in sel.expressions:
                conds: list[exp.Expression] = []
                for node, _w in walk_level(proj):
                    if isinstance(node, exp.Filter) and node.args.get("expression") is not None:
                        conds += conjuncts(node.args["expression"].this)
                    elif isinstance(node, exp.Case):
                        for branch in node.args.get("ifs") or []:
                            conds += conjuncts(branch.this)
                for node in conds:
                    pred = m.pred_of(scope, node)
                    if pred is None or pred.op in ("is", "is_not", "in_query", "not_in_query"):
                        continue
                    origin = m.resolve(pred.col, scope)
                    if origin is None or origin.table is None or origin.column is None:
                        continue
                    by_period = any(_period_side(n) for n in pred.params())
                    if by_period or m.kn.is_dateish(origin.table, origin.column):
                        key = (origin.table, origin.column)
                        used[key] = used.get(key, False) or by_period
    return used


def _unrec_dates(m: Model) -> dict[tuple[str, str], bool]:
    used: dict[tuple[str, str], bool] = {}
    for sc in m.select_scopes:
        for node, _outer in m.unrecognized(sc):
            by_period = any(_period_side(n) for n in params_in(node))
            for c in _level_columns(node):
                o = m.resolve(c, sc)
                if o and o.table and o.column and (by_period or m.kn.is_dateish(o.table, o.column)):
                    used[(o.table, o.column)] = used.get((o.table, o.column), False) or by_period
    return used


def _date_issue(m: Model, table: str, column: str, by_period: bool) -> tuple[str, dict[str, Any] | str, list[str]]:
    """("ok"|"warn"|"unknown", подробности, факты)."""
    dates = m.kn.dates(table)
    mains = [d for d in dates if d.main]
    if column in m.kn.validity_columns(table) or column in m.kn.name_hints(table)["validity"]:
        return "ok", {}, []  # период действия — не соперник главной даты; его ограничивает Ч-14
    siblings = m.kn.competing_dates(table, column)
    if m.kn.date_typed_columns(table) == {column} and not siblings:
        return "ok", {}, []  # в таблице одна колонка-дата по её настоящим колонкам: она и главная
    mine = next((d for d in dates if d.column == column), None)
    if mine is not None:
        ids = [mine.fact.id]
        if not mine.main:
            if not mains:
                # главной даты нет: сравнивать не с чем, неправды «будет про другое событие» не говорим
                named = sorted({d.column for d in dates if d.role not in ("valid_from", "valid_to")})
                return "unknown", M("date_unk_named", table=table, named=", ".join(named), column=column), ids
            guess = mains[0].fact.status in (FactStatus.ASSUMED, FactStatus.STALE)  # главная только предположена программой
            why = "other_assumed" if guess else "other"
            return "warn", {"table": table, "column": column, "why": why, "main": mains[0].column, "facts": ids}, ids
        if mine.fact.status in (FactStatus.ASSUMED, FactStatus.STALE) and siblings:
            # запрос по дате, которую программа считает главной, а человек не подтвердил: не «предупреждение», а «не проверено»
            return (
                "unconfirmed",
                {"table": table, "column": column, "dates": sorted({*siblings, column}), "facts": ids},
                ids,
            )
        return "ok", {}, ids
    if mains:
        ids = [mains[0].fact.id]
        guess = mains[0].fact.status in (FactStatus.ASSUMED, FactStatus.STALE)
        return (
            "warn",
            {"table": table, "column": column, "why": "unnamed_assumed" if guess else "unnamed", "main": mains[0].column, "facts": ids},
            ids,
        )
    if not m.kn.known_table(table):
        return ("unknown", M("date_unk_table", table=table), []) if by_period else ("ok", {}, [])
    if siblings:
        return "unknown", M("date_unk_siblings", table=table, dates=", ".join(sorted(siblings | {column}))), []
    return "ok", {}, []


def check_main_date(m: Model, request: CheckRequest) -> Finding:
    warnings: list[dict[str, Any]] = []
    unknown: list[str] = []
    unconfirmed: list[dict[str, Any]] = []
    facts: set[str] = set()
    for (table, column), by_period in _used_dates(m).items():
        kind, detail, ids = _date_issue(m, table, column, by_period)
        facts.update(ids)
        if kind == "warn":
            warnings.append(detail)  # type: ignore[arg-type]
        elif kind == "unconfirmed":
            unconfirmed.append(detail)  # type: ignore[arg-type]
        elif kind == "unknown":
            unknown.append(detail)  # type: ignore[arg-type]
    for (table, column), by_period in _unrec_dates(m).items():
        kind, detail, ids = _date_issue(m, table, column, by_period)
        facts.update(ids)
        if kind != "ok":
            unknown.append(M("date_unk_unrec", table=table, column=column))
    if warnings:
        d = warnings[0]
        if d["why"] == "other":
            msg = M("chk_date_other", table=d["table"], column=d["column"], main=d["main"])
            fix = M("fix_chk_date_other", column=d["column"], main=d["main"])
        elif d["why"] == "unnamed":
            msg = M("date_unnamed", table=d["table"], column=d["column"], main=d["main"])
            fix = M("fix_date_unnamed", column=d["column"], main=d["main"])
        else:  # other_assumed, unnamed_assumed: главная только предположена
            msg = M("date_other_assumed", table=d["table"], column=d["column"], main=d["main"])
            fix = M("fix_date_other_assumed", column=d["column"], main=d["main"])
        return _finding("Ч-07", CheckState.WARNING, msg, fix, facts=sorted(facts), found=warnings[:5],
                        question=question_id("main_date", d["table"]) if d["why"].endswith("assumed") else "")
    if unconfirmed and not unknown:
        d = unconfirmed[0]
        return _finding("Ч-07", CheckState.NOT_CHECKED, M("date_main_unconfirmed", table=d["table"], dates=", ".join(d["dates"]), date=d["column"]),
                        M("fix_date_confirm", date=d["column"]), facts=sorted(facts), question=question_id("main_date", d["table"]))
    if unknown:
        return _finding(
            "Ч-07",
            CheckState.NOT_CHECKED,
            M("date_unsure", list=list(dict.fromkeys(unknown)), hint=_no_knowledge_hint(m)),
            M("fix_date_study"),
            facts=sorted(facts),
        )
    return _clean("Ч-07", facts)


# --- Ч-08 -----------------------------------------------------------------------------


def _measure_in(m: Model, scope: Scope, node: exp.Expression, origin: Origin) -> bool:
    for c in _level_columns(node):
        o = m.resolve(c, scope)
        if o is not None and o.leaf_key == origin.leaf_key and o.column == origin.column:
            return True
    return False


def _rate_in(m: Model, scope: Scope, node: exp.Expression, origin: Origin) -> bool:
    for c in _level_columns(node):
        o = m.resolve(c, scope)
        if o is not None and o.leaf_key != origin.leaf_key and _RATE_NAME.search(c.name):
            return True
    return False


def _conj_state(
    m: Model, scope: Scope, cond: exp.Expression, origin: Origin, unit_col: str
) -> tuple[str | None, bool]:
    """(значение единицы, если условие её фиксирует; есть ли неразобранное условие с этой колонкой)."""
    value: str | None = None
    unparsed = False
    for node, neg in conjuncts_nnf(cond):
        out: list[Pred] = []
        ok = m._add_pred(out, scope, node, False, False, neg)
        if ok and out and _single_pin(m, scope, out[0], origin.leaf_key, unit_col):
            value = out[0].others[0].sql() if out[0].op == "=" else out[0].others[0].sql()
        elif not ok:
            for c in _level_columns(node):
                o = m.resolve(c, scope)
                if o is not None and o.leaf_key == origin.leaf_key and o.column == unit_col:
                    unparsed = True
    return value, unparsed


def _unit_question(m: Model, d: dict[str, Any]) -> str:
    """Вопрос ядра про валюту или единицы, ответ на который решает это предупреждение (пусто, если человек уже ответил)."""
    if d.get("answer") or d.get("basis") != "knowledge":
        return ""
    for f in m.kn.facts(d["table"], FactKind.MEASURE):
        if f.data.get("kind") == MIXED_UNITS_KIND and str(f.data.get("name", "")).lower() == d["column"]:
            return question_id("mixed_units", f"{d['table']}.{d['column']}")
    return question_id("currency", d["table"])


def _currency_policy(unit_facts: list[Any]) -> str:
    """Ответ человека про валюту (`currency_policy`): separate, convert, as_is; пусто — не отвечал."""
    for f in unit_facts:
        value = str(f.data.get(F.CURRENCY_POLICY) or f.data.get(F.UNIT_POLICY) or "").lower()
        if value:
            return value
    return ""


def _unit_state(
    m: Model, scope: Scope, agg: exp.Expression, win: exp.Window | None, origin: Origin, unit_col: str
) -> tuple[str, Any]:
    """("ok"|"bad"|"uncertain", причина). У "ok" вторым стоит способ: "separate" (одна валюта отбором или отдельно по каждой) или
    "convert" (переведено в одну по курсу); у остальных — сообщение каталога."""
    leaf = origin.leaf
    if unit_col in m.pins(leaf.scope, leaf.alias):
        return "ok", "separate"
    for g_origin, _wrapped in _grouping_origins(m, scope, win):
        if g_origin.leaf_key == origin.leaf_key and g_origin.column == unit_col:
            return "ok", "separate"
    filt = agg.parent if isinstance(agg.parent, exp.Filter) and agg.parent.this is agg else None
    reason = ""
    if filt is not None:
        cond = filt.args["expression"].this
        value, unparsed = _conj_state(m, scope, cond, origin, unit_col)
        if value is not None:
            return "ok", "separate"
        if unparsed:
            return "uncertain", M("ur_filter_unparsed")
        if any(
            (o := m.resolve(c, scope)) and o.leaf_key == origin.leaf_key and o.column == unit_col
            for c in _level_columns(cond)
        ):
            return "bad", M("ur_filter_names")
    arg = agg.this
    while isinstance(arg, (exp.Paren, exp.Cast, exp.TryCast)):
        arg = arg.this
    if isinstance(arg, exp.Case):
        values: list[str] = []
        converted = 0
        unguarded = False
        for branch in arg.args.get("ifs") or []:
            then = branch.args.get("true")
            if then is None or not _measure_in(m, scope, then, origin):
                continue
            value, unparsed = _conj_state(m, scope, branch.this, origin, unit_col)
            if value is None:
                if unparsed:
                    return "uncertain", M("ur_case_unparsed")
                unguarded = True
                continue
            values.append(value)
            bare = then
            while isinstance(bare, (exp.Paren, exp.Cast, exp.TryCast)):
                bare = bare.this
            if _rate_in(m, scope, then, origin) or not isinstance(bare, exp.Column):
                converted += 1
        default = arg.args.get("default")
        if default is not None and _measure_in(m, scope, default, origin):
            if _rate_in(m, scope, default, origin):
                converted += 1
                values.append("<else>")
            else:
                unguarded = True
        if unguarded:
            return "bad", M("ur_case_unguarded")
        if len(set(values)) > 1 and len(values) - converted > 1:
            return "bad", M("ur_case_mixed")
        if values:
            return "ok", "convert" if converted else "separate"
    inside = list(_level_columns(agg))
    for c in inside:
        o = m.resolve(c, scope)
        if o is not None and o.leaf_key == origin.leaf_key and o.column == unit_col:
            return "uncertain", M("ur_inside")
    if _rate_in(m, scope, agg, origin):
        return "ok", "convert"
    if _having_mentions(m, scope, origin.leaf_key, unit_col):
        return "uncertain", M("ur_having")
    if _unrec_mentions(m, origin.leaf_key, unit_col):
        values = _or_pins(m, origin.leaf_key, unit_col)
        if values is not None:
            return ("bad", M("ur_or_many")) if len(values) > 1 else ("ok", "separate")
        return "uncertain", M("ur_cond_complex")
    return "bad", reason


_UNIT_WORDS = {
    "second": ("time", "s"), "seconds": ("time", "s"), "sec": ("time", "s"), "s": ("time", "s"), "сек": ("time", "s"),
    "minute": ("time", "min"), "minutes": ("time", "min"), "min": ("time", "min"), "мин": ("time", "min"),
    "hour": ("time", "h"), "hours": ("time", "h"), "h": ("time", "h"), "hr": ("time", "h"), "ч": ("time", "h"), "час": ("time", "h"),
    "day": ("time", "d"), "days": ("time", "d"), "d": ("time", "d"), "сут": ("time", "d"), "день": ("time", "d"),
    "g": ("mass", "g"), "kg": ("mass", "kg"), "t": ("mass", "t"), "ton": ("mass", "t"), "кг": ("mass", "kg"), "г": ("mass", "g"),
    "mm": ("length", "mm"), "cm": ("length", "cm"), "m": ("length", "m"), "km": ("length", "km"), "м": ("length", "m"), "км": ("length", "km"),
    "ml": ("volume", "ml"), "l": ("volume", "l"), "л": ("volume", "l"), "мл": ("volume", "ml"),
}


def _norm_unit(unit: str | None) -> tuple[str, str] | None:
    if not unit:
        return None
    key = unit.strip().lower()
    if key in _UNIT_WORDS:
        return _UNIT_WORDS[key]
    if re.fullmatch(r"[A-Za-z]{3}", unit.strip()) and unit.strip().isupper():
        return ("money", unit.strip().upper())
    return None


_CONVERTED = object()


def _unit_of(m: Model, scope: Scope, node: exp.Expression) -> Any:
    """(семейство, единица), None — неизвестно, _CONVERTED — в выражении есть перевод числом (60, 1000…)."""
    while isinstance(node, (exp.Paren, exp.Cast, exp.TryCast, exp.Neg)):
        node = node.this
    if isinstance(node, exp.Column):
        if isinstance(node.this, exp.Star):
            return None
        o = m.resolve(node, scope)
        if o is None or o.table is None or o.column is None:
            return None
        return _norm_unit(m.kn.column_unit(o.table, o.column))
    if isinstance(node, (exp.Sum, exp.Avg, exp.Min, exp.Max)):
        return _unit_of(m, scope, node.this)
    if isinstance(node, exp.Coalesce):
        return _unit_of(m, scope, node.this)
    if isinstance(node, (exp.Mul, exp.Div)):
        left, right = node.left, node.right
        for side in (left, right):
            inner = side
            while isinstance(inner, exp.Paren):
                inner = inner.this
            if isinstance(inner, exp.Literal) and not inner.is_string:
                return _CONVERTED
        lu, ru = _unit_of(m, scope, left), _unit_of(m, scope, right)
        if _CONVERTED in (lu, ru):
            return _CONVERTED
        return None
    if isinstance(node, (exp.Add, exp.Sub)):
        lu, ru = _unit_of(m, scope, node.left), _unit_of(m, scope, node.right)
        if _CONVERTED in (lu, ru):
            return _CONVERTED
        return lu if lu == ru else None
    return None


def _unit_mix(m: Model) -> list[Any]:
    """Сложены или разделены величины в разных единицах без перевода числом."""
    out: list[Any] = []
    for scope in m.select_scopes:
        for node, _w in walk_level(scope.expression):
            if not isinstance(node, (exp.Add, exp.Sub, exp.Div, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.EQ, exp.NEQ)):
                continue
            lu, ru = _unit_of(m, scope, node.left), _unit_of(m, scope, node.right)
            if not isinstance(lu, tuple) or not isinstance(ru, tuple) or lu == ru:
                continue
            if isinstance(node, exp.Div) and lu[0] != ru[0]:
                continue  # «километры на часы», «деньги на штуку»: разные величины, это нормальная скорость или цена
            text = node.sql(dialect="postgres")[:80]
            key = (
                "unit_mix_div" if isinstance(node, exp.Div)
                else "unit_mix_cmp" if not isinstance(node, (exp.Add, exp.Sub))
                else "unit_mix_add"
            )
            out.append(M(key, expr=text, a=lu[1], b=ru[1]))
    return list(dict.fromkeys(out))


def check_units(m: Model, request: CheckRequest) -> Finding:
    problems: list[dict[str, Any]] = []
    unknown: list[Any] = []
    facts: set[str] = set()
    seen: set[tuple[Any, ...]] = set()
    candidates = m.candidates.setdefault("Ч-08", [])
    decisions: list[dict[str, Any]] = []
    for scope, agg, win in _aggregates(m, (exp.Sum, exp.Avg)):
        if _is_distinct(agg):
            continue
        for col in _agg_columns(agg):
            for c, sc, origin in expand_origins(m, scope, col):
                if origin is None:
                    if len(m.sources(sc)) > 1:
                        unknown.append(M("unbound_col", col=c.sql()))
                    continue
                table, column = origin.table, origin.column
                assert table is not None and column is not None
                marker = (id(agg), table, column, origin.leaf_key)
                if marker in seen:
                    continue
                seen.add(marker)
                unit_facts = m.kn.units(table, column)
                if any(f.data.get("unit") for f in unit_facts):
                    facts.update(f.id for f in unit_facts)
                    continue
                by_fact = [f for f in unit_facts if f.data.get("unit_column")]
                basis = "knowledge"
                if by_fact:
                    unit_col = str(by_fact[0].data["unit_column"]).lower()
                    fact_ids = [f.id for f in by_fact]
                else:
                    names = m.kn.column_names(table) or set()
                    currency_cols = sorted(n for n in names if _CURRENCY_NAME.match(n))
                    if currency_cols and _MONEY_NAME.search(column) and not m.kn.is_step(table):
                        unit_col, basis, fact_ids = currency_cols[0], "name", []
                    elif not m.kn.has_facts(table) or m.kn.is_unresolved(table, column):
                        unknown.append(M("unk_table_col", label=m.kn.label(table), column=column))
                        continue
                    else:
                        continue
                facts.update(fact_ids)
                if unit_col == column:
                    continue
                state, why = _unit_state(m, scope, agg, win, origin, unit_col)
                policy = _currency_policy(by_fact) if basis == "knowledge" else ""
                if state == "ok":
                    if policy in ("separate", "convert") and why != policy:
                        problems.append({
                            "aggregate": _agg_label(agg), "table": table, "column": column, "unit_column": unit_col, "basis": basis,
                            "facts": fact_ids, "why": "", "answer": policy, "mode": why,
                        })
                    continue
                if state == "bad" and policy == "as_is":
                    decisions.append({"kind": "currency", "table": table, "column": column, "answer": "as_is"})
                    continue
                if state == "uncertain":
                    unknown.append(M("agg_why", agg=_agg_label(agg), why=why))
                    continue
                entry = {
                    "aggregate": _agg_label(agg),
                    "table": table,
                    "column": column,
                    "unit_column": unit_col,
                    "basis": basis,
                    "facts": fact_ids,
                    "why": why,
                    "assumed": any(f.status in (FactStatus.ASSUMED, FactStatus.STALE) for f in (by_fact or [])),
                }
                if policy in ("separate", "convert"):
                    entry = {**entry, "answer": policy, "mode": "mixed"}
                problems.append(entry)
                candidates.append(
                    {
                        **entry,
                        "scope": scope,
                        "agg": agg,
                        "win": win,
                        "origin": origin,
                        "outer_origin": m.resolve(col, scope),
                        "state": "multiplied",
                    }
                )
    mixed = _unit_mix(m)
    if mixed and not problems:
        return _finding(
            "Ч-08",
            CheckState.WARNING,
            mixed[0],
            M("fix_unit_mix"),
            mixed=mixed[:5],
            facts=sorted(facts),
        )
    if problems:
        d = problems[0]
        if d.get("answer"):
            return _finding(
                "Ч-08", CheckState.WARNING,
                M("unit_answer_" + d["answer"] + "_" + d["mode"], agg=d["aggregate"], table=d["table"], column=d["column"], ucol=d["unit_column"]),
                M("fix_unit_answer_" + d["answer"], ucol=d["unit_column"]), facts=sorted(facts), found=problems[:5],
            )
        how = M("how_assumed") if d.get("assumed") else M("how_knowledge") if d["basis"] == "knowledge" else M("how_name")
        msg = M(
            "unit_bad_why" if d["why"] else "unit_bad",
            agg=d["aggregate"], table=d["table"], column=d["column"], ucol=d["unit_column"], how=how, why=d["why"],
        )
        fix = M("fix_unit_bad", ucol=d["unit_column"])
        return _finding("Ч-08", CheckState.WARNING, msg, fix, facts=sorted(facts), found=problems[:5], question=_unit_question(m, d))
    if unknown:
        return _finding(
            "Ч-08",
            CheckState.NOT_CHECKED,
            M("unit_unsure", list=list(dict.fromkeys(unknown)), hint=_no_knowledge_hint(m)),
            M("fix_unit_study"),
            facts=sorted(facts),
        )
    if decisions:
        return _finding("Ч-08", CheckState.CLEAN, facts=sorted(facts), decisions=decisions)
    return _clean("Ч-08", facts)


# --- Ч-09 -----------------------------------------------------------------------------


def _weighted(m: Model, scope: Scope, col: exp.Column, agg: exp.Expression) -> bool:
    """Несуммируемая величина умножена на количество (цена × количество): сумма верна."""
    node: exp.Expression | None = col.parent
    while node is not None and node is not agg:
        if isinstance(node, exp.Mul):
            for side in (node.left, node.right):
                if col in list(side.find_all(exp.Column)) or side is col:
                    continue
                for other in side.find_all(exp.Column):
                    if isinstance(other.this, exp.Star):
                        continue
                    o = m.resolve(other, scope)
                    if o is not None and o.table and o.column and not m.kn.non_additive(o.table, o.column):
                        return True
        node = node.parent
    return False


def check_balance_over_time(m: Model, request: CheckRequest) -> Finding:
    na_problems: list[dict[str, Any]] = []
    problems: list[dict[str, Any]] = []
    unknown: list[Any] = []
    facts: set[str] = set()
    seen: set[tuple[Any, ...]] = set()
    for scope, agg, win in _aggregates(m, (exp.Sum,)):
        if _is_distinct(agg):
            continue
        for col in _agg_columns(agg):
            for c, sc, origin in expand_origins(m, scope, col):
                if origin is None:
                    if len(m.sources(sc)) > 1:
                        unknown.append(M("unbound_col", col=c.sql()))
                    continue
                table, column = origin.table, origin.column
                assert table is not None and column is not None
                marker = (id(agg), table, column, origin.leaf_key)
                if marker in seen:
                    continue
                seen.add(marker)
                na = m.kn.non_additive(table, column)
                if na:
                    if not _weighted(m, scope, col, agg):
                        na_problems.append(
                            {
                                "aggregate": _agg_label(agg),
                                "table": table,
                                "column": column,
                                "facts": [f.id for f in na],
                                "why": na[0].text,
                                "label": m.kn.label(table),
                                "confirmed": any(f.status is FactStatus.CONFIRMED for f in na),
                            }
                        )
                        facts.update(f.id for f in na)
                    continue
                measures = [f for f in m.kn.measures(table, column) if is_not_over_time(f)]
                confirmed = False
                if measures:
                    basis = "knowledge"
                    fact_ids = [f.id for f in measures]
                    confirmed = any(f.status is FactStatus.CONFIRMED for f in measures)
                    date_names = {str(f.data["date"]).lower() for f in measures if f.data.get("date")}
                    if not date_names:
                        date_names = {d.column for d in m.kn.dates(table) if d.main}
                    if not date_names:
                        date_names = m.kn.date_typed_columns(table)
                elif not m.kn.has_facts(table) or m.kn.is_unresolved(table, column):
                    unknown.append(M("unk_table_col", label=m.kn.label(table), column=column))
                    continue
                else:
                    continue
                facts.update(fact_ids)
                leaf = origin.leaf
                if date_names & m.pins(leaf.scope, leaf.alias):
                    continue
                grouped = any(
                    g.leaf_key == origin.leaf_key and g.column in date_names and not wrapped
                    for g, wrapped in _grouping_origins(m, scope, win)
                )
                if grouped:
                    continue
                or_values = [_or_pins(m, origin.leaf_key, d) for d in date_names]
                if any(v is not None and len(v) == 1 for v in or_values):
                    continue
                if any(_unrec_mentions(m, origin.leaf_key, d) for d, v in zip(date_names, or_values) if v is None):
                    unknown.append(M("bal_unk_date", table=table, column=column))
                    continue
                problems.append(
                    {
                        "aggregate": _agg_label(agg),
                        "table": table,
                        "column": column,
                        "dates": sorted(date_names),
                        "basis": basis,
                        "confirmed": confirmed,
                        "assumed": any(f.status in (FactStatus.ASSUMED, FactStatus.STALE) for f in measures),
                        "facts": fact_ids,
                    }
                )
    if na_problems:
        d = na_problems[0]
        msg = M("na_sum", agg=d["aggregate"], label=d["label"], column=d["column"], why=d["why"])
        fix = M("fix_na")
        state = CheckState.BLOCKED if any(p["confirmed"] for p in na_problems) else CheckState.WARNING
        return _finding("Ч-09", state, msg, fix, facts=sorted(facts), found=na_problems[:5])
    if problems:
        d = problems[0]
        dates = ", ".join(d["dates"]) or M("bal_dates_unknown")
        how = M("bal_how_assumed") if d["basis"] == "knowledge" and not d["confirmed"] and d.get("assumed") else M("bal_how_knowledge") if d["basis"] == "knowledge" else M("bal_how_name")
        msg = M("bal_sum", agg=d["aggregate"], table=d["table"], column=d["column"], how=how, dates=dates)
        fix = M("fix_bal", dates=dates)
        state = CheckState.BLOCKED if any(p["confirmed"] for p in problems) else CheckState.WARNING
        return _finding("Ч-09", state, msg, fix, facts=sorted(facts), found=problems[:5])
    if unknown:
        return _finding(
            "Ч-09",
            CheckState.NOT_CHECKED,
            M("bal_unsure", list=list(dict.fromkeys(unknown)), hint=_no_knowledge_hint(m)),
            M("fix_bal_study"),
            facts=sorted(facts),
        )
    return _clean("Ч-09", facts)


# --- Ч-12 -----------------------------------------------------------------------------


def _limit_of(expression: exp.Expression) -> exp.Expression | None:
    limit = expression.args.get("limit")
    if limit is None:
        return None
    value = limit.args.get("expression") or limit.args.get("count")
    if value is None or isinstance(value, exp.Null):
        return None
    return limit


def _has_total_function(scope: Scope) -> bool:
    return any(isinstance(n, (exp.Sum, exp.Count, exp.Avg)) for n, _w in walk_level(scope.expression))


def _feeds_total(scope: Scope) -> bool:
    """Поверх строк этого подзапроса (или цепочки подзапросов) считается итог."""
    consumer: Scope | None = scope
    steps = 0
    while consumer is not None and steps < 8:
        if isinstance(consumer.expression, exp.Select) and consumer is not scope and _has_total_function(consumer):
            return True
        if consumer.scope_type is ScopeType.SUBQUERY:
            break
        consumer = consumer.parent
        steps += 1
    return False


_RANKING = (exp.RowNumber, exp.Rank, exp.DenseRank)
_BOUND_OPS = {"<", "<=", "=", "between", "in"}


def _ranking_window(m: Model, scope: Scope, origin: Origin) -> exp.Window | None:
    last = origin.leaf
    if origin.table is not None:
        return None
    expr = m.projection_expr(last.scope, last.alias, last.column)
    if isinstance(expr, exp.Window) and isinstance(expr.this, _RANKING):
        return expr
    return None


def _bound_value(pred: Pred) -> int | None:
    try:
        nums = [int(o.this) for o in pred.others if isinstance(o, exp.Literal) and not o.is_string]
    except ValueError:
        return None
    if not nums:
        return None
    value = max(nums)
    return value - 1 if pred.op == "<" else value


def check_truncated(m: Model, request: CheckRequest) -> Finding:
    result = request.result
    if result is not None and result.truncated:
        return _finding(
            "Ч-12",
            CheckState.BLOCKED,
            M("trunc_result", rows=result.rows),
            M("fix_trunc"),
            rows=result.rows,
        )
    problems: list[Any] = []
    uncertain: list[Any] = []
    for scope in m.scopes:
        expr = scope.expression
        limit = _limit_of(expr)
        if limit is None:
            continue
        ordered = bool(expr.args.get("order"))
        text = limit.sql(dialect="postgres")
        if scope.scope_type is ScopeType.SUBQUERY:
            parent = expr.parent
            while isinstance(parent, (exp.Subquery, exp.Paren)):
                parent = parent.parent
            if not ordered and not isinstance(parent, exp.Exists):
                problems.append(M("lim_nested", text=text))
            continue
        if scope.parent is None:
            if not ordered:
                problems.append(M("lim_top", text=text))
            continue
        consumer: Scope | None = scope.parent
        while consumer is not None and consumer.is_set_operation:
            consumer = consumer.parent
        if not ordered:
            problems.append(M("lim_sub", text=text))
        elif consumer is not None and isinstance(consumer.expression, exp.Select) and _has_total_function(consumer):
            problems.append(M("lim_total", text=text))

    # Отбор по номеру строки: row_number() / rank() в подзапросе и rn <= N снаружи — тот же LIMIT.
    for scope in m.select_scopes:
        for pred in m.preds(scope):
            if pred.op not in _BOUND_OPS or pred.outer:
                continue
            origin = m.resolve(pred.col, scope)
            if origin is None:
                continue
            window = _ranking_window(m, scope, origin)
            if window is None:
                continue
            bound = _bound_value(pred)
            has_partition = bool(window.args.get("partition_by"))
            if has_partition and bound is not None and bound <= 1:
                continue  # «последняя запись на ключ» — дедупликация, а не обрезка
            label = M("rn_label", col=pred.col.name, op=pred.op)
            if not window.args.get("order"):
                problems.append(M("rn_noorder", label=label))
            elif _has_total_function(scope) or _feeds_total(scope):
                problems.append(M("rn_total", label=label))
        for node, _outer in m.unrecognized(scope):
            for c in _level_columns(node):
                o = m.resolve(c, scope)
                if o is not None and _ranking_window(m, scope, o) is not None:
                    uncertain.append(M("rn_unrec"))
    if problems:
        return _finding(
            "Ч-12",
            CheckState.WARNING,
            M("trunc_list", list=list(dict.fromkeys(problems))),
            M("fix_trunc_list"),
            problems=list(dict.fromkeys(problems)),
        )
    if uncertain:
        return _finding(
            "Ч-12",
            CheckState.NOT_CHECKED,
            M("trunc_unsure", list=list(dict.fromkeys(uncertain))),
            M("fix_trunc_unsure"),
        )
    return _clean("Ч-12")


TEXT_CHECKS: dict[str, Callable[[Model, CheckRequest], Finding]] = {
    "Ч-02": check_fanout,
    "Ч-03": check_partial_key,
    "Ч-06": check_period,
    "Ч-07": check_main_date,
    "Ч-08": check_units,
    "Ч-09": check_balance_over_time,
    "Ч-12": check_truncated,
}


from analyst.checks.versions import check_versions  # noqa: E402  (регистрация после определения помощников)

from analyst.checks.traps import check_avg_of_avg, check_time_traps  # noqa: E402

TEXT_CHECKS["Ч-14"] = check_versions
TEXT_CHECKS["Ч-10"] = check_avg_of_avg
TEXT_CHECKS["Ч-15"] = check_time_traps

from analyst.checks.lost_rows import check_inner_turned, check_lost_rows  # noqa: E402

TEXT_CHECKS["Ч-04"] = check_lost_rows
TEXT_CHECKS["Ч-05"] = check_inner_turned
