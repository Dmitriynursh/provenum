"""Учебный проект: файлы из `analyst.local.demo`, анализ из нескольких шагов и дашборд из трёх плиток.

Всё считает настоящая служба при создании проекта: чисел в тексте нет, на экране числа из расчёта. Тема учебных данных (прокат
велосипедов) живёт только здесь и в `analyst.local.demo`, остальной код о ней не знает.
Не получилось загрузить файлы или посчитать — причина в журнале службы, человеку короткий текст в `.local/notice.json` (поле `notice` проекта).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from analyst.service import analyses as an
from analyst.service import dashboards as dsh
from analyst.service import file_svc
from analyst.service import learn_svc
from analyst.service import projects as pj
from analyst.service.errors import ServiceError, from_exception
from analyst.service.files import write_json_atomic
from analyst.service.rpc import Context, log
from analyst.service.util import now
from analyst.service.i18n import T, lang as current_lang
from analyst.text import render

PERIOD = {"start": "2024-04-01", "end": "2024-08-01"}  # конец не входит: в данных поездки с 1 апреля по 29 июля

FILES = (  # (файл, ключ имени источника, параметры чтения, ответы человека на обязательные вопросы по файлу)
    ("stations", "s_demo_file_stations", {}, {}),
    ("rentals", "s_demo_file_rentals", {}, {}),
    ("repairs", "s_demo_file_repairs", {"headerRow": 2}, {"header_rows": "2", "totals": "drop"}),  # итоговую строку учебного файла человек исключил бы сам
)
_NAMES = ("analysis", "intro_t", "intro", "param", "month", "total", "uniq", "stations", "per", "fixed", "dup_t", "dup", "dash", "tile_month",
          "tile_total", "tile_st", "notice_iso", "notice_fail", "notice_retry", "stage_analysis",
          "kpi_revenue", "kpi_rides", "kpi_check", "kpi_minutes", "week", "month_bar", "heat", "dock", "june", "june_months", "june_change", "june_top", "june_drop",
          "june_pct", "col_month", "col_rides", "col_revenue", "col_station", "col_week", "col_avg_check", "col_avg_minutes", "col_per_dock", "col_may", "col_june",
          "col_change", "col_drop", "col_drop_pct", "col_per_ride", "june_a", "june_b", "june_c", "june_d", "june_e", "june_f", "june_dup")


def texts(lang: str) -> dict[str, str]:
    """Тексты учебного проекта на языке `lang` (они записываются в файлы проекта, поэтому язык берётся при создании)."""
    return {name: render(f"s_demo_{name}", lang) for name in _NAMES}


def notice_path(root: Path) -> Path:
    return root / ".local" / "notice.json"


def read_notice(root: Path) -> str | None:
    p = notice_path(root)
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return render(data["key"], current_lang()) if data.get("key") else (data.get("text") or None)  # слова подставляются по нынешнему языку
        except ValueError:
            return None
    return None


def _set_notice(root: Path, key: str | None) -> None:
    """Пометка проекта хранится ключом каталога: смена языка меняет её слова без повторной загрузки."""
    if key:
        write_json_atomic(notice_path(root), {"key": key, "at": now()})
    else:
        notice_path(root).unlink(missing_ok=True)


def _source_name(lang: str, key: str) -> str:
    return render(key, lang)


async def import_files(ctx: Context, root: Path, lang: str, progress: Any) -> list[str]:
    """Догружает учебные файлы, которых в проекте ещё нет (повторный вызов без дублей). Возвращает коды отказов."""
    from analyst.local.demo import make_demo

    have = {e["name"] for e in pj.load_doc(root)["sources"] if e.get("type") == "file"}
    todo = [f for f in FILES if _source_name(lang, f[1]) not in have]
    failed: list[str] = []
    if not todo:
        return failed
    files = {p.stem: p for p in make_demo(root / "sources" / "demo-data", lang)}
    fs = await file_svc.project_service(ctx, root)  # отказ подготовки поднимается наверх: тогда нет смысла пробовать каждый файл
    for i, (stem, name_key, extra, answers) in enumerate(todo):
        progress(i, len(todo), _source_name(lang, name_key))
        try:
            insp = await fs.inspect(str(files[stem]), **extra, answers=answers)
            open_q = [q["id"] for q in insp["issues"] if q.get("required") and q["id"] not in answers]
            if open_q:  # вопрос, на который у учебного файла нет заготовленного ответа, не угадывается
                raise ServiceError("needs_answer", T("s_demo_svc_001", p1=open_q[0]), detail=open_q[0])
            spec = {"path": str(files[stem]), "name": _source_name(lang, name_key), "table_base": stem, "sheet": insp.get("sheet"), "headerRow": insp["headerRow"],
                    "columns": insp["columns"], "answers": answers}  # имя таблицы одно на оба языка, человеку показывается имя источника
            for k in ("encoding", "delimiter", "decimal", "view"):
                if insp.get(k):
                    spec[k] = insp[k]
            await file_svc.import_file(ctx, root, spec)
        except ServiceError as exc:
            if exc.code == "local_unavailable":
                raise
            log(f"demo file {stem} not loaded: {exc.code} {exc.message[:200]}")
            failed.append(exc.code)
        except Exception as exc:  # noqa: BLE001 - причина в журнал, проект остаётся рабочим
            err = from_exception(exc)
            log(f"demo file {stem} not loaded: {err.code} {err.message[:200]}")
            failed.append(err.code)
    if todo:  # учебный проект показывает и знания: его таблицы изучаются сразу и вместе
        try:
            await learn_svc.learn(ctx, root, learn_svc.LOCAL, [f[0] for f in FILES], lambda text: progress(len(todo), len(todo), text), manual=True)
        except Exception as exc:  # noqa: BLE001 - проект остаётся рабочим, таблицы изучатся при использовании
            log(f"demo not learned: {from_exception(exc).code}")
            failed.append("not_learned")
    return failed


def is_complete(root: Path, lang: str) -> bool:
    doc = pj.load_doc(root)
    names = {e["name"] for e in doc["sources"] if e.get("type") == "file"}
    want = {_source_name(lang, f[1]) for f in FILES}
    files = pj.files_of(root)
    return want <= names and files.exists("analyses/demo/analysis.yaml") and files.exists(dsh.path_of("demo"))


def _notice_for(err: ServiceError) -> str:
    """Текст по коду причины: временная (не уложились, попробуйте ещё раз) и постоянная (изоляции на этом компьютере нет)."""
    return "s_demo_notice_iso" if err.detail == "isolation_unavailable" else "s_demo_notice_retry"


async def build(ctx: Context, root: Path, language: str, progress: Any = lambda *a: None) -> None:
    """Создаёт или догружает учебные данные, анализ и дашборд. Идемпотентно: повтор после отказа догружает только недостающее."""
    lang_ = "ru" if language == "ru" else "en"
    tx = texts(lang_)
    try:
        failed = await import_files(ctx, root, lang_, progress)
    except ServiceError as err:
        log(f"demo files not loaded: {err.code} {err.detail or ''} {err.message[:200]}")
        _set_notice(root, _notice_for(err))
        pj.trust_store(ctx).trust(root)
        return
    pj.trust_store(ctx).trust(root)  # папку с учебными файлами создала сама программа
    doc = pj.load_doc(root)
    tables = {e["table"] for e in doc["sources"] if e.get("type") == "file"}
    if not {_table(lang_, "s_demo_file_rentals"), _table(lang_, "s_demo_file_stations")} <= tables:
        _set_notice(root, "s_demo_notice_fail")
        return
    files = pj.files_of(root)
    if not (files.exists("analyses/demo/analysis.yaml") and files.exists(dsh.path_of("demo"))):
        progress(0, 1, tx["stage_analysis"])
        try:
            await remove_partial(ctx, root)
            await build_analysis(ctx, root, lang_, tx, tables)
        except ServiceError as err:
            log(f"demo analysis not built: {err.code} {err.message[:300]}")
            _set_notice(root, _notice_for(err) if err.code == "local_unavailable" else "s_demo_notice_fail")
            await remove_partial(ctx, root)
            return
        except Exception as exc:  # noqa: BLE001
            err = from_exception(exc)
            log(f"demo analysis not built: {err.code} {err.message[:300]}")
            _set_notice(root, "s_demo_notice_fail")
            await remove_partial(ctx, root)
            return
    _set_notice(root, "s_demo_notice_fail" if failed else None)


async def remove_partial(ctx: Context, root: Path) -> None:
    """Недостроенный учебный анализ и дашборд убираются целиком, чтобы повтор не оставил дублей."""
    files = pj.files_of(root)
    changes: dict[str, str | None] = {}
    for rel_dir in ("analyses/demo", "analyses/june"):
        for name in files.listdir(rel_dir):
            changes[f"{rel_dir}/{name}"] = None
    if files.exists(dsh.path_of("demo")):
        changes[dsh.path_of("demo")] = None
    if changes:
        was = pj.trust_store(ctx).is_trusted(root)
        files.apply(changes, T("s_demo_svc_004"), now())
        pj.trust_store(ctx).refresh_if(root, was)
    import shutil

    shutil.rmtree(root / ".local" / "runs" / "demo", ignore_errors=True)
    shutil.rmtree(root / ".local" / "runs" / "june", ignore_errors=True)


def _table(lang: str, key: str) -> str:
    from analyst.local.files import table_name

    return table_name({"s_demo_file_stations": "stations", "s_demo_file_rentals": "rentals", "s_demo_file_repairs": "repairs"}[key])


async def build_analysis(ctx: Context, root: Path, lang: str, tx: dict[str, str], tables: set[str]) -> None:
    rides = _table(lang, "s_demo_file_rentals")
    stations = _table(lang, "s_demo_file_stations")
    aid = "demo"
    doc = {"id": aid, "title": tx["analysis"], "params": an.params_store([{"name": "period", "label": tx["param"], "type": "date_range", "value": PERIOD}]),
           "steps": [], "seq": 0}
    an.save(ctx, root, doc, tx["analysis"])
    wp = "ride_date >= {{period.start}} AND ride_date < {{period.end}}"
    c = {k[4:]: f'"{v}"' for k, v in tx.items() if k.startswith("col_")}  # названия колонок результата на языке проекта, в запросе в кавычках
    n = {k[4:]: v for k, v in tx.items() if k.startswith("col_")}

    def add(draft: dict[str, Any]) -> dict[str, Any]:
        _, step = an.apply_draft(ctx, root, aid, {"source": "local", **draft}, "user")
        return step

    intro = add({"kind": "text", "title": tx["intro_t"], "text": tx["intro"]})
    # главные числа сразу после вступления: первое из них становится главным числом анализа в списке
    k_rev = add({"kind": "sql", "title": tx["kpi_revenue"], "after": intro["id"], "chart": {"type": "number", "y": [n["revenue"]]},
                 "sql": f"SELECT sum(amount) AS {c['revenue']} FROM {rides} WHERE {wp}"})
    k_rides = add({"kind": "sql", "title": tx["kpi_rides"], "after": k_rev["id"], "chart": {"type": "number", "y": [n["rides"]]},
                   "sql": f"SELECT count(*) AS {c['rides']} FROM {rides} WHERE {wp}"})
    k_check = add({"kind": "sql", "title": tx["kpi_check"], "after": k_rides["id"], "chart": {"type": "number", "y": [n["avg_check"]]},
                   "sql": f"SELECT round(sum(amount) / count(*), 2) AS {c['avg_check']} FROM {rides} WHERE {wp}"})
    k_min = add({"kind": "sql", "title": tx["kpi_minutes"], "after": k_check["id"], "chart": {"type": "number", "y": [n["avg_minutes"]]},
                 "sql": f"SELECT round(avg(duration_min), 2) AS {c['avg_minutes']} FROM {rides} WHERE {wp}"})
    month = add({"kind": "sql", "title": tx["month"], "chart": {"type": "line", "x": n["month"], "y": [n["revenue"]]},
                 "sql": f"SELECT CAST(date_trunc('month', ride_date) AS DATE) AS {c['month']}, count(*) AS {c['rides']}, sum(amount) AS {c['revenue']} "
                        f"FROM {rides} WHERE {wp} GROUP BY 1 ORDER BY 1"})
    total = add({"kind": "sql", "title": tx["total"], "sql": f"SELECT count(*) AS {c['rides']}, sum(amount) AS {c['revenue']} FROM {rides} WHERE {wp}"})
    uniq = add({"kind": "sql", "title": tx["uniq"], "chart": {"type": "number", "y": [n["rides"]]},
                "sql": f"SELECT count(DISTINCT rental_id) AS {c['rides']} FROM {rides} WHERE {wp}"})
    add({"kind": "text", "title": tx["dup_t"], "text": tx["dup"]})
    fixed = add({"kind": "sql", "title": tx["fixed"], "chart": {"type": "number", "y": [n["revenue"]]},
                 "sql": f"SELECT sum(amount) AS {c['revenue']} FROM (SELECT DISTINCT * FROM {rides}) WHERE {wp}"})
    # выручка на поездку считается от шагов без повторов: пример не учит делить числа, в которых повторы посчитаны дважды
    add({"kind": "sql", "title": tx["per"], "chart": {"type": "number", "y": [n["per_ride"]]},
         "sql": f"SELECT round(f.{c['revenue']} / u.{c['rides']}, 2) AS {c['per_ride']} FROM {fixed['name']} f, {uniq['name']} u"})
    st = add({"kind": "sql", "title": tx["stations"], "chart": {"type": "bar", "x": n["station"], "y": [n["revenue"]]},
              "sql": f"SELECT s.station_name AS {c['station']}, sum(r.amount) AS {c['revenue']} FROM {rides} r JOIN {stations} s ON s.station_code = r.station_code "
                     f"WHERE {wp} GROUP BY 1 ORDER BY 2 DESC"})
    week = add({"kind": "sql", "title": tx["week"], "chart": {"type": "area", "x": n["week"], "y": [n["revenue"]]},
                "sql": f"SELECT CAST(date_trunc('week', ride_date) AS DATE) AS {c['week']}, sum(amount) AS {c['revenue']} FROM {rides} WHERE {wp} GROUP BY 1 ORDER BY 1"})
    month_bar = add({"kind": "sql", "title": tx["month_bar"], "chart": {"type": "bar", "x": n["month"], "y": [n["revenue"]]},
                     "sql": f"SELECT CAST(date_trunc('month', ride_date) AS DATE) AS {c['month']}, sum(amount) AS {c['revenue']} FROM {rides} WHERE {wp} GROUP BY 1 ORDER BY 1"})
    heat = add({"kind": "sql", "title": tx["heat"], "chart": {"type": "heat", "x": n["month"], "series": n["station"], "y": [n["revenue"]]},
                "sql": f"SELECT s.station_name AS {c['station']}, CAST(date_trunc('month', r.ride_date) AS DATE) AS {c['month']}, sum(r.amount) AS {c['revenue']} FROM {rides} r "
                       f"JOIN {stations} s ON s.station_code = r.station_code WHERE {wp} GROUP BY 1, 2 ORDER BY 1, 2"})
    dock = add({"kind": "sql", "title": tx["dock"], "chart": {"type": "bar", "x": n["station"], "y": [n["per_dock"]]},
                "sql": f"SELECT s.station_name AS {c['station']}, round(count(*) * 1.0 / s.docks, 1) AS {c['per_dock']} FROM {rides} r JOIN {stations} s ON s.station_code = r.station_code "
                       f"WHERE {wp} GROUP BY s.station_name, s.docks ORDER BY 2 DESC"})
    # второй анализ: почему июнь ниже мая; в тексте каждое число — ссылка на результат
    jid = "june"
    jdoc = {"id": jid, "title": tx["june"], "params": an.params_store([{"name": "period", "label": tx["param"], "type": "date_range", "value": PERIOD}]), "steps": [], "seq": 0}
    an.save(ctx, root, jdoc, tx["june"])

    def jadd(draft: dict[str, Any]) -> dict[str, Any]:
        _, st_ = an.apply_draft(ctx, root, jid, {"source": "local", **draft}, "user")
        return st_

    jtext = jadd({"kind": "text", "title": tx["june"], "text": ""})
    jm = jadd({"kind": "sql", "title": tx["june_months"], "chart": {"type": "bar", "x": n["month"], "y": [n["revenue"]]},
               "sql": f"SELECT CAST(date_trunc('month', ride_date) AS DATE) AS {c['month']}, sum(amount) AS {c['revenue']} FROM {rides} WHERE {wp} GROUP BY 1 ORDER BY 1"})
    jc = jadd({"kind": "sql", "title": tx["june_change"], "chart": {"type": "bar", "x": n["station"], "y": [n["change"]]},
               "sql": f"SELECT {c['station']}, {c['may']}, {c['june']}, {c['june']} - {c['may']} AS {c['change']} FROM (SELECT s.station_name AS {c['station']}, "
                      f"sum(CASE WHEN CAST(date_trunc('month', r.ride_date) AS DATE) = DATE '2024-05-01' THEN r.amount ELSE 0 END) AS {c['may']}, "
                      f"sum(CASE WHEN CAST(date_trunc('month', r.ride_date) AS DATE) = DATE '2024-06-01' THEN r.amount ELSE 0 END) AS {c['june']} "
                      f"FROM {rides} r JOIN {stations} s ON s.station_code = r.station_code WHERE {wp} GROUP BY 1) ORDER BY {c['change']}"})
    jt = jadd({"kind": "sql", "title": tx["june_top"], "sql": f"SELECT {c['station']}, {c['change']} FROM {jc['name']} ORDER BY {c['change']} LIMIT 1"})
    jd = jadd({"kind": "sql", "title": tx["june_drop"], "chart": {"type": "number", "y": [n["drop"]]},
               "sql": f"SELECT (SELECT {c['revenue']} FROM {jm['name']} WHERE {c['month']} = '2024-05-01') - (SELECT {c['revenue']} FROM {jm['name']} WHERE {c['month']} = '2024-06-01') AS {c['drop']}"})
    jp = jadd({"kind": "sql", "title": tx["june_pct"], "chart": {"type": "number", "y": [n["drop_pct"]]},
               "sql": f"SELECT round(100.0 * d.{c['drop']} / (SELECT {c['revenue']} FROM {jm['name']} WHERE {c['month']} = '2024-05-01'), 1) AS {c['drop_pct']} FROM {jd['name']} d"})
    pdoc = pj.load_doc(root)
    for adoc_id in (aid, jid):
        doc = an.load(root, adoc_id)
        g = an.graph(root, doc)
        wanted = {s["id"] for s in doc["steps"] if s["kind"] == "sql"}
        for sid in an.order_for(doc, g, wanted):
            step = next(s for s in doc["steps"] if s["id"] == sid)
            await an.execute_step(ctx, root, pdoc, doc, step, g)
            an.store_calc(root, adoc_id, sid)
    # текст: слова из каталога, числа только ссылками на готовые результаты
    refs = {
        "may": {"result": _ref(root, jid, jm), "column": n["revenue"], "key": {n["month"]: "2024-05-01"}},
        "june": {"result": _ref(root, jid, jm), "column": n["revenue"], "key": {n["month"]: "2024-06-01"}},
        "drop": {"result": _ref(root, jid, jd), "column": n["drop"], "key": {}},
        "pct": {"result": _ref(root, jid, jp), "column": n["drop_pct"], "key": {}},
        "station": {"result": _ref(root, jid, jt), "column": n["station"], "key": {}},
        "change": {"result": _ref(root, jid, jt), "column": n["change"], "key": {}},
    }
    text = (f"{tx['june_a']} {{{{june}}}}, {tx['june_b']} {{{{may}}}}{tx['june_c']} {{{{drop}}}} ({{{{pct}}}} {tx['june_d']} "
            f"{tx['june_e']}{{{{station}}}}{tx['june_f']} {{{{change}}}}.\n\n{tx['june_dup']}")
    jdoc = an.load(root, jid)
    for st_ in jdoc["steps"]:
        if st_["id"] == jtext["id"]:
            st_["text"], st_["refs"] = text, refs
    an.save(ctx, root, jdoc, tx["june"])
    d = {"id": "demo", "title": tx["dash"], "params": an.params_store([{"name": "period", "label": tx["param"], "type": "date_range", "value": PERIOD}]),
         "tiles": []}
    layout = (
        (k_rev, tx["kpi_revenue"], (0, 0, 3, 3)), (k_rides, tx["kpi_rides"], (3, 0, 3, 3)),
        (k_check, tx["kpi_check"], (6, 0, 3, 3)), (k_min, tx["kpi_minutes"], (9, 0, 3, 3)),
        (week, tx["week"], (0, 3, 8, 4)), (month_bar, tx["month_bar"], (8, 3, 4, 4)),
        (heat, tx["heat"], (0, 7, 8, 4)), (dock, tx["dock"], (8, 7, 4, 4)),
        (st, tx["tile_st"], (0, 11, 12, 4)),
    )
    for i, (step, title, at) in enumerate(layout, 1):
        d["tiles"].append({"id": f"t{i}", "analysis": aid, "step": step["id"], "title": title, "at": dict(zip("xywh", at, strict=True)),
                           "params": {"period": "period"}, "ignores": []})
    dsh.save(ctx, root, d, tx["dash"])
    await dsh.refresh(ctx, root, "demo", lambda *a: None)


def _ref(root: Path, aid: str, step: dict[str, Any]) -> str:
    run = an.read_run(root, aid, step["id"])
    return str(run["ref"])
