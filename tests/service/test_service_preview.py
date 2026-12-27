"""`source.preview`: текст отправки модели собран тем же кодом, что и ход агента; ничего не отправляется и не пишется в журнал."""

from __future__ import annotations

import asyncio
import json
import uuid

import asyncpg
import pytest
from pg_support import all_tables, pg_cfg, pg_info
from svc_client import Service
from test_service_providers import SEARCH, Stub, ask, configure

SCHEMA = """
create table visits (id int primary key, shop text, email text, qty int);
insert into visits select g, 'Магазин-' || (g % 3), 'user' || g || '@secret-mail.test', g % 5 from generate_series(1, 90) g;
create table tiny (id int primary key, kind text);
insert into tiny values (1, 'редкий'), (2, 'частый'), (3, 'частый'), (4, 'частый'), (5, 'частый'), (6, 'частый'), (7, 'частый'), (8, 'частый'), (9, 'частый'), (10, 'частый');
"""


@pytest.fixture(scope="module")
def scratch_db():
    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    name = "prv_prev_" + uuid.uuid4().hex[:8]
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
    proj = svc.op("project.create", {"name": "Отправка", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
    src = svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info, database=name), "password": info["reader"]["password"],
                                    "tables": [], "trustExtensions": [], "acceptWarnings": True})
    svc.job(svc.op("knowledge.scan", {"project": proj["path"], "source": src["id"], "tables": all_tables(svc, proj["path"], src["id"])})["job"], 300)
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Вопросы"})
    yield svc, proj, src, a
    svc.close()


def system_of(request: dict, provider: str) -> str:
    body = json.loads(request["body"])
    if provider == "anthropic":
        s = body["system"]
        return s if isinstance(s, str) else "".join(b.get("text", "") for b in s)
    return next(m["content"] for m in body["messages"] if m["role"] == "system")


@pytest.mark.parametrize("provider", ["anthropic", "openai_compat"])
def test_preview_schema_equals_the_text_that_goes_to_the_model_in_a_turn(env, provider):
    svc, proj, src, a = env
    prev = svc.call("source.preview", {"project": proj["path"], "source": src["id"], "level": 2})
    stub = Stub(provider, [SEARCH])
    try:
        configure(svc, provider, stub.url)
        ask(svc, proj, a)
        sent = system_of(stub.requests[0], provider)
    finally:
        stub.close()
    assert prev["schema"] and prev["schema"] in sent  # ровно тот же текст, без пересказа
    assert "visits" in prev["schema"] and "email" in prev["schema"]
    assert svc.call("journal.list", {"project": proj["path"], "offset": 0, "limit": 20})["turns"][0]["status"]  # журнал хода есть, а предпросмотр в него не писал


def test_preview_sends_nothing_writes_nothing_and_needs_no_model(env):
    svc, proj, src, a = env
    before = svc.call("journal.list", {"project": proj["path"], "offset": 0, "limit": 50})
    assert svc.call("model.status")["configured"] is False
    prev = svc.call("source.preview", {"project": proj["path"], "source": src["id"], "level": 2})
    assert svc.call("journal.list", {"project": proj["path"], "offset": 0, "limit": 50}) == before
    assert prev["result"] is not None and "Магазин-" in prev["result"]


def test_preview_level_one_has_no_result_and_hidden_columns_never_appear_in_it(env):
    svc, proj, src, a = env
    one = svc.call("source.preview", {"project": proj["path"], "source": src["id"], "level": 1})
    assert one["result"] is None and "visits" in one["schema"]
    hidden = svc.call("source.preview", {"project": proj["path"], "source": src["id"], "level": 2, "hidden": ["public.visits.shop", "public.tiny.kind"]})
    assert "Магазин-" not in (hidden["result"] or "") and "secret-mail" not in (hidden["result"] or "") and "частый" not in (hidden["result"] or "")
    saved = svc.call("project.get", {"project": proj["path"]})["sources"][0]
    assert saved["hidden"] == []  # скрытые колонки предпросмотра не сохранены

