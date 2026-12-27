"""`knowledge.effect`: одна и та же величина при каждом варианте ответа, посчитанная по данным; нельзя честно — null."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import asyncpg
import pytest
from pg_support import all_tables, pg_cfg, pg_info
from svc_client import Service

SCHEMA = """
create table orders (id int primary key, order_date date not null, ship_date date not null, amount numeric(12,2) not null);
insert into orders select g, date '2024-01-01' + (g * 3 % 330), date '2024-01-01' + (g * 3 % 330) + (g % 9), 10 + g % 13 from generate_series(1, 700) g;
create table visits (visit_id int, day date, shop text, qty int);
insert into visits select g, date '2024-03-01' + (g % 30), 'S' || (g % 5), g % 7 from generate_series(1, 400) g;
insert into visits select * from visits where visit_id <= 50;
"""


@pytest.fixture(scope="module")
def scratch_db():
    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    name = "prv_eff_" + uuid.uuid4().hex[:8]
    adm = info["admin"]

    async def admin(database: str, *sql: str) -> None:
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database=database)
        try:
            for q in sql:
                await c.execute(q)
        finally:
            await c.close()

    async def direct(sql: str):
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=adm["user"], password=adm["password"], database=name)
        try:
            return await c.fetch(sql)
        finally:
            await c.close()

    asyncio.run(admin("postgres", f'create database "{name}"'))
    asyncio.run(admin(name, SCHEMA, f'grant select on all tables in schema public to "{info["reader"]["user"]}"'))
    yield info, name, lambda sql: asyncio.run(direct(sql))
    asyncio.run(admin("postgres", f'drop database if exists "{name}" with (force)'))


@pytest.fixture
def env(scratch_db, tmp_path):
    info, name, direct = scratch_db
    svc = Service(tmp_path)
    proj = svc.op("project.create", {"name": "Эффект", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    src = svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info, database=name), "password": info["reader"]["password"],
                                    "tables": [], "trustExtensions": [], "acceptWarnings": True})
    svc.job(svc.op("knowledge.scan", {"project": proj["path"], "source": src["id"], "tables": all_tables(svc, proj["path"], src["id"])})["job"], 300)
    yield svc, proj, src, direct
    svc.close()


def question(svc, proj, option):
    return next(q for q in svc.call("knowledge.list", {"project": proj["path"]})["questions"] if any(o["id"] == option for o in q["options"]))


def test_main_date_effect_is_the_same_quantity_by_common_months_for_every_option(env):
    svc, proj, src, direct = env
    q = question(svc, proj, "date:ship_date")
    eff = svc.call("knowledge.effect", {"project": proj["path"], "question": q["id"]})["effect"]
    assert eff is not None and {o["id"] for o in eff["options"]} == {"date:order_date", "date:ship_date"}  # «другое» не входит
    labels = [[p["label"] for p in o["points"]] for o in eff["options"]]
    assert labels[0] == labels[1] and 1 <= len(labels[0]) <= 12 and labels[0] == sorted(labels[0])  # одни и те же месяцы в одном порядке
    assert "amount" in eff["measure"] or "строк" in eff["measure"]
    for o in eff["options"]:  # числа сверены прямым запросом к базе
        col = o["id"].split(":")[1]
        rows = direct(f"select to_char(date_trunc('month', {col}), 'YYYY-MM') m, count(*) n, sum(amount) s from orders group by 1")
        by = {r["m"]: r for r in rows}
        for p in o["points"]:
            r = by[p["label"]]
            assert Decimal(p["value"].replace(" ", "").replace("\u00a0", "").replace(",", ".")) in (Decimal(r["n"]), r["s"]), (p, dict(r))
    assert svc.call("knowledge.effect", {"project": proj["path"], "question": q["id"]})["effect"] == eff  # повтор без изменений, из памяти


def test_duplicate_rows_effect_has_total_with_and_without_repeats(env):
    svc, proj, src, direct = env
    q = question(svc, proj, "dedupe")
    eff = svc.call("knowledge.effect", {"project": proj["path"], "question": q["id"]})["effect"]
    by = {o["id"]: o for o in eff["options"]}
    assert set(by) == {"dedupe", "keep"} and by["dedupe"]["points"] == [] and by["keep"]["points"] == []
    rows = direct("select count(*) n, (select count(*) from (select distinct * from visits) d) dn from visits")[0]
    digits = lambda s: int("".join(ch for ch in s if ch.isdigit()))  # noqa: E731
    if "строк" in eff["measure"]:
        assert digits(by["keep"]["total"]) == rows["n"] and digits(by["dedupe"]["total"]) == rows["dn"] and rows["n"] > rows["dn"]
    else:
        sums = direct("select sum(qty) a, (select sum(qty) from (select distinct * from visits) d) b from visits")[0]
        assert digits(by["keep"]["total"]) == sums["a"] and digits(by["dedupe"]["total"]) == sums["b"]


def test_effect_is_null_for_questions_that_cannot_be_counted_and_unknown_questions_fail(env):
    from svc_client import RpcFailure

    svc, proj, src, direct = env
    kinds = [q for q in svc.call("knowledge.list", {"project": proj["path"]})["questions"] if not any(o["id"] in ("dedupe", "date:ship_date") for o in q["options"])]
    for q in kinds:
        assert svc.call("knowledge.effect", {"project": proj["path"], "question": q["id"]})["effect"] is None
    with pytest.raises(RpcFailure) as e:
        svc.call("knowledge.effect", {"project": proj["path"], "question": "q-нет-такого"})
    assert e.value.code == "not_found"


def test_hidden_columns_are_not_revealed_by_the_effect(env):
    svc, proj, src, direct = env
    q = question(svc, proj, "date:ship_date")
    svc.op("source.update", {"project": proj["path"], "source": src["id"], "hidden": ["public.orders.ship_date"]})
    assert svc.call("knowledge.effect", {"project": proj["path"], "question": q["id"]})["effect"] is None  # скрытая дата по месяцам не раскрывается
    d = question(svc, proj, "dedupe")
    svc.op("source.update", {"project": proj["path"], "source": src["id"], "hidden": ["public.visits.qty"]})
    eff = svc.call("knowledge.effect", {"project": proj["path"], "question": d["id"]})["effect"]
    assert eff is not None and "qty" not in eff["measure"]  # скрытая мера не суммируется: считаются строки
