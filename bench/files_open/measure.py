"""Замер изучения «грязных» файлов (bench/files_open): найдено верно, пропущено, неверных, вопросов на файл, время.

Запуск: python bench/files_open/measure.py   (нужен Windows: изолированный процесс). Ответы — truth.json, написан до запуска.
Неверный факт со статусом «проверено» — ошибка (critical): такого быть не должно.
"""

from __future__ import annotations

import asyncio
import csv
import json
import shutil
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

from analyst.contracts import FactKind, FactStatus, KnowledgeMode
from analyst.knowledge import KnowledgeStore
from analyst.knowledge.local import learn_local
from analyst.local.executor import LocalExecutor
from analyst.local.files import FileService, table_name

HERE = Path(__file__).resolve().parent
TRUTH = json.loads((HERE / "truth.json").read_text(encoding="utf-8"))


async def import_all(ex: LocalExecutor, files: Path, log: dict[str, list[str]]) -> dict[str, float]:
    fs = FileService(ex)
    times: dict[str, float] = {}
    for p in sorted(files.glob("*.csv")):
        t0 = time.time()
        answers: dict[str, str] = {}
        for _ in range(6):
            insp = await fs.inspect(str(p), answers=answers)
            todo = [i for i in insp["issues"] if i.get("required") and i["id"] not in answers and i.get("choices")]
            if not todo:
                break
            for i in todo:
                answers[i["id"]] = i["choices"][0]["id"]  # человек выбирает первый предложенный вариант
        spec = {"path": str(p), "name": p.name, "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"], "answers": answers}
        for k in ("encoding", "delimiter", "decimal"):
            if insp.get(k):
                spec[k] = insp[k]
        r = await fs.import_file(spec)
        log[p.stem] = [f"{k}={v}" for k, v in answers.items()] + ([f"итого убрано {r.dropped_totals}"] if r.dropped_totals else [])
        times[p.stem] = time.time() - t0
    return times


def facts_of(st, table, kind):
    return [f for f in st.facts(f"main.{table_name(table)}") if f.kind is kind]


def score(st, ex_tables: dict[str, dict]) -> tuple[dict[str, dict], list[str]]:
    per: dict[str, dict] = {}
    notes: list[str] = []
    for name, tr in TRUTH.items():
        tab = table_name(name)
        r = {"found": 0, "missed": 0, "wrong": 0, "critical": 0, "assumed_ok": 0, "q": 0}
        per[name] = r

        def ok(label):
            r["found"] += 1

        def miss(label):
            r["missed"] += 1
            notes.append(f"пропущено {name}: {label}")

        def wrong(label, status):
            r["wrong"] += 1
            if status is FactStatus.VERIFIED:
                r["critical"] += 1
                notes.append(f"ОШИБКА (проверено) {name}: {label}")
            else:
                notes.append(f"неверно (предположение) {name}: {label}")

        keys = [f for f in st.facts(f"main.{tab}") if f.kind in (FactKind.GRAIN, FactKind.KEY) and f.data.get("unique", True)]
        want = tr.get("grain")
        gcols = {tuple(sorted(f.data["columns"])): f for f in keys}
        if want:
            f = gcols.get(tuple(sorted(want)))
            if f is None:
                miss(f"ключ {want}")
            elif tr.get("small_file") and f.status is FactStatus.VERIFIED:
                wrong(f"ключ {want} на маленьком файле назван проверенным", f.status)
            else:
                ok("ключ")
                if tr.get("small_file"):
                    r["assumed_ok"] += 1
        elif want is None and "grain" in tr:
            for f in keys:
                if f.kind is FactKind.GRAIN:
                    wrong(f"ключ {f.data['columns']} при повторах строк", f.status)
        for bad in tr.get("keys_forbidden_verified", ()):
            f = gcols.get(tuple(sorted(bad)))
            if f is not None and f.status is FactStatus.VERIFIED:
                wrong(f"ключ {bad} назван проверенным", f.status)
        rels = {(tuple(f.data["from"]), f.data["to"].split(".", 1)[-1]): f for f in st.facts(f"main.{tab}") if f.kind is FactKind.RELATION and "versioned" not in f.id}
        for col, parent in tr.get("relations", ()):
            f = rels.get(((col,), table_name(parent)))
            ok("связь") if f is not None else miss(f"связь {col} -> {parent}")
        for col, parent in tr.get("relations_forbidden_verified", ()):
            f = rels.get(((col,), table_name(parent)))
            if f is not None and f.status is FactStatus.VERIFIED:
                wrong(f"связь {col} -> {parent} проверена, хотя значения записаны по-разному", f.status)
        for col, parent in tr.get("relations_assumed_normalized", ()):
            f = rels.get(((col,), table_name(parent)))
            if f is None:
                miss(f"связь через нули слева {col} -> {parent}")
            elif f.status is FactStatus.VERIFIED or f.data.get("normalize") != "pad_zeros":
                wrong(f"связь {col} -> {parent}: нули слева отброшены без предположения", f.status)
            else:
                ok("связь через нули слева (предположение)")
        if tr.get("no_main_date"):
            mains = [f for f in facts_of(st, name, FactKind.DATE) if f.data.get("role") == "main"]
            ok("главной даты нет") if not mains else wrong(f"главная дата {[f.data['column'] for f in mains]} у таблицы без события", FactStatus.ASSUMED)
        amb = tr.get("relation_ambiguous")
        allowed_amb = {((amb[0],), table_name(p)) for p in amb[1]} if amb else set()
        for col, parent in tr.get("relations_assumed_only", ()):
            f = rels.get(((col,), table_name(parent)))
            if f is not None and f.status is FactStatus.VERIFIED:
                wrong(f"связь {col} -> {parent} проверена, хотя номер уникален в обеих таблицах", f.status)
            else:
                ok("связь при уникальном номере в обеих: не проверена") if f is not None else ok("связи нет (допустимо)")
        allowed = {((c,), table_name(p)) for c, p in tr.get("relations_assumed_only", ())} | allowed_amb | {((c,), table_name(p)) for c, p in tr.get("relations", ())} | {((c,), table_name(p)) for c, p in tr.get("relations_assumed_normalized", ())}
        for k, f in rels.items():
            if k not in allowed and k not in {((c,), table_name(p)) for c, p in tr.get("relations_forbidden_verified", ())}:
                wrong(f"лишняя связь {k[0]} -> {k[1]}", f.status)
        md = tr.get("main_date")
        if md:
            mains = [f for f in facts_of(st, name, FactKind.DATE) if f.data.get("role") == "main"]
            if any(f.data["column"] == md for f in mains):
                ok("главная дата")
            else:
                miss(f"главная дата {md}") if not mains else wrong(f"главная дата {[f.data['column'] for f in mains]} вместо {md}", FactStatus.ASSUMED)
        if "duplicate_rows" in tr:
            t = [f for f in facts_of(st, name, FactKind.TABLE) if "duplicate_rows" in f.data]
            ok("повторы") if t and t[0].data["duplicate_rows"] == tr["duplicate_rows"] else miss(f"повторы строк {tr['duplicate_rows']}")
        if "sibling_with" in tr:
            t = [f for f in facts_of(st, name, FactKind.TABLE) if f.data.get("sibling", "").split(".", 1)[-1] == table_name(tr["sibling_with"])]
            ok("соседний месяц") if t else miss(f"часть набора с {tr['sibling_with']}")
        if "sibling_overlap" in tr:
            so = tr["sibling_overlap"]
            t = [f for f in facts_of(st, name, FactKind.TABLE)
                 if (f.data.get("sibling") or f.data.get("copy_of") or "").split(".", 1)[-1] == table_name(so["with"])]
            if t and t[0].data.get("overlap_rows") == so["rows"]:
                ok("перекрытие выгрузок")
            else:
                miss(f"перекрытие с {so['with']}: {so['rows']} строк целиком в обеих (найдено {t[0].data.get('overlap_rows') if t else 'нет'})")
        if "relation_ambiguous" in tr:
            col, parents = tr["relation_ambiguous"]
            rs = [f for f in st.facts(f"main.{tab}") if f.kind is FactKind.RELATION and f.data["from"] == [col]]
            bad = [f for f in rs if f.status is FactStatus.VERIFIED]
            for f in bad:
                wrong(f"связь {col} -> {f.data['to']} проверена при нескольких подходящих родителях", f.status)
            qs = [q for q in st.questions() if q.kind == "relation_target" and q.table == f"main.{tab}"]
            ok("несколько родителей: не проверено, вопрос человеку") if not bad and qs and len(qs[0].option_ids) >= 3 else miss("вопрос о том, к какой таблице относится номер")
        for col in tr.get("units", ()):
            u = [f for f in facts_of(st, name, FactKind.UNIT) if f.data.get("column") == col]
            ok("единица в названии") if u else miss(f"единица у {col}")
        if "mixed_units" in tr:
            col = tr["mixed_units"]
            m = [f for f in facts_of(st, name, FactKind.MEASURE) if f.data.get("name") == col and f.data.get("additive") == "нет"]
            q = [q for q in st.questions() if q.kind == "mixed_units"]
            ok("разные единицы у строк: не суммируется, вопрос") if m and q else miss(f"разные единицы у строк в {col}")
        for col in tr.get("nonadditive", ()):
            t = [f for f in facts_of(st, name, FactKind.MEASURE) if f.data.get("name") == col and f.data.get("additive") in ("нет", "не по времени")]
            ok("не суммируется") if t else miss(f"{col} не суммируется")
        if "mixed_currency_column" in tr:
            col = tr["mixed_currency_column"]
            bad = [f for f in st.facts(f"main.{tab}") if f.kind in (FactKind.UNIT, FactKind.MEASURE) and (f.data.get("column") == col or f.data.get("name") == col)]
            if bad:
                for f in bad:
                    wrong(f"колонка со смешанными валютами принята как одна мера/единица ({f.text[:50]})", f.status)
            else:
                ok("смешанные валюты не приняты за число")
        if tr.get("tab_no_is_text"):
            c = next((c for c in ex_tables[tab]["columns"] if c["name"] == "tab_no"), None)
            ok("номер остался текстом") if c and "VARCHAR" in str(c["type"]).upper() else miss("номер с нулями остался текстом")
        if "total_row_inside" in tr:
            rows = ex_tables[tab]["rows"]
            with (HERE / "files" / f"{name}.csv").open(encoding="utf-8") as fh:
                data = [x for x in csv.reader(fh)][1:]
            expect = len([x for x in data if x[0] != "Итого"])
            ok("«Итого» не стало данными") if rows == expect else miss(f"строка «Итого» осталась в данных ({rows} вместо {expect})")
        if "event_pair" in tr:
            a, b = tr["event_pair"]
            d = [f for f in facts_of(st, name, FactKind.DATE) if f.data.get("column") == b]
            ok("событие с длительностью") if d and d[0].data.get("pair") == a and d[0].data.get("role") == "other" else miss("конец события с парой")
        r["q"] = sum(1 for q in st.questions() if q.table == f"main.{tab}")
    return per, notes


async def main() -> None:
    data_dir = Path(tempfile.gettempdir()) / "provenum_test_data"
    work = Path(tempfile.mkdtemp(prefix="dirty_"))
    ex = LocalExecutor(work / "proj", data_dir, require_full=True)
    try:
        log: dict[str, list[str]] = {}
        t_imp = await import_all(ex, HERE / "files", log)
        t0 = time.time()
        _learned = await learn_local(ex, "local", work / "proj")
        learn_s = time.time() - t0
        print("skipped:", _learned.report.get("skipped")[:3] if _learned.report.get("skipped") else None)
        st = KnowledgeStore(work / "proj", KnowledgeMode.AUTO)
        tabs = {e.name: {"rows": e.rows, "columns": e.columns} for e in ex.tables()}
        per, notes = score(st, tabs)
        print("| файл | верно | пропущено | неверных | из них «проверено» | вопросов |")
        print("|---|---|---|---|---|---|")
        tot = defaultdict(int)
        for n, r in per.items():
            print(f"| {n} | {r['found']} | {r['missed']} | {r['wrong']} | {r['critical']} | {r['q']} |")
            for k in r:
                tot[k] += r[k]
        print(f"| ИТОГО | {tot['found']} | {tot['missed']} | {tot['wrong']} | {tot['critical']} | {tot['q']} (всего вопросов в проекте: {len(st.questions())}) |")
        print(f"\nвремя изучения {learn_s:.1f} с на {len(per)} таблиц (импорт {sum(t_imp.values()):.1f} с)")
        print("\nОтветы на вопросы импорта (первый вариант):", {k: v for k, v in log.items() if v})
        print()
        for n in notes:
            print(" -", n)
        if "--facts" in sys.argv:
            print("\nВсе знания:")
            for f in st.facts():
                if f.kind is FactKind.TABLE and f.data.get("rows_estimate") is not None:
                    continue
                print(f"  {f.table[5:]:<18} {f.kind.value:<9} {f.status.value:<9} {f.text[:120]}")
        print("\nВопросы:")
        for q in st.questions():
            print(f"  [{q.kind}] {q.table}: {q.question.text[:110]}")
    finally:
        await ex.stop()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
