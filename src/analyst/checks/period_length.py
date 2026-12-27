"""Ч-14: длина периода действия. Только текст запроса и знания (`valid_from`/`valid_to`, `end_inclusive`).

- конец включительный, а длина считается разностью краёв без «+ 1»: последний день не учтён (на день меньше на период);
- конец включительный не выяснен — «не проверено»;
- период читается по окну запроса (условие на край периода с датой или параметром), а длина берётся целиком, без
  обрезки по окну (`LEAST` / `GREATEST`): часть периода вне окна попала в итог.
Молчит: длина всего периода без окна («срок действия»), исключительный конец, поправка «+ 1», обрезка по окну.
"""

from __future__ import annotations

from typing import Any

from sqlglot import exp

from analyst.checks.model import Model, params_in, unwrap_column, walk_level
from analyst.checks.temporal import end_inclusive_of, temporal_info
from analyst.text import M


def _plus_one(node: exp.Expression) -> bool:
    """Разность краёв стоит под «+ 1» или в самой разности у конца есть «+ 1»."""
    child, parent = node, node.parent
    while isinstance(parent, (exp.Paren, exp.Cast, exp.Extract, exp.Round)):
        child, parent = parent, parent.parent
    if isinstance(parent, exp.Add):
        other = parent.right if parent.left is child else parent.left
        if isinstance(other, exp.Literal) and not other.is_string and other.this == "1":
            return True
    left = node.left if isinstance(node, exp.Sub) else None
    return isinstance(left, exp.Add) and any(
        isinstance(x, exp.Literal) and not x.is_string and x.this == "1" for x in (left.left, left.right)
    )


def period_length_issues(m: Model) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    warn: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    for scope in m.select_scopes:
        sel = scope.expression
        if not isinstance(sel, exp.Select):
            continue
        clipped = any(isinstance(n, (exp.Least, exp.Greatest)) for n, _w in walk_level(sel))
        for node, _w in walk_level(sel):
            if not isinstance(node, exp.Sub):
                continue
            end_col, _ = unwrap_column(node.left)
            start_col, _ = unwrap_column(node.right)
            if end_col is None or start_col is None:
                continue
            eo, so = m.resolve(end_col, scope), m.resolve(start_col, scope)
            if eo is None or so is None or not eo.table or eo.leaf_key != so.leaf_key or eo.table != so.table:
                continue
            roles = {d.role: d.column for d in m.kn.dates(eo.table) if d.role in ("valid_from", "valid_to")}
            if eo.column != roles.get("valid_to") or so.column != roles.get("valid_from"):
                continue
            info = temporal_info(m.kn, eo.table)
            if info is None:
                continue
            inclusive = end_inclusive_of(m, eo.table)
            label = m.kn.label(eo.table)
            if inclusive is False and _plus_one(node):
                warn.append({
                    "message": M("pl_plus1", label=label),
                    "fix": M("fix_pl_plus1", end=eo.column, start=so.column),
                    "table": eo.table,
                })
            if inclusive is True and not _plus_one(node):
                warn.append({
                    "message": M("pl_noplus", label=label, end=eo.column, start=so.column),
                    "fix": M("fix_pl_noplus", end=eo.column, start=so.column),
                    "table": eo.table,
                })
            elif inclusive is None and not _plus_one(node):
                unknown.append({
                    "message": M("pl_unknown", label=label, end=eo.column, start=so.column),
                    "fix": M("fix_pl_unknown", end=eo.column),
                    "table": eo.table,
                })
            # окно запроса: условие на край периода с датой или параметром, а длина не обрезана
            if not clipped and _windowed(m, scope, eo):
                warn.append({
                    "message": M("pl_window", label=label),
                    "fix": M("fix_pl_window", end=eo.column, start=so.column, wend=M("ph_window_end"), wstart=M("ph_window_start")),
                    "table": eo.table,
                })
    return warn, unknown


def _windowed(m: Model, scope: Any, origin: Any) -> bool:
    for pred in m.preds(scope):
        if pred.outer or pred.op in ("is", "is_not", "in_query"):
            continue
        o = m.resolve(pred.col, scope)
        if o is None or o.leaf_key != origin.leaf_key or o.table != origin.table:
            continue
        roles = {d.column for d in m.kn.dates(o.table) if d.role in ("valid_from", "valid_to")}
        if o.column not in roles:
            continue
        for other in pred.others:
            if params_in(other) or other.find(exp.Literal) is not None or other.find(exp.CurrentDate) is not None:
                return True
    return False


def length_leaves(m: Model) -> set[tuple[int, str]]:
    """Экземпляры таблиц с периодами, у которых в запросе берётся длина периода (конец − начало): это отчёт о самих
    периодах («срок действия»), ограничивать период по дате ему не нужно."""
    out: set[tuple[int, str]] = set()
    for scope in m.select_scopes:
        for node, _w in walk_level(scope.expression):
            if not isinstance(node, exp.Sub):
                continue
            end_col, _ = unwrap_column(node.left)
            start_col, _ = unwrap_column(node.right)
            if end_col is None or start_col is None:
                continue
            eo, so = m.resolve(end_col, scope), m.resolve(start_col, scope)
            if eo is None or so is None or not eo.table or eo.leaf_key != so.leaf_key:
                continue
            roles = {d.role: d.column for d in m.kn.dates(eo.table) if d.role in ("valid_from", "valid_to")}
            if eo.column == roles.get("valid_to") and so.column == roles.get("valid_from"):
                out.add(eo.leaf_key)
    return out
