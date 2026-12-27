"""0.3.0: выбор данных. Права из каталога, список таблиц, первые строки, избранное, текст для администратора."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

import asyncpg
import pytest
import yaml
from pg_support import drop_rights_db, make_rights_db, pg_info, sql_as_admin
from svc_client import RpcFailure, Service


@pytest.fixture(scope="module")
def rights():
    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    db, role, password = make_rights_db(info, uuid.uuid4().hex[:8])
    yield info, db, role, password
    drop_rights_db(info, db, role)


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


def pg_of(info, db, role):
    return {"host": info["host"], "port": int(info["port"]), "database": db, "user": role, "ssl": "disable"}


def connect(svc, tmp_path, rights, tables=None):
    info, db, role, password = rights
    proj = svc.op("project.create", {"name": "Права", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    src = svc.op("source.connect", {"project": proj["path"], "name": "lead", "pg": pg_of(info, db, role), "password": password,
                                    "tables": tables or [], "trustExtensions": [], "acceptWarnings": True})
    return proj["path"], src


def cards(svc, proj, **extra):
    got = svc.call("table.list", {"project": proj, **extra})
    return {t["name"]: t for t in got["tables"]}, got


def test_catalog_access_in_connect_report_list_and_source(svc, tmp_path, rights):
    info, db, role, password = rights
    rep = svc.call("source.test", {"pg": pg_of(info, db, role), "password": password})
    acc = {t["name"]: t["access"] for t in rep["tables"]}
    assert acc == {"public.orders": True, "public.nogo": False, "public.partial": True, "closed.t_hidden": False, "opened.t_new": False}
    proj, src = connect(svc, tmp_path, rights)
    assert src["favorites"] == [] and src["access"] is None  # каталог ещё не читали
    by, got = cards(svc, proj)
    assert got["problems"] == []
    assert {n: t["access"] for n, t in by.items()} == acc
    assert by["public.orders"]["columns"] == 5 and by["public.orders"]["learned"] == "no" and by["public.orders"]["selected"] is True
    assert by["public.orders"]["rows"] is None or by["public.orders"]["rows"] >= 0
    shown = next(s for s in svc.call("project.open", {"path": proj})["sources"] if s["id"] == "lead")
    assert shown["access"] == {"readable": 2, "total": 5}
    tabs = {t["name"]: t["access"] for t in svc.call("source.tables", {"project": proj, "source": "lead"})}
    assert tabs == acc


def test_partial_selection_and_search(svc, tmp_path, rights):
    proj, _ = connect(svc, tmp_path, rights, tables=["public.orders"])
    by, _ = cards(svc, proj)
    assert by["public.orders"]["selected"] is True
    assert all(by[n]["selected"] is False for n in by if n != "public.orders")  # невыбранные при подключении отдаются
    assert len(by) == 5
    by, _ = cards(svc, proj, search="region")  # по колонке
    assert list(by) == ["public.orders"] and by["public.orders"]["match"] == ["region"]
    by, _ = cards(svc, proj, search="ORDERS amount")  # несколько слов
    assert list(by) == ["public.orders"]
    by, _ = cards(svc, proj, search="добыча")  # по описанию колонки
    assert set(by) == {"public.nogo"} and by["public.nogo"]["match"] == ["secret"] and by["public.nogo"]["access"] is False
    by, _ = cards(svc, proj, search="нет такого слова")
    assert by == {}


def test_favorites_stored_checked_and_sorted_first(svc, tmp_path, rights):
    proj, _ = connect(svc, tmp_path, rights)
    for bad in ("orders", "a.b.c", "public.", ".x", "*", "x.", "\tx.y "):
        with pytest.raises(RpcFailure) as e:
            svc.op("source.update", {"project": proj, "source": "lead", "favorites": [bad]})
        assert e.value.code == "bad_request", bad
    s = svc.op("source.update", {"project": proj, "source": "lead", "favorites": ["public.partial", "opened.*", "public.partial"]})
    assert s["favorites"] == ["public.partial", "opened.*"]
    doc = yaml.safe_load((Path(proj) / "project.yaml").read_text(encoding="utf-8"))
    assert doc["sources"][0]["favorites"] == ["public.partial", "opened.*"]
    got = svc.call("table.list", {"project": proj})["tables"]
    assert [t["name"] for t in got[:2]] == ["opened.t_new", "public.partial"]  # избранное первым
    svc.call("project.close", {"path": proj}) if False else None
    assert svc.call("project.open", {"path": proj})["sources"][0]["favorites"] == ["public.partial", "opened.*"]


def test_old_project_without_favorites_opens(svc, tmp_path, rights):
    proj, _ = connect(svc, tmp_path, rights)
    p = Path(proj) / "project.yaml"
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    doc["sources"][0].pop("favorites", None)
    p.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    got = svc.call("project.open", {"path": proj})
    assert got["sources"][0]["favorites"] == [] and got["sources"][0]["access"] is None


def test_rows_limit_hidden_partial_columns_and_no_side_effects(svc, tmp_path, rights):
    proj, _ = connect(svc, tmp_path, rights)
    svc.op("source.update", {"project": proj, "source": "lead", "hidden": ["public.orders.region"]})
    before = sorted(str(f.relative_to(proj)) for f in Path(proj).rglob("*") if f.is_file() and ".local" + "\\" not in str(f) and "\\.local\\results" not in str(f))
    for bad in (0, 201, -1):
        with pytest.raises(RpcFailure) as e:
            svc.call("table.rows", {"project": proj, "source": "lead", "table": "public.orders", "limit": bad})
        assert e.value.code == "bad_request"
    got = svc.call("table.rows", {"project": proj, "source": "lead", "table": "public.orders", "limit": 100})
    assert [c["name"] for c in got["columns"]] == ["order_id", "order_date", "amount", "qty", "region"]
    assert {c["name"]: c["hidden"] for c in got["columns"]} == {"order_id": False, "order_date": False, "amount": False, "qty": False, "region": True}
    assert len(got["rows"]) == 100 and got["more"] is True
    assert [c["type"] for c in got["columns"]][:3] == ["integer", "date", "decimal"]
    small = svc.call("table.rows", {"project": proj, "source": "lead", "table": "public.orders", "limit": 5})
    assert len(small["rows"]) == 5 and small["more"] is True
    part = svc.call("table.rows", {"project": proj, "source": "lead", "table": "public.partial", "limit": 2})
    assert [c["name"] for c in part["columns"]] == ["a", "b"]  # колонку без права не просим
    assert part["rows"] == [[1, 2], [4, 5]] and part["more"] is True
    after = sorted(str(f.relative_to(proj)) for f in Path(proj).rglob("*") if f.is_file() and ".local" + "\\" not in str(f) and "\\.local\\results" not in str(f))
    assert before == after  # ничего не изучено, анализов и знаний нет
    assert not (Path(proj) / "knowledge").exists() or not any((Path(proj) / "knowledge").rglob("*.json"))
    assert svc.call("project.open", {"path": proj})["analyses"] == []


def test_rows_of_table_without_right_fails_at_once_naming_it(svc, tmp_path, rights):
    info, db, role, password = rights
    proj, _ = connect(svc, tmp_path, rights)
    svc.call("table.list", {"project": proj})
    with pytest.raises(RpcFailure) as e:
        svc.call("table.rows", {"project": proj, "source": "lead", "table": "public.nogo", "limit": 10})
    assert e.value.code == "no_access" and "public.nogo" in e.value.data["message"] and e.value.data["hint"]
    with pytest.raises(RpcFailure) as e:
        svc.call("table.rows", {"project": proj, "source": "lead", "table": "closed.t_hidden", "limit": 10})  # SELECT есть, USAGE на схему нет
    assert e.value.code == "no_access"
    with pytest.raises(RpcFailure) as e:
        svc.call("table.rows", {"project": proj, "source": "lead", "table": "public.nothing", "limit": 10})
    assert e.value.code == "not_found"


def test_rows_injection_names_are_quoted(svc, tmp_path, rights):
    proj, _ = connect(svc, tmp_path, rights)
    with pytest.raises(RpcFailure) as e:
        svc.call("table.rows", {"project": proj, "source": "lead", "table": 'public.orders"; drop table public.orders; --', "limit": 5})
    assert e.value.code == "not_found"
    from analyst.service.table_svc import select_sql

    sql = select_sql('we"ird', 'ta"ble', ['c"1', "c 2"], 5, "postgres")
    assert sql == 'SELECT "c""1", "c 2" FROM "we""ird"."ta""ble" LIMIT 5'


def test_grant_text(svc, tmp_path, rights):
    info, db, role, password = rights
    proj, _ = connect(svc, tmp_path, rights)
    g = svc.call("source.grant", {"project": proj, "source": "lead"})
    assert g["schemas"] == ["closed", "opened", "public"]  # где есть таблицы без права
    assert f'GRANT USAGE ON SCHEMA "closed", "opened", "public" TO "{role}";' in g["sql"]
    assert f'GRANT SELECT ON ALL TABLES IN SCHEMA "closed", "opened", "public" TO "{role}";' in g["sql"]
    words = {w.upper() for line in g["sql"].splitlines() if not line.startswith("--") for w in line.split()}
    assert not words & {"INSERT", "UPDATE", "DELETE", "ALL PRIVILEGES", "CREATE", "OWNER", "SUPERUSER", "TRUNCATE"}
    one = svc.call("source.grant", {"project": proj, "source": "lead", "schemas": ["opened"]})
    assert one["schemas"] == ["opened"] and '"opened"' in one["sql"] and '"public"' not in one["sql"]
    with pytest.raises(RpcFailure) as e:
        svc.call("source.grant", {"project": proj, "source": "lead", "schemas": ["nope"]})
    assert e.value.code == "not_found"


def test_grant_text_quotes_identifiers():
    from analyst.service.table_svc import grant_text

    sql = grant_text('ro"le; drop', ['sch"ema', "my schema"])
    assert 'TO "ro""le; drop";' in sql and '"sch""ema", "my schema"' in sql
    assert sql.count("GRANT") == 2


def reads(info, db) -> dict[str, int]:
    import asyncio

    time.sleep(1.2)  # счётчики сервера обновляются с задержкой

    async def go():
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=info["admin"]["user"], password=info["admin"]["password"], database=db)
        try:
            rows = await c.fetch("select relname, coalesce(seq_scan, 0) + coalesce(idx_scan, 0) as n from pg_stat_user_tables")
            return {r["relname"]: r["n"] for r in rows}
        finally:
            await c.close()

    return asyncio.run(go())


def test_learning_skips_tables_without_right_and_sees_new_grants(svc, tmp_path, rights):
    info, db, role, password = rights
    proj, _ = connect(svc, tmp_path, rights)
    by, _ = cards(svc, proj)
    assert by["opened.t_new"]["access"] is False
    base = reads(info, db)
    job = svc.op("knowledge.scan", {"project": proj, "source": "lead", "tables": ["opened.t_new"]})["job"]
    done = svc.job(job, 120)
    assert done["error"]["code"] == "no_access" and "opened.t_new" in done["error"]["message"]  # сразу, с названием
    job = svc.op("knowledge.prepare", {"project": proj, "source": "lead", "sql": "select * from opened.t_new"})["job"]
    assert "error" not in svc.job(job, 120)  # подготовка запроса сбоем не заканчивается: находка скажет причину
    assert reads(info, db).get("t_new", 0) == base.get("t_new", 0)  # к таблице не обращались
    # право выдали после чтения каталога
    sql_as_admin(info, db, f'grant select on opened.t_new to "{role}"')
    try:
        by, _ = cards(svc, proj)
        assert by["opened.t_new"]["access"] is False  # каталог в памяти
        by, _ = cards(svc, proj, refresh=True)
        assert by["opened.t_new"]["access"] is True
        shown = next(s for s in svc.call("project.open", {"path": proj})["sources"] if s["id"] == "lead")
        assert shown["access"] == {"readable": 3, "total": 5}
        # кнопка изучения тоже видит новое, даже если каталог в памяти старый
        sql_as_admin(info, db, f'revoke select on opened.t_new from "{role}"')
        cards(svc, proj, refresh=True)
        sql_as_admin(info, db, f'grant select on opened.t_new to "{role}"')
        job = svc.op("knowledge.scan", {"project": proj, "source": "lead", "tables": ["opened.t_new"]})["job"]
        assert "error" not in svc.job(job, 180)
        assert svc.call("table.list", {"project": proj, "search": "t_new"})["tables"][0]["learned"] in ("yes", "partial")
    finally:
        sql_as_admin(info, db, f'revoke select on opened.t_new from "{role}"')


def test_query_without_right_names_the_table(svc, tmp_path, rights):
    proj, _ = connect(svc, tmp_path, rights)
    a = svc.op("analysis.create", {"project": proj, "title": "Проба"})
    svc.op("step.save", {"project": proj, "analysis": a["id"], "step": {"kind": "sql", "title": "Нет права", "source": "lead", "sql": "select count(*) as n from public.nogo"}})
    st = svc.call("analysis.get", {"project": proj, "analysis": a["id"]})["steps"][0]
    job = svc.op("step.run", {"project": proj, "analysis": a["id"], "step": st["id"]})
    done = svc.wait_event(lambda e: e["type"] == "job.done" and e["job"] == job["job"], 120) if "job" in job else None
    got = svc.call("analysis.get", {"project": proj, "analysis": a["id"]})["steps"][0]
    err = (got.get("result") or {}).get("error") or got.get("error") or (done or {}).get("error")
    assert err and err["code"] == "no_access" and "public.nogo" in err["message"], got
    src = next(s for s in svc.call("project.open", {"path": proj})["sources"] if s["id"] == "lead")
    assert src["status"] == "ready"  # одна таблица без права источник «недоступным» не делает


def test_list_of_thousands_of_tables_comes_from_memory_fast(tmp_path):
    """3000 таблиц по 30 колонок: список строится из каталога в памяти, без обращения к источнику."""
    from analyst.knowledge.schema import ColumnSchema, TableSchema
    from analyst.service import table_svc

    cat = {}
    for i in range(3000):
        t = TableSchema(f"s{i % 20}.table_{i}", "r", f"описание {i}", i, [ColumnSchema(f"col_{j}", "integer", True, "", j) for j in range(30)])
        t.readable = i % 7 != 0
        cat[t.name] = t
    entry = {"id": "x", "favorites": ["s3.*"], "tables": []}
    t0 = time.perf_counter()
    out = table_svc.cards_of(cat, entry, {}, tmp_path, [])
    found = table_svc.cards_of(cat, entry, {}, tmp_path, ["col_17"])
    spent = time.perf_counter() - t0
    assert len(out) == 3000 and len(found) == 3000 and spent < 1.0, spent
    assert {t["name"].split(".")[0] for t in out[:150]} == {"s3"}  # избранная схема стоит первой
    assert sum(1 for t in out if not t["access"]) == len([i for i in range(3000) if i % 7 == 0])
    assert found[0]["match"] == ["col_17"]


def test_files_are_one_source_local_with_rows_and_favorites(svc, tmp_path):
    from test_service_files import spec, write_csv

    proj = svc.op("project.create", {"name": "Файлы", "parent": str(tmp_path / "docs"), "timezone": "UTC"})["path"]
    srcs = []
    for name, col in (("Первый", "a"), ("Второй", "b")):
        f = write_csv(tmp_path / f"{col}.csv", ["1;x;5", "2;y;6"], f"id;{col};amount")
        insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
        srcs.append(svc.op("file.import", {"project": proj, **spec(insp, name, {i["id"]: "thousands" for i in insp["issues"] if i["required"]})}, timeout=300))
    cards = svc.call("table.list", {"project": proj})["tables"]
    assert len(cards) == 2 and {c["source"] for c in cards} == {"local"} and all(c["access"] for c in cards)
    assert len(svc.call("table.list", {"project": proj, "source": "local"})["tables"]) == 2
    second = next(c for c in cards if c["comment"] == "Второй")["name"]
    got = svc.call("table.rows", {"project": proj, "source": "local", "table": second, "limit": 5})
    assert [c["name"] for c in got["columns"]] == ["id", "b", "amount"] and len(got["rows"]) == 2 and got["more"] is False
    same = svc.call("table.rows", {"project": proj, "source": srcs[1]["id"], "table": second, "limit": 5})
    assert same["rows"] == got["rows"]  # id файла — синоним
    # избранное файлов хранится у первого файлового источника, таблица может быть любого файла
    s = svc.op("source.update", {"project": proj, "source": srcs[0]["id"], "favorites": [second]})
    assert s["favorites"] == [second]
    cards = svc.call("table.list", {"project": proj})["tables"]
    assert cards[0]["name"] == second


def test_question_about_data_without_the_right_to_read_gets_an_answer(svc, tmp_path, rights):
    """Случай владельца целиком: роль видит каталог, но не читает таблицу. Ответ по описаниям, к закрытой таблице ни одного запроса."""
    import json

    from test_service_providers import Stub, configure

    proj, _ = connect(svc, tmp_path, rights)
    a = svc.op("analysis.create", {"project": proj, "title": "Добыча"})
    answer = json.dumps({"catalog_only": True, "blocks": [{"text": "Есть витрина public.nogo: добыча нефти в м3 по месторождениям. Права читать её нет."}],
                         "assumptions": [], "not_done": []}, ensure_ascii=False)
    call = lambda name, args: ("ok", "", 1000, [(name, args)])  # noqa: E731
    stub = Stub("anthropic", [call("source_search", {"query": "nogo"}), call("query_run", {"sql": "select count(*) as n from public.nogo"}), ("ok", answer, 1000, None)])
    try:
        configure(svc, "anthropic", stub.url)
        turn = svc.op("agent.start", {"project": proj, "analysis": a["id"], "text": "Какие данные есть по добыче?", "mode": "ask", "attach": []})
        done = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == turn["id"] and e["turn"]["status"] not in ("running", "waiting"), 120)["turn"]
    finally:
        stub.close()
    assert done["status"] == "answered", done["reason"]
    assert done["answer"]["catalogOnly"] is True and "м3" in done["answer"]["text"] and done["usage"]["steps"] == 3


def test_account_of_a_connected_base_can_be_changed(svc, tmp_path, rights):
    """Другая роль той же базы: источник, его настройки и анализы остаются, права читаются заново; неудача ничего не меняет."""
    info, db, role, password = rights
    proj, _ = connect(svc, tmp_path, rights)
    svc.op("source.update", {"project": proj, "source": "lead", "favorites": ["public.orders"]})
    a = svc.op("analysis.create", {"project": proj, "title": "Остаётся"})
    assert cards(svc, proj)[0]["public.nogo"]["access"] is False
    path = Path(proj) / "project.yaml"
    before = path.read_text(encoding="utf-8") if path.is_file() else None
    adm = info["admin"]
    with pytest.raises(RpcFailure) as e:  # неверный пароль: остаётся прежняя запись
        svc.op("source.password", {"project": proj, "source": "lead", "user": adm["user"], "password": "не тот"})
    assert e.value.code == "pg_auth"
    with pytest.raises(RpcFailure) as e:  # запись умеет писать: сначала согласие человека
        svc.op("source.password", {"project": proj, "source": "lead", "user": adm["user"], "password": adm["password"]})
    assert e.value.code == "warnings_not_accepted"
    if before is not None:
        assert path.read_text(encoding="utf-8") == before
    assert cards(svc, proj)[0]["public.nogo"]["access"] is False
    src = svc.op("source.password", {"project": proj, "source": "lead", "user": adm["user"], "password": adm["password"], "acceptWarnings": True})
    assert src["pg"]["user"] == adm["user"] and src["favorites"] == ["public.orders"] and src["readOnly"] == "no"
    assert cards(svc, proj)[0]["public.nogo"]["access"] is True  # права прочитаны заново
    assert svc.call("table.rows", {"project": proj, "source": "lead", "table": "public.nogo", "limit": 5})["rows"]
    assert [x["id"] for x in svc.call("project.get", {"project": proj})["analyses"]] == [a["id"]]
    back = svc.op("source.password", {"project": proj, "source": "lead", "user": role, "password": password})
    assert back["pg"]["user"] == role and cards(svc, proj)[0]["public.nogo"]["access"] is False
