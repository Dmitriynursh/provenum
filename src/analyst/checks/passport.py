"""Сборка паспорта числа: отборы, период, таблицы, использованные знания, допущения."""

from __future__ import annotations

from collections.abc import Sequence

from sqlglot import exp

from analyst.checks.know import KnowledgeIndex
from analyst.checks.model import (
    Model,
    ParseFailure,
    conjuncts,
    params_in,
    parse_sql,
    restore_params,
)
from analyst.checks.period_attr import column_period
from analyst.checks.reading import column_reading
from analyst.checks.text_checks import _period_side
from analyst.text import M
from analyst.contracts import (
    CheckRequest,
    DateRange,
    Knowledge,
    FactStatus,
    Finding,
    Passport,
    Result,
)


class SqlPassportBuilder:
    """Реализует протокол PassportBuilder."""

    def build(
        self,
        result: Result,
        column: str,
        findings: tuple[Finding, ...],
        knowledge: Knowledge,
    ) -> Passport:
        return build_passport(result, column, findings, knowledge)

    def reading(self, result: Result, column: str, knowledge: Knowledge) -> str | None:
        """Фраза «что посчитано в колонке» (`Passport.reading` окна): из SQL и знаний, без модели; None — не выводится."""
        return column_reading(result.query.sql, column, knowledge)


def build_passport(
    result: Result,
    column: str,
    findings: Sequence[Finding],
    knowledge: Knowledge,
    *,
    unit: str | None = None,
) -> Passport:
    """Паспорт на результат и колонку. Не разобралось — строится всё равно, причина в assumptions."""
    request = CheckRequest(result.query, knowledge, result=result)
    if unit is None:
        unit = next((c.unit for c in result.columns if c.name == column), None)

    kn = KnowledgeIndex(request.knowledge)
    assumptions: list[str] = []
    filters: list[str] = []
    tables: tuple[str, ...] = ()
    period: DateRange | None = None
    period_column: str | None = None
    used_tables: list[str] = []

    try:
        model = Model(parse_sql(request.query.sql), kn)
    except ParseFailure as exc:
        model = None
        assumptions.append(M("pass_unparsed", reason=exc.message))
    except Exception as exc:  # noqa: BLE001
        model = None
        assumptions.append(M("pass_unparsed", reason=M("parse_structure", kind=type(exc).__name__)))

    if model is not None:
        used_tables = model.table_names()
        tables = tuple(used_tables)
        names = set(model.parsed.param_names)
        found, unshown = collect_filters(model)
        filters.extend(found)
        if unshown:
            assumptions.append(M("pass_partial", list=unshown))
        got = column_period(model, column, dict(request.query.params))
        if got.status == "ok":
            period, period_column = got.period, got.column
            assumptions.append(M("pass_period_col", col=period_column))
            months, days = got.shift
            if months or days:
                assumptions.append(_shift_note(months, days))
        else:
            filters.extend(t for t in got.texts if t not in filters)  # условие на период остаётся отбором текстом

    # знания: использованные проверками и всё, что влияет на числа в задействованных таблицах
    wanted: dict[str, None] = {}
    for finding in findings:
        for fact_id in finding.evidence.get("facts", []):
            wanted[fact_id] = None
    for finding in findings:
        for decision in finding.evidence.get("decisions", []):
            if decision.get("kind") == "duplicates":
                assumptions.append(M("pass_dup_decision", table=decision["table"]))
            elif decision.get("kind") == "pairs":
                assumptions.append(M("pass_pairs_decision", table=decision["table"], other=decision["other"]))
            elif decision.get("kind") == "dangling_filtered":
                assumptions.append(M("pass_filtered_decision", table=decision["table"], other=decision["other"], rows=decision.get("rows", 0)))
            elif decision.get("kind") == "dangling":
                assumptions.append(M("pass_dangling_decision", table=decision["table"], other=decision["other"], rows=decision.get("rows", 0)))
            elif decision.get("kind") == "rule":
                assumptions.append(M("pass_rule_decision", table=decision["table"], cond=decision["cond"]))
            elif decision.get("kind") == "currency":
                assumptions.append(M("pass_currency_decision", table=decision["table"], column=decision["column"]))
            elif decision.get("kind") == "different":
                assumptions.append(M("pass_different_decision", table=decision["table"], other=decision["other"]))
            elif decision.get("kind") == "union":
                assumptions.append(M("pass_union_decision", table=decision["table"], other=decision["other"]))
    known: list[tuple[str, FactStatus]] = []
    for fact in request.knowledge.facts():
        if fact.status is FactStatus.REJECTED:
            continue
        on_used_table = fact.table.lower() in used_tables and fact.affects_numbers
        if fact.id in wanted or on_used_table:
            known.append((fact.id, fact.status))
            if fact.status in (FactStatus.ASSUMED, FactStatus.STALE):
                assumptions.append(fact.text)

    return Passport(
        result=result.ref,
        column=column,
        unit=unit,
        source=request.query.source,
        executed_at=result.executed_at,
        period=period,
        period_column=period_column,
        filters=tuple(filters),
        tables=tables,
        knowledge=tuple(known),
        assumptions=tuple(dict.fromkeys(assumptions)),
        checks=tuple(findings),
        truncated=result.truncated,
    )


def _shift_note(months: int, days: int) -> M:
    """Допущение о сдвиге периода: «период сдвинут на 1 год назад»."""
    if months and not days and months % 12 == 0:
        n, key = abs(months) // 12, "year"
    elif months and not days:
        n, key = abs(months), "month"
    else:
        n, key = abs(months * 30 + days), "day"
    return M(f"pass_shift_{key}_{'back' if (months or days) < 0 else 'fwd'}", n=n)


def _is_join_equality(node: exp.Expression) -> bool:
    return isinstance(node, exp.EQ) and node.left.find(exp.Column) is not None and node.right.find(exp.Column) is not None \
        and node.left.find(exp.Literal) is None and node.right.find(exp.Literal) is None


def collect_filters(model: Model) -> tuple[list[str], list[str]]:
    """Условия, которые меняют, какие строки попали в число: WHERE, ON (кроме равенств соединения), HAVING, FILTER внутри
    агрегата, во всех CTE и подзапросах. Второе — чего в отборах показать нельзя (причины неполноты)."""
    filters: list[str] = []
    unshown: list[str] = []

    def add(node: exp.Expression, key: str = "") -> None:
        if any(_period_side(n) for n in _names_in(node)):
            return
        sql = restore_params(node.sql(dialect="postgres"))
        text = M(key, sql=sql) if key else sql
        if text not in filters:
            filters.append(text)

    for scope in model.select_scopes:
        sel = scope.expression
        where = sel.args.get("where")
        if where is not None:
            for node in conjuncts(where.this):
                add(node)
        for join in sel.args.get("joins") or []:
            for node in conjuncts(join.args.get("on")):
                if not _is_join_equality(node):
                    add(node, "flt_join")
        having = sel.args.get("having")
        if having is not None:
            for node in conjuncts(having.this):
                add(node, "flt_having")
        if sel.args.get("limit") is not None or sel.args.get("offset") is not None:
            unshown.append(M("unsh_limit"))
        distinct = sel.args.get("distinct")
        if distinct is not None and distinct.args.get("on") is not None:
            unshown.append(M("unsh_distinct_on"))
        if sel.args.get("sample") is not None:
            unshown.append(M("unsh_sample"))
    for flt in model.tree.find_all(exp.Filter):
        cond = flt.args.get("expression")
        if cond is not None:
            add(cond.this, "flt_agg")
    if any(c.find_ancestor(exp.AggFunc) is not None for c in model.tree.find_all(exp.Case)):
        unshown.append(M("unsh_case"))
    return filters, list(dict.fromkeys(unshown))


def _names_in(node: exp.Expression) -> list[str]:
    return params_in(node)
