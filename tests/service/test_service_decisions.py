"""Решения человека по вопросам изучения доходят до допущений паспорта, HTML и Excel: валюты, повторы, объединение выгрузок."""

from __future__ import annotations

import asyncio
import io
import uuid
from pathlib import Path

import asyncpg
import pytest
from openpyxl import load_workbook
from pg_support import all_tables, pg_cfg, pg_info
from svc_client import Service

SCHEMA = """
create table payments (id int primary key, paid_on date not null, amount numeric(12,2) not null, currency text not null);
insert into payments select g, date '2024-01-01' + (g % 60), (g % 17) * 100 + 50, (array['KZT','USD','EUR'])[g % 3 + 1] from generate_series(1, 600) g;
create table visits (visit_id int, day date, shop text, qty int);
insert into visits select g, date '2024-03-01' + (g % 30), 'S' || (g % 5), g % 7 from generate_series(1, 500) g;
insert into visits select * from visits where visit_id <= 60;
create table sales_2023 (id int primary key, sold_on date, amount numeric(12,2), shop text);
create table sales_2024 (id int primary key, sold_on date, amount numeric(12,2), shop text);
insert into sales_2023 select g, date '2023-01-01' + (g % 300), g % 50 * 10, 'S' || (g % 4) from generate_series(1, 400) g;
insert into sales_2024 select g, date '2024-01-01' + (g % 300), g % 50 * 10, 'S' || (g % 4) from generate_series(41, 400) g;
insert into sales_2024 select * from sales_2023 where id <= 40;
"""

CASES = {
    # ключ: (вариант ответа, SQL шага, допущение в паспорте)
    "currency": ("as_is", "SELECT sum(amount) AS total FROM public.payments", "складываются как есть по решению человека"),
    "duplicates": ("keep", "SELECT count(*) AS n FROM public.visits", "оставлены по решению человека"),
    "combine": ("all", "SELECT count(*) AS n FROM (SELECT * FROM public.sales_2023 UNION ALL SELECT * FROM public.sales_2024) t", "объединены целиком по решению человека"),
}


@pytest.fixture(scope="module")
def scratch_db():
    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    name = "prv_dec_" + uuid.uuid4().hex[:8]
    adm = info["admin"]

    async def admin(database: str, *sql: str) -> None:
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database=database)
        try:
            for q in sql:
                await c.execute(q)
        finally:
            await c.close()

    asyncio.run(admin("postgres", f'create database "{name}"'))
    asyncio.run(admin(name, SCHEMA, f'grant select on all tables in schema public to "{info["reader"]["user"]}"'))
    yield info, name
    asyncio.run(admin("postgres", f'drop database if exists "{name}" with (force)'))


@pytest.fixture
def env(scratch_db, tmp_path):
    info, name = scratch_db
    svc = Service(tmp_path)
    proj = svc.op("project.create", {"name": "Решения", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info, database=name), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": True})
    svc.job(svc.op("knowledge.scan", {"project": proj["path"], "source": "база", "tables": all_tables(svc, proj["path"], "база")})["job"], 300)
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Решения"})
    for title, (_, sql, _) in CASES.items():
        svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": title, "sql": sql}})
    yield svc, proj, a
    svc.close()


def question_with(svc, proj, option):
    return next(q for q in svc.call("knowledge.list", {"project": proj["path"]})["questions"] if any(o["id"] == option for o in q["options"]))


def passports(svc, proj, a):
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    out = {}
    for st in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]:
        out[st["title"]] = svc.call("result.passport", {"project": proj["path"], "ref": st["result"]["ref"], "column": st["result"]["columns"][0]["name"], "row": 0})
    return out


def test_every_decision_reaches_the_passport_html_and_excel_and_leaves_with_the_answer(env, tmp_path):
    svc, proj, a = env
    before = passports(svc, proj, a)
    for title, (_, _, phrase) in CASES.items():  # без ответа допущения нет
        assert not any(phrase in x for x in before[title]["assumptions"]), title
    asked = {}
    for title, (option, _, _) in CASES.items():
        q = question_with(svc, proj, option)
        asked[title] = q["id"]
        svc.op("knowledge.answer", {"project": proj["path"], "question": q["id"], "option": option})
    after = passports(svc, proj, a)
    out = tmp_path / "o"
    out.mkdir()
    svc.op("export.create", {"project": proj["path"], "what": {"analysis": a["id"]}, "format": "html", "path": str(out / "d.html"), "includeHidden": False})
    svc.op("export.create", {"project": proj["path"], "what": {"analysis": a["id"]}, "format": "xlsx", "path": str(out / "d.xlsx"), "includeHidden": False})
    html = (out / "d.html").read_text(encoding="utf-8")
    wb = load_workbook(io.BytesIO((out / "d.xlsx").read_bytes()))
    src = wb[wb.sheetnames[0]] if "Откуда числа" not in wb.sheetnames else wb["Откуда числа"]
    head = [c.value for c in src[1]]
    col = head.index("Допущения")
    sheet_text = {row[1]: str(row[col] or "") for row in src.iter_rows(min_row=2, values_only=True)}
    for title, (_, _, phrase) in CASES.items():
        assert any(phrase in x for x in after[title]["assumptions"]), (title, after[title]["assumptions"])  # паспорт
        assert phrase in html  # HTML
        assert phrase in sheet_text[title], (title, sheet_text[title])  # Excel
    # отмена ответа убирает допущение у числа
    svc.op("knowledge.unanswer", {"project": proj["path"], "question": asked["currency"]})
    again = passports(svc, proj, a)
    assert not any(CASES["currency"][2] in x for x in again["currency"]["assumptions"])
    assert any(CASES["duplicates"][2] in x for x in again["duplicates"]["assumptions"])  # чужие решения остались


def test_finding_and_tile_carry_the_open_question_and_lose_it_after_the_answer(env):
    import json as _json

    from analyst.service import analyses as an

    svc, proj, a = env
    root = Path(proj["path"])
    q = question_with(svc, proj, "as_is")
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    steps = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]
    cur = next(s for s in steps if s["title"] == "currency")

    def view():
        return next(s for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"] if s["id"] == cur["id"])

    def unit(findings):
        return next(f for f in findings if f["id"] == "Ч-08")

    assert unit(cur["findings"])["question"] == q["id"]  # вопрос назвала настоящая проверка по изученным данным
    chk = svc.call("result.passport", {"project": proj["path"], "ref": view()["result"]["ref"], "column": "total", "row": 0})
    assert unit(chk["findings"])["question"] == q["id"]
    d = svc.op("dashboard.create", {"project": proj["path"], "title": "Д"})
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [],
                              "tiles": [{"id": "t1", "stepId": cur["id"], "analysisId": a["id"], "title": "Валюты", "at": {"x": 0, "y": 0, "w": 6, "h": 4}, "params": {}, "ignores": []}]})
    svc.job(svc.op("dashboard.refresh", {"project": proj["path"], "dashboard": d["id"]})["job"], 300)
    tile = lambda: svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})["tiles"][0]  # noqa: E731
    assert tile()["question"] == q["id"]  # и плитка
    svc.op("knowledge.answer", {"project": proj["path"], "question": q["id"], "option": "as_is"})
    assert "question" not in unit(view()["findings"]) and "question" not in tile()  # ответ убрал поле без перезапуска
    svc.op("knowledge.unanswer", {"project": proj["path"], "question": q["id"]})
    assert unit(view()["findings"])["question"] == q["id"] == tile()["question"]  # отмена вернула
    # находки, сохранённые до появления поля, читаются как раньше
    run_file = an.runs_path(root, a["id"], cur["id"])
    run = _json.loads(run_file.read_text(encoding="utf-8"))
    for f in run["findings"]:
        f["evidence"].pop("question", None)
    run_file.write_text(_json.dumps(run, ensure_ascii=False), encoding="utf-8")
    assert "question" not in unit(view()["findings"])
    # самая строгая непринятая находка: предупреждение с вопросом проигрывает блокировке без вопроса, но блокировка с вопросом выигрывает
    from analyst.service import dashboards as dsh

    def fake(findings):
        def status(_root, _dash, _tile):
            return {"step": {}, "run": None, "stale": False, "staleReason": None, "ns": {"state": "warning", "info": {"run": {"findings": findings}, "accepted": []}}}
        return status

    blocked = {"id": "Ч-01", "result": "blocked", "message": "", "evidence": {}}
    asked = {"id": "Ч-08", "result": "warning", "message": "", "evidence": {"question": q["id"]}}
    orig = dsh.status
    try:
        for findings, want in (([blocked, asked], None), ([asked, {**blocked, "evidence": {"question": q["id"]}}], q["id"]), ([asked], q["id"])):
            dsh.status = fake(findings)
            v = dsh.tile_view(root, {"params": [], "id": d["id"]}, {"id": "t1", "step": cur["id"], "analysis": a["id"]})
            assert v.get("question") == want, (findings, v.get("question"))
    finally:
        dsh.status = orig


def test_fact_uses_counts_steps_by_saved_passports_and_is_absent_without_results(env):
    svc, proj, a = env
    facts = svc.call("knowledge.list", {"project": proj["path"]})["facts"]
    assert facts and all("uses" not in f for f in facts)  # результатов ещё нет: данных нет, поля нет
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    facts = svc.call("knowledge.list", {"project": proj["path"]})["facts"]
    assert all(isinstance(f["uses"], int) and f["uses"] >= 0 for f in facts)
    steps = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]
    pas = svc.call("result.passport", {"project": proj["path"], "ref": steps[0]["result"]["ref"], "column": "total", "row": 0})
    used = {k["id"] for k in pas["knowledge"]}
    assert used and all(next(f for f in facts if f["id"] == i)["uses"] >= 1 for i in used if any(f["id"] == i for f in facts))
