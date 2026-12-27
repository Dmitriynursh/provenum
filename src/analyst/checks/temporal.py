"""Периоды действия и версии строк: что знаем о таблице и ограничил ли запрос период или версию.

Формат знаний:
- два знания `date` с `role: valid_from` / `valid_to` (`pair` — вторая колонка);
- `table` с `role: периоды` и `entity`;
- `key` с `columns`, `entity`, `version`, `multi_share`.
Имена колонок (`valid_from`, `version`…) только подсказка, когда знаний нет: помечается `basis: name`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.know import KnowledgeIndex
from analyst.checks.model import Model, conjuncts_nnf, unwrap_column
from analyst.knowledge import fields as F
from analyst.contracts import FactKind, FactStatus


@dataclass
class Temporal:
    table: str
    validity: set[str] = field(default_factory=set)  # колонки «с … по …»
    version: set[str] = field(default_factory=set)  # колонка порядка версий
    entity: list[str] = field(default_factory=list)
    multi_share: float | None = None
    overlap: float | None = None  # доля сущностей с пересекающимися периодами (знание `table`, `role: периоды`)
    periods_role: bool = False
    deleted: set[str] = field(default_factory=set)  # флаги удаления (по имени)
    current: set[str] = field(default_factory=set)  # флаги «действующая запись» (по имени)
    version_key: list[str] = field(default_factory=list)  # колонки ключа с версией: по ним номер вопроса row_versions
    assumed: bool = False  # хотя бы одно из знаний о периодах и версиях только предположено программой
    pick: str = ""  # ответ человека `version_pick`: last, first, all, by_question
    facts: list[str] = field(default_factory=list)
    basis: str = "knowledge"  # knowledge | name

    @property
    def temporal_columns(self) -> set[str]:
        return self.validity | self.version

    @property
    def any(self) -> bool:
        return bool(self.validity or self.version or self.periods_role)


def _names(value: object) -> list[str]:
    if isinstance(value, str):
        return [value.lower()]
    if isinstance(value, (list, tuple)):
        return [str(v).lower() for v in value]
    return []


def temporal_info(kn: KnowledgeIndex, table: str) -> Temporal | None:
    info = Temporal(table)
    for fact in kn.facts(table, FactKind.TABLE):
        if str(fact.data.get("role", "")).lower() in ("периоды", "periods"):
            info.periods_role = True
            info.entity = _names(fact.data.get(F.ENTITY)) or info.entity
            share = fact.data.get("overlap")
            if isinstance(share, (int, float)) and not isinstance(share, bool):
                info.overlap = float(share)
            info.facts.append(fact.id)
    info.validity = kn.validity_columns(table)
    if info.validity:
        info.facts += [d.fact.id for d in kn.dates(table) if d.column in info.validity]
        info.assumed = info.assumed or any(d.fact.status in (FactStatus.ASSUMED, FactStatus.STALE) for d in kn.dates(table) if d.column in info.validity)
    for fact in kn.facts(table, FactKind.KEY):
        version = _names(fact.data.get(F.VERSION))
        if version:
            info.version |= set(version)
            info.assumed = info.assumed or fact.status in (FactStatus.ASSUMED, FactStatus.STALE)
            info.pick = str(fact.data.get(F.VERSION_PICK) or "").lower() or info.pick
            info.version_key = [str(c) for c in fact.data.get(F.COLUMNS) or []] or info.version_key
            info.entity = _names(fact.data.get(F.ENTITY)) or info.entity
            share = fact.data.get(F.MULTI_SHARE)
            if isinstance(share, (int, float)):
                info.multi_share = float(share)
            info.facts.append(fact.id)
    hints = kn.name_hints(table)
    info.deleted, info.current = hints["deleted"], hints["current"]
    if not info.any and (hints["validity"] or hints["version"]):
        info.validity, info.version, info.basis = set(hints["validity"]), set(hints["version"]), "name"
    if not (info.any or info.deleted or info.current):
        return None
    return info


_RESTRICTING = (exp.Where, exp.Having, exp.Group, exp.Order, exp.Window, exp.Join, exp.Distinct)


def mentioned(m: Model, leaf_key: tuple[int, str], columns: set[str], ignore: set[int] | None = None) -> bool:
    """Колонка этого экземпляра таблицы стоит в условии, группировке, порядке или окне (в агрегате — нет: MAX(valid_from) строки не отбирает) — где угодно в запросе
    (в том числе во вложенных подзапросах и в других CTE). Просто в списке выбора — не считается."""
    if not columns:
        return False
    by_expr = {id(s.expression): s for s in m.scopes}
    for col in m.tree.find_all(exp.Column):
        if isinstance(col.this, exp.Star) or col.name.lower() not in columns or (ignore and id(col) in ignore):
            continue
        sel = col.parent_select
        scope = by_expr.get(id(sel)) if sel is not None else None
        if scope is None:
            continue
        origin = m.resolve(col, scope)
        if origin is None or origin.leaf_key != leaf_key or origin.column not in columns:
            continue
        node: exp.Expression | None = col.parent
        while node is not None and node is not sel:
            if isinstance(node, _RESTRICTING):
                return True
            node = node.parent
    return False


def limited(m: Model, leaf_key: tuple[int, str], info: Temporal) -> bool:
    """Запрос ограничил период действия или версию (любым приёмом: условие на дату, отбор действующих,
    max(version), row_number(), DISTINCT ON, NOT EXISTS более новой версии)."""
    cols = info.temporal_columns | info.current
    return mentioned(m, leaf_key, cols)


# --- уникальность стороны «период» при отборе по дате ------------------------------------


def _disjuncts(node: exp.Expression) -> list[exp.Expression]:
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Or):
        return _disjuncts(node.left) + _disjuncts(node.right)
    return [node]


_FLIP = {exp.GT: exp.LT, exp.GTE: exp.LTE, exp.LT: exp.GT, exp.LTE: exp.GTE}


@dataclass
class PeriodEdges:
    """Как запрос ограничил период действия экземпляра таблицы."""

    start: str
    end: str
    lower: set[str] = field(default_factory=set)  # X (текст) в «начало <= X»
    upper: dict[str, set[str]] = field(default_factory=dict)  # X -> {"strict", "incl"} для сравнения с концом
    current: bool = False  # отобраны действующие (конец IS NULL)

    def bounded_by(self) -> dict[str, set[str]]:
        return {x: kinds for x, kinds in self.upper.items() if x in self.lower}


def end_inclusive_of(m: Model, table: str) -> bool | None:
    """Знание `end_inclusive` пары «с … по …»: True, False или None — не выяснено."""
    for d in m.kn.dates(table):
        if d.role in ("valid_from", "valid_to") and "end_inclusive" in d.fact.data:
            value = d.fact.data["end_inclusive"]
            if isinstance(value, bool):
                return value
    return None


def period_edges(m: Model, scope: Scope, alias: str, table: str) -> PeriodEdges | None:
    roles = {d.role: d.column for d in m.kn.dates(table) if d.role in ("valid_from", "valid_to")}
    start, end = roles.get("valid_from"), roles.get("valid_to")
    sel = scope.expression
    if not start or not end or not isinstance(sel, exp.Select):
        return None
    edges = PeriodEdges(start, end)
    nodes: list[exp.Expression] = []
    where = sel.args.get("where")
    if where is not None:
        nodes += [n for n, neg in conjuncts_nnf(where.this) if not neg]
    for join in sel.args.get("joins") or []:
        nodes += [n for n, neg in conjuncts_nnf(join.args.get("on")) if not neg]

    def own(col: exp.Expression) -> str | None:
        c, _w = unwrap_column(col)
        if c is None:
            return None
        o = m.resolve(c, scope)
        if o is None or o.steps[0].scope_key != id(sel) or o.steps[0].alias != alias:
            return None
        return o.column if o.column in (start, end) else None

    def mentions_own(node: exp.Expression) -> bool:
        return any(own(c) is not None for c in node.find_all(exp.Column))

    for node in nodes:
        if isinstance(node, exp.Between):
            if own(node.args["low"]) == start and own(node.args["high"]) == end and not mentions_own(node.this):
                x = node.this.sql()
                edges.lower.add(x)
                edges.upper.setdefault(x, set()).add("incl")  # BETWEEN включает конец
            continue
        parts = _disjuncts(node)
        found: list[tuple[str, str, str]] = []  # (край, X, строгость)
        ok_parts = True
        for part in parts:
            if isinstance(part, exp.Is) and own(part.this) == end and isinstance(part.expression, exp.Null):
                found.append(("null_end", "", ""))
                continue
            kind = next((c for c in (exp.GT, exp.GTE, exp.LT, exp.LTE) if isinstance(part, c)), None)
            if kind is None:
                ok_parts = False
                break
            left, right = part.left, part.right
            lo, ro = own(left), own(right)
            if lo and not ro and not mentions_own(right):
                col, x, op = lo, right.sql(), kind
            elif ro and not lo and not mentions_own(left):
                col, x, op = ro, left.sql(), _FLIP[kind]
            else:
                ok_parts = False
                break
            if col == start and op in (exp.LT, exp.LTE):  # начало <= X
                found.append(("from", x, ""))
            elif col == end and op in (exp.GT, exp.GTE):  # конец > X или конец >= X
                found.append(("to", x, "strict" if op is exp.GT else "incl"))
            else:
                ok_parts = False
                break
        if not ok_parts or not found:
            continue
        kinds = {k for k, _x, _s in found}
        xs = {x for k, x, _s in found if k != "null_end"}
        if len(parts) == 1 and kinds == {"null_end"}:
            edges.current = True
        elif kinds <= {"to", "null_end"} and "to" in kinds and len(xs) == 1:
            x = next(iter(xs))
            edges.upper.setdefault(x, set()).update(st for k, _x, st in found if k == "to")
        elif kinds == {"from"} and len(xs) == 1:
            edges.lower |= xs
    return edges


@dataclass
class PeriodVerdict:
    state: bool | None  # True — одна строка периода на факт доказана; False — доказано, что может быть две; None — не знаем
    facts: list[str]
    note: str = ""


def period_unique(m: Model, scope: Scope, alias: str, table: str, cols: set[str]) -> PeriodVerdict | None:
    """Строка периода единственна на сущность и дату, если известно, что периоды не пересекаются (`overlap` = 0),
    соединение покрывает `entity`, а запрос ограничил период ОБОИМИ краями одной датой либо отобрал действующих.
    Периоды встык: при `end_inclusive: false` дата на стыке попадает в два периода при нестрогом сравнении с концом
    (`<=`, `BETWEEN`), доказано только строгое `<`; при `end_inclusive: true` нестрогое верно; не выяснено — доказано
    только строгое. None — правило не применимо (молчать нельзя, дальше решают ключи)."""
    info = temporal_info(m.kn, table)
    if info is None or info.basis != "knowledge" or not info.periods_role or not info.entity:
        return None
    if info.overlap is None or info.overlap != 0.0 or not set(info.entity) <= cols:
        return None
    edges = period_edges(m, scope, alias, table)
    if edges is None:
        return None
    if edges.current:
        return PeriodVerdict(True, list(info.facts))
    bounded = edges.bounded_by()
    if not bounded:
        return None
    inclusive = end_inclusive_of(m, table)
    if any("strict" in kinds for kinds in bounded.values()):
        return PeriodVerdict(True, list(info.facts))
    if inclusive is True:
        return PeriodVerdict(True, list(info.facts))
    if inclusive is False:
        return PeriodVerdict(
            False,
            list(info.facts),
            "boundary_exclusive",
        )
    return PeriodVerdict(
        None,
        list(info.facts),
        "boundary_unknown",
    )


def constant_pins(m: Model, leaf_key: tuple[int, str], columns: set[str]) -> tuple[set[int], list[str]]:
    """Условия «колонка = число» (или IN из чисел) на эти колонки: (узлы колонок, значения). Версия закреплена константой."""
    ids: set[int] = set()
    values: list[str] = []
    for scope in m.select_scopes:
        for pred in m.preds(scope):
            if pred.outer or pred.op not in ("=", "in"):
                continue
            if not all(isinstance(o, exp.Literal) and not o.is_string for o in pred.others):
                continue
            o = m.resolve(pred.col, scope)
            if o is not None and o.leaf_key == leaf_key and o.column in columns:
                ids.add(id(pred.col))
                values += [x.this for x in pred.others]
    return ids, values
