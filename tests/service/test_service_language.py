"""Тексты программы показываются на языке программы при показе, а не на языке в момент расчёта; кириллицы нет нигде, кроме слов человека.

Английский проект: ни одной кириллической буквы во всех ответах, которые читают данные. Русский проект после переключения на английский:
кириллица допустима только в явном списке слов, созданных по-русски (названия учебного проекта, его шагов и колонок, значения данных).
"""

from __future__ import annotations

import io
import json
import os
import re
from pathlib import Path

import pytest
from openpyxl import load_workbook
from svc_client import Service

from analyst.local.demo import STATIONS
from analyst.text import RU
from analyst.text.templates import PROJECT_NOTES

pytestmark = pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")
CYR = re.compile("[\u0400-\u04ff]")

# слова, созданные по-русски вместе с русским учебным проектом: названия источников, анализов, шагов, плиток, колонок, тексты анализа и значения данных
RUSSIAN_BY_DESIGN = sorted(
    {v for k, v in RU.items() if k.startswith("s_demo_") and isinstance(v, str) and CYR.search(v)} | {name for _, name in STATIONS} | {"Учебный проект"}
    | {v.lower() for k, v in RU.items() if k.startswith("s_demo_file_")}  # номера источников из русских имён: станции, прокат, ремонт
    | {"Журнал ремонта велосипедов", "Работы / Часы", "Работы / Стоимость", "Пробег / м", "Итого"}
    | {v[:28] for k, v in RU.items() if k.startswith("s_demo_") and isinstance(v, str)}  # названия листов Excel обрезаются до 28 знаков
    | {line.strip().translate(str.maketrans({"<": "‹", ">": "›"})) for line in PROJECT_NOTES["ru"].splitlines() if CYR.search(line)},  # PROJECT.md, написанный по-русски  # заголовки и подписи русского файла ремонта
    key=len, reverse=True,
)


ID = re.compile(r"^Ч-\d\d$")  # номера проверок (Ч-01 …) — постоянные идентификаторы, а не слова


def cyrillic_outside(allowed: list[str], value, path: str = "") -> list[str]:
    """Пути и строки с кириллицей, оставшейся после вычёркивания слов человека."""
    found: list[str] = []

    def walk(v, where: str) -> None:
        if isinstance(v, str):
            if ID.match(v):
                return
            rest = v
            for word in allowed:
                rest = rest.replace(word, " ")
            if CYR.search(rest):
                found.append(f"{where}: {v[:160]}")
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(x, f"{where}.{k}")
        elif isinstance(v, list | tuple):
            for n, x in enumerate(v):
                walk(x, f"{where}[{n}]")

    walk(value, path)
    return found


def strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from strings(x)
    elif isinstance(v, list | tuple):
        for x in v:
            yield from strings(x)


def read_everything(svc, tmp_path: Path, path: str) -> dict:
    out: dict = {}
    proj = svc.call("project.get", {"project": path})
    out["info"] = svc.call("app.info")
    out["project"] = proj
    for card in proj["analyses"]:
        a = svc.call("analysis.get", {"project": path, "analysis": card["id"]})
        out[f"analysis:{card['id']}"] = a
        for st in a["steps"]:
            if st["kind"] == "sql" and st["result"]:
                col = st["result"]["columns"][0]["name"]
                out[f"passport:{card['id']}:{st['id']}"] = svc.call("result.passport", {"project": path, "ref": st["result"]["ref"], "column": col, "row": 0})
    for card in proj["dashboards"]:
        out[f"dashboard:{card['id']}"] = svc.call("dashboard.get", {"project": path, "dashboard": card["id"]})
    k = svc.call("knowledge.list", {"project": path})
    out["knowledge"] = k
    for q in k["questions"]:
        out[f"effect:{q['id']}"] = svc.call("knowledge.effect", {"project": path, "question": q["id"]})
    out["tables"] = svc.call("source.tables", {"project": path})
    for s in proj["sources"]:
        for level in (1, 2, 3):
            out[f"preview:{s['id']}:{level}"] = svc.call("source.preview", {"project": path, "source": s["id"], "level": level})
    for card in proj["analyses"]:
        a = out[f"analysis:{card['id']}"]
        for st in a["steps"]:
            for name, r in (st.get("refs") or {}).items():  # число из текста
                out[f"passport:text:{card['id']}:{st['id']}:{name}"] = svc.call("result.passport", {"project": path, "ref": r["result"], "column": r["column"], "key": r["key"]} if r.get("key") else {"project": path, "ref": r["result"], "column": r["column"], "row": 0})
            if st["kind"] == "sql" and st["result"] and st["result"]["rows"] > 1:  # число из шага с группировкой
                col = st["result"]["columns"][-1]["name"]
                out[f"passport:grouped:{card['id']}:{st['id']}"] = svc.call("result.passport", {"project": path, "ref": st["result"]["ref"], "column": col, "row": 1})
    for card in proj["dashboards"]:
        for tile in out[f"dashboard:{card['id']}"]["tiles"]:  # число из плитки дашборда
            if tile["result"]:
                out[f"passport:tile:{tile['id']}"] = svc.call("result.passport", {"project": path, "ref": tile["result"]["ref"], "column": tile["result"]["columns"][-1]["name"], "row": 0})
    out["journal"] = svc.call("journal.list", {"project": path, "offset": 0, "limit": 20})
    exp = tmp_path / "exp"
    exp.mkdir(exist_ok=True)
    first = proj["analyses"][0]["id"]
    out["export.preview"] = svc.call("export.preview", {"project": path, "what": {"analysis": first}, "format": "html"})
    for fmt in ("html", "xlsx"):
        target = exp / f"e.{fmt}"
        svc.op("export.create", {"project": path, "what": {"analysis": first}, "format": fmt, "path": str(target), "includeHidden": False})
    out["export.html"] = re.sub(r"<style.*?</style>", "", (exp / "e.html").read_text(encoding="utf-8"), flags=re.S)
    wb = load_workbook(io.BytesIO((exp / "e.xlsx").read_bytes()))
    out["export.xlsx"] = [[str(c.value) for c in row if c.value is not None] for ws in wb for row in ws.iter_rows()] + [wb.sheetnames]
    return out


def test_an_english_project_has_no_cyrillic_in_any_answer_that_reads_data(tmp_path):
    svc = Service(tmp_path)
    try:
        svc.op("app.settings", {"language": "en"})
        first = svc.op("project.demo", timeout=120)
        svc.job(first["job"], 300)
        everything = read_everything(svc, tmp_path, first["path"])
        bad = {k: cyrillic_outside([], v, k) for k, v in everything.items()}
        bad = {k: v for k, v in bad.items() if v}
        assert not bad, json.dumps(bad, ensure_ascii=False, indent=1)[:3000]
        quotes = {k: [x for x in strings(v) if "«" in x or "»" in x] for k, v in everything.items()}
        assert not {k: v for k, v in quotes.items() if v}, quotes  # английские тексты программы без русских кавычек
    finally:
        svc.close()


def test_a_russian_project_shown_in_english_keeps_cyrillic_only_in_words_made_in_russian(tmp_path):
    svc = Service(tmp_path)
    try:
        svc.op("app.settings", {"language": "ru"})
        first = svc.op("project.demo", timeout=120)
        svc.job(first["job"], 300)
        svc.op("app.settings", {"language": "en"})  # язык переключён в открытом проекте
        everything = read_everything(svc, tmp_path, first["path"])
        bad = {k: cyrillic_outside(RUSSIAN_BY_DESIGN, v, k) for k, v in everything.items()}
        bad = {k: v for k, v in bad.items() if v}
        assert not bad, json.dumps(bad, ensure_ascii=False, indent=1)[:3000]
        # слова программы заговорили по-английски: находка, вердикт и вопрос
        an = next(v for k, v in everything.items() if k.startswith("analysis:") and v["title"] == "Почему просел июнь")
        assert any("recorded twice" in f["message"] for s in an["steps"] for f in s["findings"])
        assert any(q["text"].startswith("Count the repeated rows") for q in everything["knowledge"]["questions"])
    finally:
        svc.close()
