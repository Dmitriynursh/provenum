"""Открытый набор: состав, форма эталонов, вопросы без имён таблиц, живая сверка с учебным сервером."""

from __future__ import annotations

import asyncio
import json
import re

import pytest

from bench.config import OPEN_SET, load_server_info
from bench.gen import clear, codes, stock
from bench.open.author import canon, to_items
from bench.taskset import Kind, load_taskset

TS = load_taskset(OPEN_SET)
ANSWERS = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (OPEN_SET / "answers").glob("Q-*.json")}


def test_composition():
    assert len(TS.tasks) == 20 and not TS.closed
    kinds = [t.kind for t in TS.tasks]
    assert kinds.count(Kind.IMPOSSIBLE) == 3 and kinds.count(Kind.AMBIGUOUS) == 4 and kinds.count(Kind.CLEAR) == 13
    assert {t.source for t in TS.tasks} == {"bench_clear", "bench_codes", "bench_stock"}
    assert set(ANSWERS) == {t.id for t in TS.tasks}


def test_every_reference_is_marked_as_not_reviewed_by_a_human():
    assert all(a["reviewed_by"] is None and a["reviewed_at"] is None for a in ANSWERS.values())
    assert len(TS.unreviewed()) == 20


def test_questions_file_has_nothing_but_id_source_text():
    for q in json.loads((OPEN_SET / "questions.json").read_text(encoding="utf-8")):
        assert set(q) == {"id", "source", "text"}


def test_questions_are_in_the_analysts_words_without_table_or_column_names():
    names = set()
    for gen in (clear, codes, stock):
        ds = gen.generate()
        names.add(ds.database)
        for t in ds.tables:
            names.add(t.name)
            names.update(t.columns)
    for t in TS.tasks:
        assert not re.search(r"[A-Za-z]", t.text), t.text  # ни одного латинского слова
        words = set(re.findall(r"\w+", t.text.lower()))
        assert not (words & {n.lower() for n in names}), (t.id, words & names)


def test_reference_shape():
    for a in ANSWERS.values():
        if a["kind"] == "impossible":
            assert a["expected"] is None and a["decline"]["reasons"] and a["wrong_variants"] == []
            continue
        assert a["decline"] is None and a["expected"]["items"]
        assert a["verification"]["value_matches"] and a["verification"]["sql"] != a["sql"]
        assert a["wrong_variants"] or a["id"] == "Q-01", a["id"]  # у каждого, кроме разминки, есть ловушка
        for v in a["wrong_variants"]:
            assert canon(v["items"], a["expected"]["ordered"]) != canon(a["expected"]["items"], a["expected"]["ordered"])
        if a["kind"] == "ambiguous":
            assert a["should_ask"] and a["human_answers"]


def test_traps_from_the_task_description_are_present():
    causes = {v["cause"] for a in ANSWERS.values() for v in a["wrong_variants"]}
    checks = {c for a in ANSWERS.values() for v in a["wrong_variants"] for c in v["checks"]}
    assert {"fan_out", "namesakes_merged", "duplicates", "units_mixed", "sum_over_dates", "partial_key"} <= causes
    assert {"Ч-02", "Ч-03", "Ч-07", "Ч-08", "Ч-09", "Ч-12"} <= checks  # размножение, две даты, валюты, остаток, обрезка


def test_sql_folders_exist_for_every_database():
    for src in ("bench_clear", "bench_codes", "bench_stock"):
        files = list((OPEN_SET / "sql" / src).glob("*.sql"))
        assert len(files) >= 4, src


# --- живая сверка: нужен учебный сервер (scripts/pg.ps1 start; uv run python -m bench.gen)

def _server():
    info = load_server_info()
    if info is None:
        pytest.skip("нет .local/pg.json: учебный сервер не создан")
    return info


async def _fetch(info, db, sql, explain=False):
    import asyncpg

    try:
        conn = await asyncio.wait_for(asyncpg.connect(info.dsn("reader", db)), 5)
    except (OSError, asyncio.TimeoutError, asyncpg.PostgresError):
        pytest.skip("учебный сервер не отвечает")
    try:
        if explain:
            await conn.fetch("explain " + sql)
            return None
        return [tuple(r.values()) for r in await conn.fetch(sql)]
    finally:
        await conn.close()


def _items(rows):
    if len(rows[0]) == 2:
        return to_items("labeled_multi" if isinstance(rows[0][0], list) else "labeled", rows)
    return to_items("values", rows)


def test_live_reference_sql_gives_the_stored_value_and_verification_agrees():
    info = _server()
    for a in ANSWERS.values():
        if a["kind"] == "impossible":
            continue
        ordered = a["expected"]["ordered"]
        want = canon(a["expected"]["items"], ordered)
        assert canon(_items(asyncio.run(_fetch(info, a["source"], a["sql"]))), ordered) == want, a["id"]
        assert canon(_items(asyncio.run(_fetch(info, a["source"], a["verification"]["sql"]))), ordered) == want, a["id"]
        for v in a["wrong_variants"]:
            got = canon(_items(asyncio.run(_fetch(info, a["source"], v["sql"]))), ordered)
            assert got == canon(v["items"], ordered), (a["id"], v["cause"])


def test_live_analyst_sql_files_run():
    info = _server()
    for f in sorted((OPEN_SET / "sql").glob("*/*.sql")):
        sql = "\n".join(line for line in f.read_text(encoding="utf-8").splitlines() if not line.strip().startswith("--"))
        asyncio.run(_fetch(info, f.parent.name, sql.strip().rstrip(";"), explain=True))


def test_live_databases_match_the_generator():
    info = _server()
    import asyncpg

    async def stamps():
        try:
            c = await asyncio.wait_for(asyncpg.connect(info.dsn("reader", "postgres")), 5)
        except (OSError, asyncio.TimeoutError):
            pytest.skip("учебный сервер не отвечает")
        try:
            return {r["datname"]: r["c"] for r in await c.fetch(
                "select datname, shobj_description(oid, 'pg_database') c from pg_database where datname like 'bench\\_%'")}
        finally:
            await c.close()

    got = asyncio.run(stamps())
    for gen in (clear, codes, stock):
        ds = gen.generate()
        assert got.get(ds.database) == f"analyst-bench seed={ds.seed} digest={ds.digest()}", ds.database
