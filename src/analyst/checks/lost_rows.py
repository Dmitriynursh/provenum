"""Ч-04 (внутреннее соединение потеряло строки) и Ч-05 (LEFT JOIN превращён отбором по правой таблице во внутренний).

Ч-04. Для каждого соединения, при котором строки таблицы с мерой (SUM, AVG, COUNT) остаются, только если нашлась пара, считается потеря:
- Когда есть исполнитель, один запрос через защиту считает точно: сколько строк главной таблицы (при тех же отборах по самой этой
  таблице) не нашли пару ни в какой строке родителя и какая доля суммы. Пустой ключ тоже потеря. Не выполнился: «не проверено».
- Без исполнителя: по знаниям о связи (`dangling_rows`, колонка ключа допускает пусто). Связь не описана: «не проверено».
- Отбор по родителю (`WHERE c.region = 'Север'`) считается отбором, человек его написал: потерей называются только строки без пары вообще.
- `WHERE ключ IN (подзапрос)` и `EXISTS` соединениями не считаются.
- Ответ `dangling_policy`: exclude — чисто с допущением и числом строк, keep и data_error при внутреннем соединении предупреждение.

Ч-05. LEFT JOIN, а в WHERE условие по правой таблице, не пропускающее пусто (сравнение, IN, LIKE, IS NOT NULL): строки без пары
пропадают, соединение стало внутренним. `IS NULL` и `OR … IS NULL` — не превращение. Если по знаниям правая таблица подобрана всем строкам
(`dangling_rows` равно 0, ключ не допускает пусто), число не меняется: чисто.
"""

from __future__ import annotations

from typing import Any

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from analyst.checks.model import Model, conjuncts, restore_params, walk_level
from analyst.contracts import CheckRequest, CheckState, FactKind, Finding
from analyst.knowledge import fields as F
from analyst.text import M

_ACCEPTED = ("exclude", "intended")  # ответы «исключать» и «так задумано»: потерянные строки человек принял
_AGGS = tuple(getattr(exp, n) for n in ("Sum", "Avg", "Count") if hasattr(exp, n))


def _finding(check_id: str, state: CheckState, message: Any = "", fix: Any = "", **evidence: Any) -> Finding:
    return Finding(check_id, state, message, fix, {k: v for k, v in evidence.items() if v})


# --- разбор соединений ------------------------------------------------------------------------------------------------------


def _join_list(m: Model, scope: Scope) -> list[tuple[str, str, set[str]]]:
    """[(псевдоним справа, вид, псевдонимы слева)] в порядке соединений. Вид: INNER, LEFT, RIGHT, FULL (запятая и CROSS — INNER)."""
    sel = scope.expression
    if not isinstance(sel, exp.Select):
        return []
    from_ = sel.args.get("from_") or sel.args.get("from")
    if from_ is None:
        return []
    left = {from_.this.alias_or_name.lower()}
    out: list[tuple[str, str, set[str]]] = []
    for join in sel.args.get("joins") or []:
        alias = join.this.alias_or_name.lower()
        side = str(join.args.get("side") or "").upper()
        kind = side if side in ("LEFT", "RIGHT", "FULL") else "INNER"
        out.append((alias, kind, set(left)))
        left.add(alias)
    return out


def _preserved(joins: list[tuple[str, str, set[str]]], a: str, b: str) -> bool | None:
    """Сохраняются ли все строки `a` при соединении с `b` (True, False), None — между ними соединения нет."""
    for right, kind, left in joins:
        if right == b and a in left:
            return kind in ("LEFT", "FULL")
        if right == a and b in left:
            return kind in ("RIGHT", "FULL")
    return None


def _relation(m: Model, table: str, cols: set[str], other: str, other_cols: set[str]) -> Any:
    for fact in m.kn.facts(table, FactKind.RELATION):
        if str(fact.data.get(F.TO) or "").lower() == other.lower() and {str(c).lower() for c in fact.data.get(F.FROM) or []} == cols \
                and {str(c).lower() for c in fact.data.get(F.TO_COLUMNS) or []} == other_cols:
            return fact
    return None


def _main_aliases(m: Model, scope: Scope) -> list[tuple[str, exp.Expression | None, str | None]]:
    """Таблицы с мерой: [(псевдоним, выражение меры, имя таблицы)]. Мера: аргумент SUM/AVG; для COUNT(*) без аргумента — None."""
    out: list[tuple[str, exp.Expression | None, str | None]] = []
    physical = {a: m.physical_name(n) for a, (n, s) in m.sources(scope).items() if isinstance(n, exp.Table) and not isinstance(s, Scope)}
    for agg, _win in walk_level(scope.expression):
        if not isinstance(agg, exp.AggFunc):
            continue
        cols = [c for c in agg.find_all(exp.Column) if not isinstance(c.this, exp.Star)]
        aliases = set()
        for col in cols:
            o = m.resolve(col, scope)
            if o is not None and o.steps and o.steps[0].alias in physical and len(o.steps) == 1:
                aliases.add(o.steps[0].alias)
        if cols and len(aliases) == 1:
            alias = next(iter(aliases))
            measure = agg.this if isinstance(agg, (exp.Sum, exp.Avg)) and not isinstance(agg.this, exp.Distinct) else None
            if measure is not None and any(isinstance(n, (exp.AggFunc, exp.Window)) for n in measure.walk()):
                measure = None  # SUM(SUM(x)) OVER () и подобное: сумма потерь по внутренней мере в запросе проверки не нужна
            out.append((alias, measure, physical[alias]))
        elif not cols and isinstance(agg, exp.Count):
            out.append(("", None, None))
    return out


_POSITIVE = (exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.In, exp.Between, exp.Like, exp.ILike)


def _positive_on(m: Model, scope: Scope, alias: str) -> bool:
    """По присоединённой таблице стоит положительное условие в WHERE (=, IN, LIKE, BETWEEN, сравнение): строки без пары его не пройдут,
    их отбрасывает сам запрос. `<>`, NOT IN, NOT LIKE и IS NULL такими не считаются."""
    sel = scope.expression
    where = sel.args.get("where") if isinstance(sel, exp.Select) else None
    if where is None:
        return False
    for node in conjuncts(where.this):
        if not isinstance(node, _POSITIVE) or node.find(exp.Subquery):
            continue
        cols = [c for c in node.find_all(exp.Column) if not isinstance(c.this, exp.Star)]
        if cols and all(c.table and c.table.lower() == alias for c in cols):
            return True
    return False


def _paths(m: Model, scope: Scope, start: str) -> list[list[str]]:
    """Кратчайшие цепочки псевдонимов от `start` к остальным по равенствам колонок: [[a, x], [a, x, b], …]."""
    out: list[list[str]] = []
    seen = {start}
    queue = [[start]]
    while queue:
        path = queue.pop(0)
        for nb in m.neighbours(scope, path[-1]):
            if nb in seen:
                continue
            seen.add(nb)
            queue.append([*path, nb])
            out.append([*path, nb])
    return out


def candidates(m: Model) -> list[dict[str, Any]]:
    """Соединения, при которых строки таблицы с мерой могут пропасть. Цепочка «главная → справочник → справочник» тоже: строка пропадает,
    если оборвалась в любом звене до последнего соединения, не сохраняющего левую сторону. [{alias, table, hops, measure, …}]."""
    found: list[dict[str, Any]] = []
    for scope in m.select_scopes:
        joins = _join_list(m, scope)
        if not joins:
            continue
        mains = _main_aliases(m, scope)
        physical = {a: m.physical_name(n) for a, (n, s) in m.sources(scope).items() if isinstance(n, exp.Table) and not isinstance(s, Scope)}
        edges = m.edges(scope)
        for alias, measure, table in mains:
            targets = [alias] if alias else [a for a in physical if any(a in e for e in edges)]
            for a in targets:
                if physical.get(a) is None:
                    continue
                for path in _paths(m, scope, a):
                    if not all(x in physical for x in path):
                        continue
                    hops = []
                    for u, v in zip(path, path[1:], strict=False):
                        entry = m.neighbours(scope, u)[v]
                        cols_u, cols_v = sorted(entry[u]), sorted(entry[v])
                        hops.append({"u": u, "v": v, "u_table": physical[u], "v_table": physical[v], "cols_u": cols_u, "cols_v": cols_v,
                                     "relation": _relation(m, physical[u], set(cols_u), physical[v], set(cols_v)),
                                     "kept": _preserved(joins, u, v)})
                    last = max((i for i, h in enumerate(hops) if h["kept"] is False), default=None)
                    if last is None:
                        continue
                    chain = hops[: last + 1]
                    first = chain[0]
                    pairs = False
                    if len(chain) == 1:
                        h = chain[0]
                        same = h["u_table"] == h["v_table"]
                        lookup = h["relation"] is not None or (not same and m._table_unique(h["v_table"], set(h["cols_v"])).state is True)
                        # соединение ищет пару событий, а не подтягивает сведения о строке: строки без пары и есть смысл запроса
                        pairs = not lookup and (same or not (measure if alias else None))
                    found.append({
                        "pairs": pairs, "scope": scope, "alias": a, "table": physical[a], "other_alias": chain[-1]["v"], "other": chain[-1]["v_table"],
                        "cols": first["cols_u"], "other_cols": chain[-1]["cols_v"], "hops": chain,
                        "relation": first["relation"] if len(chain) == 1 else None,
                        "measure": measure if alias else None,
                        "positive": _positive_on(m, scope, chain[-1]["v"]),  # условие по последнему звену снимает и потери на предыдущих: без пары там пусто
                        "policy": str(first["relation"].data.get(F.DANGLING_POLICY) or "").lower() if first["relation"] is not None else "",
                    })
    return found


# --- Ч-04 ------------------------------------------------------------------------------------------------------------------


def _nullable(m: Model, table: str, cols: list[str]) -> bool:
    by_name = {c.name.lower(): c for c in (m.kn.tables.get(table.lower()).columns if table.lower() in m.kn.tables else ())}
    return any(by_name.get(c.lower()) is None or by_name[c.lower()].nullable for c in cols)


def check_lost_rows(m: Model, request: CheckRequest) -> Finding:
    cands = candidates(m)
    m.candidates["Ч-04"] = cands
    warn: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    decided: list[dict[str, Any]] = []
    filtered: list[dict[str, Any]] = []
    facts: set[str] = set()
    pairs: list[dict[str, Any]] = []
    for c in cands:
        if c["pairs"]:
            pairs.append({**c, "rows": 0})
            continue
        rels = [h["relation"] for h in c["hops"]]
        facts.update(r.id for r in rels if r is not None)
        if any(r is None for r in rels):
            unknown.append({**c, "note": "no_relation"})
            continue
        dangling = sum(int(r.data.get(F.DANGLING_ROWS) or 0) for r in rels)
        policies = {str(r.data.get(F.DANGLING_POLICY) or "").lower() for r in rels if int(r.data.get(F.DANGLING_ROWS) or 0) > 0}
        if dangling > 0:
            policy = next(iter(policies)) if len(policies) == 1 else ""
            if c["positive"]:
                filtered.append({**c, "rows": dangling, "policy": policy})
            else:
                (decided if policy in _ACCEPTED else warn).append({**c, "rows": dangling, "policy": policy})
        elif any(_nullable(m, h["u_table"], h["cols_u"]) for h in c["hops"]):
            unknown.append({**c, "note": "nulls"})
    return _assemble(m, warn, unknown, decided, facts, filtered, pairs)


def _dangling_question(d: dict[str, Any]) -> str:
    """Вопрос ядра о строках без пары (`dangling_rows`), пока человек на него не ответил."""
    from analyst.knowledge.answers import question_id

    rel = d["hops"][0]["relation"] if len(d["hops"]) == 1 else None
    if rel is None or d.get("policy"):
        return ""
    return question_id("dangling_rows", f"{d['table']}.{','.join(rel.data.get(F.FROM) or [])}->{d['other']}")


def _assemble(m: Model, warn: list[dict[str, Any]], unknown: list[dict[str, Any]], decided: list[dict[str, Any]], facts: set[str], filtered: list[dict[str, Any]] | None = None, pairs: list[dict[str, Any]] | None = None) -> Finding:
    if warn:
        d = warn[0]
        key = "lost_data_error" if d["policy"] == "data_error" else "lost_keep" if d["policy"] == "keep" else "lost_known"
        fix = "fix_lost_data_error" if d["policy"] == "data_error" else "fix_lost"
        return _finding("Ч-04", CheckState.WARNING, M(key, rows=d["rows"], table=d["table"], other=d["other"], cols=", ".join(d["cols"])),
                        M(fix, other=d["other"]), facts=sorted(facts), found=[{k: v for k, v in w.items() if k in ("table", "other", "rows")} for w in warn[:5]], question=_dangling_question(d))
    if unknown:
        d = unknown[0]
        key = "lost_no_relation" if d["note"] == "no_relation" else "lost_nulls"
        return _finding("Ч-04", CheckState.NOT_CHECKED, M(key, table=d["table"], other=d["other"], cols=", ".join(d["cols"])), M("fix_lost_count", other=d["other"]),
                        facts=sorted(facts))
    notes = [{"kind": "dangling", "table": d["table"], "other": d["other"], "rows": d["rows"]} for d in decided]
    notes += [{"kind": "dangling_filtered", "table": d["table"], "other": d["other"], "rows": d["rows"]} for d in filtered or []]
    notes += [{"kind": "pairs", "table": d["table"], "other": d["other"]} for d in pairs or []]
    if notes:
        return _finding("Ч-04", CheckState.CLEAN, facts=sorted(facts), decisions=notes)
    return Finding("Ч-04", CheckState.CLEAN, evidence={"facts": sorted(facts)} if facts else {})


def lost_sql(m: Model, c: dict[str, Any]) -> str | None:
    """Один запрос: строк главной таблицы при отборах по ней самой, сколько без пары в родителе (в том числе с пустым ключом) и на какую сумму."""
    scope: Scope = c["scope"]
    alias = c["alias"]
    own = []
    for node, _on in _conds(scope):
        cols = [x for x in node.find_all(exp.Column) if not isinstance(x.this, exp.Star)]
        if not cols or node.find(exp.Subquery) or node.find(exp.Select):
            continue
        origins = [m.resolve(x, scope) for x in cols]
        if all(o is not None and o.steps and o.steps[0].alias == alias and len(o.steps) == 1 for o in origins):
            own.append(restore_params(node.sql(dialect="postgres")))
    hops = c["hops"]
    first = hops[0]
    inner = f"{hops[0]['v_table']} __p1"
    for i, h in enumerate(hops[1:], 2):
        inner += f" JOIN {h['v_table']} __p{i} ON " + " AND ".join(f"__p{i}.{cv} = __p{i - 1}.{cu}" for cu, cv in zip(h["cols_u"], h["cols_v"], strict=True))
    pairs = " AND ".join(f"__p1.{cv} = {alias}.{cu}" for cu, cv in zip(first["cols_u"], first["cols_v"], strict=True))
    lost = f"NOT EXISTS (SELECT 1 FROM {inner} WHERE {pairs})"
    measure = restore_params(c["measure"].sql(dialect="postgres")) if c["measure"] is not None else None
    parts = ["COUNT(*) AS total_rows", f"COUNT(*) FILTER (WHERE {lost}) AS lost_rows"]
    if measure:
        parts += [f"SUM({measure}) AS total_sum", f"SUM({measure}) FILTER (WHERE {lost}) AS lost_sum"]
    where = f" WHERE {' AND '.join(own)}" if own else ""
    return f"SELECT {', '.join(parts)} FROM {c['table']} {alias}{where}"


def _conds(scope: Scope) -> list[tuple[exp.Expression, bool]]:
    sel = scope.expression
    out: list[tuple[exp.Expression, bool]] = []
    where = sel.args.get("where")
    if where is not None:
        out += [(n, False) for n in conjuncts(where.this)]
    for join in sel.args.get("joins") or []:
        out += [(n, True) for n in conjuncts(join.args.get("on"))]
    return out


def _measure_unit(m: Model, c: dict[str, Any]) -> str:
    """Единица суммируемой колонки, если она известна из знаний (фиксированная, не колонка валюты)."""
    measure = c.get("measure")
    if measure is None:
        return ""
    for col in measure.find_all(exp.Column):
        unit = m.kn.column_unit(c["table"], col.name.lower())
        if unit:
            return str(unit)
    return ""


async def prove_lost(m: Model, request: CheckRequest, text: Finding, budget: Any) -> Finding:
    """Точный подсчёт потерь одним запросом на соединение (через `request.probe` и защиту). Не выполнился: «не проверено»."""
    from analyst.checks.data_checks import MAX_PROOFS_PER_CHECK, _num, run_probe

    cands = m.candidates.get("Ч-04", [])
    if not cands or all(c["pairs"] for c in cands):
        return text
    warn: list[dict[str, Any]] = []
    decided: list[dict[str, Any]] = []
    filtered: list[dict[str, Any]] = []
    failed: list[Any] = []
    facts = set(text.evidence.get("facts", []))
    pairs = [c for c in cands if c["pairs"]]
    for c in [c for c in cands if not c["pairs"]][:MAX_PROOFS_PER_CHECK]:
        sql = lost_sql(m, c)
        res = await run_probe(request, sql, budget) if sql else None
        if res is None or not res.ok or res.row is None:
            failed.append(res.reason if res is not None else M("pr_nokey"))
            continue
        lost = _num(res.row.get("lost_rows")) or 0
        total = _num(res.row.get("total_rows")) or 0
        facts.update(h["relation"].id for h in c["hops"] if h["relation"] is not None)
        if lost <= 0:
            continue
        item = {**c, "rows": int(lost), "of": int(total), "sum": _num(res.row.get("lost_sum")), "sum_total": _num(res.row.get("total_sum"))}
        (filtered if c["positive"] else decided if c["policy"] in _ACCEPTED else warn).append(item)
    if warn:
        d = warn[0]
        key = "lost_data_error" if d["policy"] == "data_error" else "lost_keep" if d["policy"] == "keep" else "lost_proven"
        unit = _measure_unit(m, d)
        if key == "lost_proven" and d["sum"] is not None:
            key = "lost_proven_sum_unit" if unit else "lost_proven_sum"
        return _finding("Ч-04", CheckState.WARNING,
                        M(key, rows=d["rows"], of=d["of"], sum=str(d["sum"] or 0), unit=unit, table=d["table"], other=d["other"], cols=", ".join(d["cols"])),
                        M("fix_lost_data_error" if d["policy"] == "data_error" else "fix_lost", other=d["other"]),
                        facts=sorted(facts), found=[{k: (str(v) if k == "sum" and v is not None else v) for k, v in w.items() if k in ("table", "other", "rows", "of", "sum")} for w in warn[:5]],
                        proof="data", question=_dangling_question(d))
    if failed:
        return _finding("Ч-04", CheckState.NOT_CHECKED, M("lost_probe_failed", reason=failed[0]), M("fix_lost_count", other=cands[0]["other"]), facts=sorted(facts))
    notes = [{"kind": "dangling", "table": d["table"], "other": d["other"], "rows": d["rows"]} for d in decided]
    notes += [{"kind": "dangling_filtered", "table": d["table"], "other": d["other"], "rows": d["rows"]} for d in filtered]
    notes += [{"kind": "pairs", "table": d["table"], "other": d["other"]} for d in pairs]
    return _finding("Ч-04", CheckState.CLEAN, facts=sorted(facts), proof="data", decisions=notes)


# --- Ч-05 ------------------------------------------------------------------------------------------------------------------

_NULL_REJECTING = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.In, exp.Between, exp.Like, exp.ILike)


def _rejects_null(node: exp.Expression) -> bool:
    if isinstance(node, _NULL_REJECTING):
        return True
    if isinstance(node, exp.Is):
        return bool(node.args.get("negate")) and isinstance(node.expression, exp.Null)  # IS NOT NULL
    return isinstance(node, exp.Not) and isinstance(node.this, exp.Is) and isinstance(node.this.expression, exp.Null)


def check_inner_turned(m: Model, request: CheckRequest) -> Finding:
    """LEFT, RIGHT и FULL JOIN, у которых отбор в WHERE стоит на стороне, где при отсутствии пары остаётся пусто."""
    warn: list[dict[str, Any]] = []
    decided: list[dict[str, Any]] = []
    facts: set[str] = set()
    for scope in m.select_scopes:
        joins = _join_list(m, scope)
        sel = scope.expression
        where = sel.args.get("where") if isinstance(sel, exp.Select) else None
        if where is None:
            continue
        physical = {a: m.physical_name(n) for a, (n, s) in m.sources(scope).items() if isinstance(n, exp.Table) and not isinstance(s, Scope)}
        for right, kind, left in joins:
            null_side: set[str] = set()
            if kind in ("LEFT", "FULL"):
                null_side.add(right)
            if kind == "RIGHT":
                null_side |= left  # FULL: условие по левой стороне убирает только лишние строки справа без пары в главной таблице
            if not null_side:
                continue
            for node in conjuncts(where.this):
                cols = [c for c in node.find_all(exp.Column) if not isinstance(c.this, exp.Star)]
                if not cols or not _rejects_null(node) or node.find(exp.Subquery):
                    continue
                aliases = {c.table.lower() for c in cols if c.table}
                if not aliases or not aliases <= null_side or (not all(c.table for c in cols)):
                    continue
                alias = sorted(aliases)[0]
                item = {"alias": alias, "table": physical.get(alias) or alias, "cond": restore_params(node.sql(dialect="postgres")), "policy": "", "kind": kind,
                        "positive": isinstance(node, _POSITIVE)}
                rel = _relation_between(m, scope, physical, right, left) if kind == "LEFT" and alias == right else None
                if rel is not None:
                    facts.add(rel.id)
                    item["policy"] = str(rel.data.get(F.DANGLING_POLICY) or "").lower()
                    u_table = physical.get(next(a for a in left if m.neighbours(scope, a).get(right)))
                    if int(rel.data.get(F.DANGLING_ROWS) or 0) == 0 and not _nullable(m, u_table or "", sorted(str(c).lower() for c in rel.data.get(F.FROM) or [])):
                        continue  # правая таблица подобрана всем строкам: число не меняется
                (decided if item["policy"] in _ACCEPTED else warn).append(item)
    if warn:
        d = warn[0]
        return _finding("Ч-05", CheckState.WARNING, M("turned_inner_positive" if d["positive"] else "turned_inner", alias=d["alias"], table=d["table"], cond=d["cond"]), M("fix_turned_inner", alias=d["alias"], cond=d["cond"]),
                        facts=sorted(facts), found=[{"alias": w["alias"], "cond": w["cond"]} for w in warn[:5]])
    if decided:
        return _finding("Ч-05", CheckState.CLEAN, facts=sorted(facts), decisions=[{"kind": "dangling", "table": d["table"], "other": d["table"], "rows": 0} for d in decided])
    return Finding("Ч-05", CheckState.CLEAN, evidence={"facts": sorted(facts)} if facts else {})


def _relation_between(m: Model, scope: Scope, physical: dict[str, str | None], right: str, left: set[str]) -> Any:
    for a in left:
        entry = m.neighbours(scope, a).get(right)
        if entry is None or physical.get(a) is None or physical.get(right) is None:
            continue
        rel = _relation(m, physical[a], set(entry[a]), physical[right], set(entry[right]))
        if rel is not None:
            return rel
    return None
