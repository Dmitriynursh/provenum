"""Результат шага: страницы с сортировкой и отбором (расчёт не меняется) и паспорт ячейки."""

from __future__ import annotations

import threading

from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from analyst.contracts import Author, CheckState, Column, Finding, Query, Result
from analyst.service import analyses as an
from analyst.service import knowledge_svc as ks
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service.errors import ServiceError
from analyst.service import columns as colsvc
from analyst.service.util import in_language
from analyst.service.rpc import MAX_PAGE, Context
from analyst.service.util import cell
from analyst.service.i18n import T, unit_name

_CACHE: dict[tuple[str, int, int], pa.Table] = {}
_CACHE_LOCK = threading.Lock()


def _table(path: Path) -> pa.Table:
    if not path.is_file():
        raise ServiceError("not_found", T("s_results_001"), T("s_results_002"))
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)  # время, размер и имя запуска: подмена файла с тем же временем не остаётся незамеченной
    with _CACHE_LOCK:
        got = _CACHE.get(key)
    if got is None:
        got = pq.read_table(path)
        with _CACHE_LOCK:
            if len(_CACHE) >= 4:
                _CACHE.pop(next(iter(_CACHE)), None)
            _CACHE[key] = got
    return got


def parquet_path(root: Path, run: dict[str, Any]) -> Path:
    return sv.results_dir(root, run["sourceId"]) / f"{run['executorRef']}.parquet"


def page(root: Path, ref: str, offset: int, limit: int, sort: dict[str, Any] | None, flt: str | None) -> dict[str, Any]:
    if offset < 0 or limit < 1 or limit > MAX_PAGE:
        raise ServiceError("bad_request", T("s_results_003", MAX_PAGE=MAX_PAGE))
    aid, sid = an.locate(root, ref)
    run = an.read_run(root, aid, sid)
    if run is None or run.get("ref") != ref:
        raise ServiceError("not_found", T("s_results_004"), T("s_results_005"))
    table = _table(parquet_path(root, run))
    table = table.append_column("__idx", pa.array(range(table.num_rows), type=pa.int64()))  # номер строки в исходном результате
    if flt and flt.strip():
        needle = flt.strip()
        mask = None
        tz = colsvc.run_tz(root, run)
        for name in table.column_names:
            if name == "__idx":
                continue
            as_text = colsvc.search_text(table.column(name), tz)  # ищем в том, что видит человек
            if as_text is None:
                continue
            hit = pc.fill_null(pc.match_substring(as_text, needle, ignore_case=True), False)
            mask = hit if mask is None else pc.or_(mask, hit)
        table = table.filter(mask) if mask is not None else table.slice(0, 0)
    if sort:
        if sort["column"] not in table.column_names or sort["column"] == "__idx":
            raise ServiceError("bad_request", T("s_results_006", column=sort['column']))
        table = table.sort_by([(sort["column"], "descending" if sort["desc"] else "ascending")])
    total = table.num_rows
    part = table.slice(offset, limit)
    index = part.column("__idx").to_pylist()
    names = [n for n in part.column_names if n != "__idx"]
    cols = colsvc.read(part, names, colsvc.run_tz(root, run), "window", colsvc.run_kinds(run))
    rows = [[cell(c[i]) for c in cols] for i in range(part.num_rows)]
    return {"ref": ref, "offset": offset, "rows": rows, "index": index, "total": total}


# --- паспорт ----------------------------------------------------------------------------------------------------------


def _norm(v: Any) -> Any:
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, Decimal | int | float):
        try:
            return Decimal(str(v)).normalize()
        except InvalidOperation:
            return str(v)
    if isinstance(v, str):
        try:
            return Decimal(v).normalize()
        except InvalidOperation:
            return v
    return cell(v)


def find_row(table: pa.Table, key: dict[str, Any], tz: str = "UTC") -> int:
    if not key:
        if table.num_rows != 1:
            raise ServiceError("bad_request", T("s_results_007", num_rows=table.num_rows))
        return 0
    for k in key:
        if k not in table.column_names:
            raise ServiceError("bad_request", T("s_results_008", k=k))
    cols = dict(zip(key, colsvc.read(table, list(key), tz), strict=True))
    hits = [i for i in range(table.num_rows) if all(_norm(cols[k][i]) == _norm(key[k]) for k in key)]
    if len(hits) != 1:
        raise ServiceError("bad_request" if hits else "not_found", T("s_results_009") if hits else T("s_results_010"))
    return hits[0]


def rebuild(root: Path, run: dict[str, Any]) -> Result:
    params = an.params_from_run(run)
    query = Query(run["sql"], run["sourceId"], Author.USER, params)
    return Result(
        ref=run["ref"], query=query, columns=tuple(Column(c["name"], c.get("sql_type") or c["type"], c.get("unit")) for c in run["columns"]),
        rows=run["rows"], truncated=run["truncated"], executed_at=datetime.fromisoformat(run["executedAt"]), duration_ms=run["durationMs"],
        fingerprint=run.get("fingerprint_result", ""), path=parquet_path(root, run),
    )


def ref_state(root: Path, ref: str) -> str:
    """Состояние числа: то же, что у плитки, паспорта и выгрузки (`an.number_state`)."""
    try:
        aid, sid = an.locate(root, ref)
    except ServiceError:
        return "not_checked"
    return an.number_state(root, aid, sid)["state"]


def stale_of(root: Path, aid: str, sid: str) -> tuple[bool, str | None]:
    """Устарел ли результат (и почему): шаг анализа — по его отпечатку, плитка — по плитке, которая его показывает."""
    if aid in ("_agent", "_live"):
        return False, None  # временный вид посчитан ровно для себя
    if aid == "_dash":
        from analyst.service import dashboards as dsh

        for did in dsh.ids(root):
            dash = dsh.load(root, did)
            for tile in dash["tiles"]:
                try:
                    st = dsh.status(root, dash, tile)
                except ServiceError:
                    continue
                if st["key"] == ("_dash", sid):
                    return bool(st["stale"]), st["staleReason"]
        return False, None
    doc = an.load(root, aid)
    step = next((s for s in doc["steps"] if s["id"] == sid), None)
    if step is None:
        return False, None
    g = an.graph(root, doc)
    if an.is_stale(root, doc, step, g):
        return True, an.stale_reason(root, doc, step, g) or "changed"
    return False, None


def passport(ctx: Context, root: Path, ref: str, column: str, key: dict[str, Any] | None, row: int | None) -> dict[str, Any]:
    from analyst.checks import SqlPassportBuilder
    from analyst.service.util import fmt_value as format_value

    aid, sid = an.locate(root, ref)
    run = an.read_run(root, aid, sid)
    if run is None or run.get("ref") != ref or run.get("error"):
        raise ServiceError("not_found", T("s_results_011"), T("s_results_012"))
    if column not in {c["name"] for c in run["columns"]}:
        raise ServiceError("bad_request", T("s_results_013", column=column))
    table = _table(parquet_path(root, run))
    if (key is None) == (row is None):
        raise ServiceError("bad_request", T("s_results_014"))
    if row is not None:
        if not 0 <= row < table.num_rows:
            raise ServiceError("not_found", T("s_results_015"))
        index = row
    else:
        index = find_row(table, key or {}, colsvc.run_tz(root, run))
    value = colsvc.read(table.slice(index, 1), [column], colsvc.run_tz(root, run), "window", colsvc.run_kinds(run))[0][0]
    step: dict[str, Any] = {"name": column, "title": run.get("title") or (T("s_results_016") if aid in ("_dash", "_live") else T("s_results_017"))}
    accepted: list[dict[str, Any]] = []
    if not aid.startswith("_"):
        doc = an.load(root, aid)
        step = next(s for s in doc["steps"] if s["id"] == sid)
        accepted = an.accepted_valid(step, an.sql_of(root, aid, step))
    sql = run["sql"]
    findings = [Finding(f["id"], CheckState(f["result"]), f.get("message", ""), f.get("fix", ""), f.get("evidence") or {})
                for f in run["findings"]]
    knowledge = an.knowledge_for(root)
    try:
        if aid in ("_dash", "_live") and run.get("chain"):
            adoc = an.load(root, run["chain"]["analysis"])
            knowledge = an.knowledge_for_step(root, adoc, next(x for x in adoc["steps"] if x["id"] == run["chain"]["step"]))
        elif not aid.startswith("_"):
            knowledge = an.knowledge_for_step(root, doc, step)
    except (ServiceError, StopIteration):
        pass
    builder = SqlPassportBuilder()
    rebuilt = rebuild(root, run)
    p = builder.build(rebuilt, column, tuple(findings), knowledge)
    try:
        reading = builder.reading(rebuilt, column, knowledge)  # простыми словами, что посчитано; None — не выводится, своего текста нет
    except Exception:  # noqa: BLE001
        reading = None
    state = an.effective_state(run["findings"], accepted)
    ns = an.number_state(root, aid, sid, run)
    stale = stale_of(root, aid, sid)
    state = ns["state"]
    verdict_text = an.passport_verdict(state, stale[0], stale[1], ns["reason"])
    facts = {f.id: f for f in knowledge.facts()}
    used = {i for f in findings for i in (f.evidence.get("facts") or [])}
    kept = [(i, st) for i, st in p.knowledge
            if i in used or str((facts[i].data or {}).get("column", "")).lower() == column.lower()]  # только то, чем пользовались проверки и колонка
    shown = {facts[i].text for i, _ in kept if i in facts}
    dropped = {facts[i].text for i, _ in p.knowledge if i in facts} - shown
    assumptions = [a for a in p.assumptions if a not in dropped and a not in shown]  # предположение из знаний не повторяется
    unit = unit_name(p.unit)
    cv = cell(value)
    display = (format_value(value) if value is not None else "—") + (f" {unit}" if unit else "")
    return in_language({
        "value": cv, "display": display, "title": f"{column} — {step.get('title') or step['name']}", "state": state, "verdict": an.human_text(root, verdict_text),
        "unit": unit, "source": run.get("sourceName") or p.source, "executedAt": run["executedAt"], "dataUntil": ks.data_until(root),
        "period": ({"column": p.period_column, "start": p.period.start.isoformat(), "end": p.period.end.isoformat()} if p.period else None),
        "filters": [an.human_names(root, x) for x in p.filters], "reading": an.human_text(root, reading), "stale": stale[0], **({"staleReason": stale[1]} if stale[0] else {}), "tables": [an.human_names(root, t) for t in p.tables], "assumptions": [an.human_names(root, a) for a in assumptions],
        "knowledge": [{"id": i, "text": an.human_text(root, facts[i].text) if i in facts else "", "status": s.value} for i, s in kept],
        "findings": [an.finding_view(f, root) for f in run["findings"]], "accepted": [{"check": a["check"], "reason": a["reason"], "at": a["at"]} for a in accepted],
        "sql": sql, "stepId": None if aid.startswith("_") else sid, "truncated": bool(run["truncated"]),
    })
