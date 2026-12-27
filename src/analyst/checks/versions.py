"""Ч-14 по тексту: периоды действия и версии строк не учтены.

Срабатывает, когда запрос считает число по таблице, у которой у сущности несколько строк (периоды «с … по …» или
версии), а ни период действия, ни версия не ограничены. Верные приёмы молчат: условие на дату внутри периода,
пересечение периодов, отбор действующих (`valid_to IS NULL`, `is_current`), `row_number()`/`DISTINCT ON`/`max(version)`
по сущности, `NOT EXISTS` более новой версии. Без доказательства из данных — не выше предупреждения.
"""

from __future__ import annotations

from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.model import Model
from analyst.text import M
from analyst.knowledge.answers import question_id
from analyst.checks.period_length import length_leaves, period_length_issues
from analyst.checks.temporal import Temporal, constant_pins, end_inclusive_of, mentioned, period_edges, temporal_info
from analyst.checks.text_checks import (
    _aggregates,
    _clean,
    _feeds_total,
    _group_columns,
    _finding,
    _is_distinct,
    _no_knowledge_hint,
)
from analyst.contracts import CheckRequest, CheckState, Finding
from analyst.text import M


def _scope_aggregates(m: Model, scope: Any) -> list[exp.Expression]:
    return [
        agg
        for s, agg, _w in _aggregates(m, (exp.Sum, exp.Avg, exp.Count))
        if s is scope and not _is_distinct(agg)
    ]


def _all_scope_aggregates(m: Model, scope: Any) -> list[exp.Expression]:
    return [agg for s, agg, _w in _aggregates(m, (exp.Sum, exp.Avg, exp.Count)) if s is scope]


def check_versions(m: Model, request: CheckRequest) -> Finding:
    problems: list[dict[str, Any]] = []
    boundary: list[dict[str, Any]] = []
    unknown: list[str] = []
    facts: set[str] = set()
    report_on_periods = length_leaves(m)
    for scope in m.select_scopes:
        aggs = _scope_aggregates(m, scope)
        any_aggs = _all_scope_aggregates(m, scope)  # с различными: «сколько разных» по периодам считает всю историю
        feeds = _feeds_total(scope)
        counting = any(isinstance(a, exp.Count) for a in aggs)
        only_counts = bool(aggs) and all(isinstance(a, exp.Count) for a in aggs)
        group_cols = {
            (o.leaf_key, o.column)
            for col, _w in _group_columns(m, scope)
            if (o := m.resolve(col, scope)) is not None
        }
        for alias, (node, source) in m.sources(scope).items():
            if not isinstance(node, exp.Table) or isinstance(source, Scope):
                continue
            table = m.physical_name(node)
            if table is None:
                continue
            info = temporal_info(m.kn, table)
            if info is None:
                if (aggs or feeds) and not m.kn.has_facts(table) and not m.kn.any_facts:
                    unknown.append(table)
                continue
            leaf = (id(scope.expression), alias)
            if leaf in report_on_periods and info.validity:
                continue  # длина периода — отчёт о самих периодах; края и «+ 1» смотрит period_length_issues
            collapsed = bool(info.entity) and all((leaf, e) in group_cols for e in info.entity)
            periodic = bool(info.validity or info.periods_role)
            distinct_only = periodic and not aggs and bool(any_aggs)
            if not (aggs or distinct_only or (feeds and not collapsed)):
                continue  # нет числа, а подзапрос со свёрткой по сущности (MAX(version) на сущность) даёт по строке
            facts.update(info.facts)
            if only_counts and info.entity and all((leaf, e) in group_cols for e in info.entity):
                continue  # число строк на сущность (длина истории) — осознанный счёт по группе-сущности
            found = _evaluate(m, scope, alias, leaf, info, counting, table, distinct_only)
            if found and found.get("state") == "unknown":
                boundary.append(found)
            elif found:
                problems.append(found)
    lengths, length_unknown = period_length_issues(m)
    problems += lengths
    boundary += [{**u, "state": "unknown"} for u in length_unknown]
    from analyst.checks.answers import rule_findings

    rules = rule_findings(m)
    for r in rules:
        facts.add(r["fact"])
    for r in rules:
        if r["kind"] in ("missing", "stale"):
            problems.append({"message": M("rule_" + r["kind"], table=r["table"], cond=r["cond"]), "fix": M("fix_rule_" + r["kind"], cond=r["cond"])})
        elif r["kind"] == "unclear":
            boundary.append({"state": "unknown", "message": M("rule_unclear", table=r["table"], cond=r["cond"]), "fix": M("fix_rule_unclear", cond=r["cond"])})
    if problems:
        d = problems[0]
        return _finding(
            "Ч-14", CheckState.WARNING, d["message"], d["fix"], facts=sorted(facts), found=problems[:5], question=d.get("question", "")
        )
    if boundary:
        d = boundary[0]
        return _finding("Ч-14", CheckState.NOT_CHECKED, d["message"], d["fix"], facts=sorted(facts))
    if unknown:
        return _finding(
            "Ч-14",
            CheckState.NOT_CHECKED,
            M("ver_unsure", names=list(dict.fromkeys(unknown)), hint=_no_knowledge_hint(m)),
            M("fix_ver_study"),
            facts=sorted(facts),
        )
    intended = [{"kind": "rule", "table": r["table"], "cond": r["cond"]} for r in rules if r["kind"] == "intended"]
    if intended:
        return _finding("Ч-14", CheckState.CLEAN, facts=sorted(facts), decisions=intended)
    return _clean("Ч-14", facts)


def _evaluate(m: Model, scope: Any, alias: str, leaf: tuple[int, str], info: Temporal, counting: bool, table: str, distinct_only: bool = False) -> dict[str, Any] | None:
    how = M("how_col_name") if info.basis == "name" else M("how_assumed") if info.assumed else M("how_knowledge")
    # 1. периоды действия и версии
    if info.validity or info.version or info.periods_role:
        cols = info.temporal_columns | info.current
        if info.periods_role and not info.validity and not info.version:
            cols = m.kn.date_typed_columns(table) | info.current
        if info.version and not info.validity and info.multi_share == 0.0:
            return None  # данные показали: больше одной версии нет ни у одной сущности
        if info.pick in ("last", "first", "all") and info.version and not info.validity and not info.periods_role:
            issue = _pick_issue(m, table, leaf, info)
            if issue == "ok":
                return None
            if issue is not None:
                return issue
        if mentioned(m, leaf, cols):
            if info.version and not info.validity and not info.periods_role:
                pinned, values = constant_pins(m, leaf, info.version)
                if pinned and not mentioned(m, leaf, cols, ignore=pinned):
                    return {
                        "table": table,
                        "basis": info.basis,
                        "message": M("ver_pinned", table=table, how=how, cols=", ".join(sorted(info.version)), values=", ".join(dict.fromkeys(values))),
                        "fix": M("fix_ver_pinned"),
                    }
            return _lost_last_day(m, scope, alias, table, info)
        if info.validity:
            if distinct_only:
                tail = M("tail_validity_distinct")
            else:
                tail = M("tail_validity_count" if counting else "tail_validity_values")
            fix = M("fix_ver_validity", a=sorted(info.validity)[0], b=sorted(info.validity)[-1], date=M("ph_date"))
            message = M("ver_validity", table=table, how=how, cols=", ".join(sorted(info.validity)), tail=tail)
        else:
            tail = M("tail_version_count" if counting else "tail_version_values")
            fix = M("fix_ver_version", entity=", ".join(info.entity) or M("ph_entity"), ver=sorted(info.version)[0])
            message = M("ver_version", table=table, how=how, cols=", ".join(sorted(info.version)), tail=tail)
        return {
            "table": table,
            "basis": info.basis,
            "message": message,
            "fix": fix,
            "question": question_id("row_versions", f"{table}|{','.join(sorted(info.version_key))}") if info.version and not info.pick and info.version_key else "",
        }
    # 2. признак «действующая запись» и флаги удаления — только по именам
    if info.current and not mentioned(m, leaf, info.current):
        return {
            "table": table,
            "basis": "name",
            "message": M("ver_current", table=table, cols=", ".join(sorted(info.current))),
            "fix": M("fix_ver_current", col=sorted(info.current)[0]),
        }
    if info.deleted and not mentioned(m, leaf, info.deleted):
        return {
            "table": table,
            "basis": "name",
            "message": M("ver_deleted", table=table, cols=", ".join(sorted(info.deleted))),
            "fix": M("fix_ver_deleted", col=sorted(info.deleted)[0]),
        }
    return None


def _lost_last_day(m: Model, scope: Any, alias: str, table: str, info: Temporal) -> dict[str, Any] | None:
    """Конец периода включительный (`end_inclusive: true`), а запрос сравнивает с концом строго: последний день
    каждого периода не попадает ни в один. Дублей нет, но день потерян."""
    inclusive = end_inclusive_of(m, table)
    if not info.validity or inclusive is False:
        return None
    edges = period_edges(m, scope, alias, table)
    if edges is None or edges.current:
        return None
    bounded = edges.bounded_by()
    if bounded and all(kinds == {"strict"} for kinds in bounded.values()) and inclusive is None:
        return {
            "state": "unknown",
            "table": table,
            "basis": info.basis,
            "message": M("ver_end_unknown", table=table, end=edges.end),
            "fix": M("fix_ver_end_unknown", end=edges.end),
        }
    if bounded and all(kinds == {"strict"} for kinds in bounded.values()):
        return {
            "table": table,
            "basis": info.basis,
            "message": M("ver_end_lost", table=table, end=edges.end),
            "fix": M("fix_ver_end_lost", end=edges.end),
        }
    return None


def _pick_issue(m: Model, table: str, leaf: tuple[int, str], info: Temporal) -> dict[str, Any] | str | None:
    """Ответ `version_pick` против запроса: "ok", находка-словарь или None (ответа нечем проверить: общее правило решает дальше)."""
    from analyst.checks.answers import version_direction

    direction = version_direction(m, leaf, info.version, table)
    cols = ", ".join(sorted(info.version))
    if info.pick == "all":
        if direction == "none":
            return "ok"  # человек ответил «считать все версии»
        if direction in ("last", "first"):
            return {"table": table, "basis": info.basis, "message": M("vp_all_but_one", table=table, cols=cols, pick=M("word_" + direction)), "fix": M("fix_vp_all")}
    elif direction == info.pick:
        return "ok"
    elif direction == "none":
        return {"table": table, "basis": info.basis, "message": M("vp_missing", table=table, cols=cols, pick=M("word_" + info.pick)), "fix": M("fix_vp_pick", cols=cols, pick=M("word_" + info.pick))}
    elif direction in ("last", "first"):
        return {"table": table, "basis": info.basis, "message": M("vp_other", table=table, cols=cols, want=M("word_" + info.pick), got=M("word_" + direction)),
                "fix": M("fix_vp_pick", cols=cols, pick=M("word_" + info.pick))}
    return {"state": "unknown", "table": table, "basis": info.basis, "message": M("vp_unknown", table=table, cols=cols), "fix": M("fix_vp_unknown")}
    return None
