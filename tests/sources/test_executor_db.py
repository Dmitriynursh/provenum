from __future__ import annotations

import asyncio
import time
from datetime import date
from decimal import Decimal

import asyncpg
import pytest
import pyarrow.parquet as pq

from analyst.contracts import AnalystError, Author, DateRange, ErrorCode, Limits, Query
from analyst.guard import SqlGuard
from analyst.sources import Reason, SourceError

pytestmark = pytest.mark.anyio


def Q(sql: str, author: Author = Author.AGENT, **params) -> Query:
    return Query(sql=sql, source="s", author=author, params=params)


async def test_basic_run_and_read(make_executor) -> None:
    ex = make_executor()
    r = await ex.run(Q("select region, sum(amount) as total from sales group by region order by region"), Limits())
    assert r.ref == "r-0001" and r.rows == 3 and not r.truncated
    assert [c.name for c in r.columns] == ["region", "total"]
    rows = await ex.read(r.ref)
    assert rows[0]["region"] == "east" and rows[1]["total"] == Decimal("400.40")
    assert r.path.is_file() and r.fingerprint
    r2 = await ex.run(Q("select 1 as x"), Limits())
    assert r2.ref == "r-0002"
    assert await ex.read(r.ref, offset=1, limit=1) == [rows[1]]


async def test_numeric_reaches_parquet_without_loss(make_executor) -> None:
    ex = make_executor()
    r = await ex.run(Q("select n, amount from sales order by id"), Limits())
    t = pq.read_table(r.path)
    n = t.column("n").to_pylist()
    assert n[0] == Decimal("123456789012345678.123456")
    assert n[1] == Decimal("0.1") and n[2] is None and n[3] == Decimal("1.5")
    assert t.column("amount").to_pylist()[0] == Decimal("100.10")
    assert str(t.schema.field("n").type).startswith("decimal128")
    assert str(t.column("amount").to_pylist()[0]) == "100.10"  # хвостовой ноль не потерян


async def test_types_roundtrip(make_executor) -> None:
    ex = make_executor()
    r = await ex.run(
        Q("select d, ts, true as b, '{\"a\":1}'::jsonb as j, array[1,2,null]::int4[] as a, '\\xdead'::bytea as by, "
          "interval '1 day' as iv, 1::int2 as s, 1.5::float8 as f from sales where id = 1"),
        Limits(),
    )
    row = (await ex.read(r.ref))[0]
    assert row["d"] == date(2024, 1, 5) and row["b"] is True and row["a"] == [1, 2, None]
    assert row["ts"].year == 2024 and row["ts"].utcoffset().total_seconds() == 0
    assert row["j"] == '{"a": 1}' and row["by"] == b"\xde\xad" and row["f"] == 1.5


async def test_quote_in_parameter_does_not_break_query(make_executor) -> None:
    ex = make_executor()
    evil = "x'; drop table sales; --"
    r = await ex.run(Q("select count(*) as c from sales where note = {{note}}", note=evil), Limits())
    assert (await ex.read(r.ref))[0]["c"] == 0
    r = await ex.run(Q("select count(*) as c from sales where note = {{note}}", note="it's; drop table sales; --"), Limits())
    assert (await ex.read(r.ref))[0]["c"] == 1
    r = await ex.run(Q("select count(*) as c from sales"), Limits())
    assert (await ex.read(r.ref))[0]["c"] == 4  # таблица цела


async def test_period_binding(make_executor) -> None:
    ex = make_executor()
    p = DateRange(date(2024, 1, 1), date(2024, 2, 1))
    r = await ex.run(Q("select count(*) c from sales where d >= {{period.start}} and d < {{period.end}}", period=p), Limits())
    assert (await ex.read(r.ref))[0]["c"] == 2


async def test_row_limit_truncates(make_executor) -> None:
    ex = make_executor()
    r = await ex.run(Q("select i from big order by i"), Limits(rows=100))
    assert r.rows == 100 and r.truncated
    r = await ex.run(Q("select i from big where i <= 100"), Limits(rows=100))
    assert r.rows == 100 and not r.truncated  # ровно предел — не обрезано
    r = await ex.run(Q("select i from big"), Limits(rows=1_000_000))
    assert r.rows == 5000 and not r.truncated


async def _active(pg: dict, db: str) -> int:
    a = pg["admin"]
    c = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database="postgres")
    try:
        return await c.fetchval(
            "select count(*) from pg_stat_activity where datname = $1 and application_name = 'analyst' and state = 'active' "
            "and query like '%generate_series%'",
            db,
        )
    finally:
        await c.close()


HEAVY = "select count(*) from generate_series(1, 100000000000) g"


async def test_cancel_reaches_server(make_executor, pg, db) -> None:
    ex = make_executor()
    task = asyncio.create_task(ex.run(Q(HEAVY), Limits(seconds=120)))
    for _ in range(50):
        await asyncio.sleep(0.1)
        if await _active(pg, db):
            break
    assert await _active(pg, db) == 1
    t0 = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    while await _active(pg, db) and time.monotonic() - t0 < 5:
        await asyncio.sleep(0.1)
    assert await _active(pg, db) == 0
    assert time.monotonic() - t0 < 5


async def test_timeout_stops_server_side(make_executor, pg, db) -> None:
    ex = make_executor()
    t0 = time.monotonic()
    with pytest.raises(AnalystError) as e:
        await ex.run(Q(HEAVY), Limits(seconds=1))
    assert e.value.code is ErrorCode.TIMEOUT and e.value.retryable
    await asyncio.sleep(0.5)
    assert await _active(pg, db) == 0
    assert time.monotonic() - t0 < 6


async def test_guard_denies_before_network(make_executor) -> None:
    ex = make_executor()
    for sql in ["delete from sales", "select 1; select 2", "select pg_sleep(1)", "set role x", "copy sales to stdout"]:
        with pytest.raises(AnalystError) as e:
            await ex.run(Q(sql), Limits())
        assert e.value.code is ErrorCode.DENIED
    assert (await ex.run(Q("select count(*) c from sales"), Limits())).rows == 1  # таблица цела


async def test_denied_needs_no_connection(tmp_path) -> None:
    from analyst.sources import PostgresConfig, PostgresExecutor

    ex = PostgresExecutor(PostgresConfig("127.0.0.1", 1, "x", "u", "p"), "s", tmp_path)
    with pytest.raises(AnalystError) as e:
        await ex.run(Q("drop table t"), Limits())
    assert e.value.code is ErrorCode.DENIED


async def test_unknown_function_needs_human(make_executor) -> None:
    ex = make_executor()
    with pytest.raises(AnalystError) as e:
        await ex.run(Q("select sneaky()"), Limits())
    assert e.value.code is ErrorCode.NEEDS_HUMAN


async def test_server_session_is_read_only_even_if_function_allowed(make_executor) -> None:
    ex = make_executor(guard=SqlGuard(extra_functions=["sneaky"]))
    with pytest.raises(AnalystError) as e:
        await ex.run(Q("select sneaky()"), Limits())
    assert e.value.code is ErrorCode.DENIED
    r = await ex.run(Q("select count(*) c from sales"), Limits())
    assert (await ex.read(r.ref))[0]["c"] == 4


async def test_function_inside_view_is_checked(make_executor) -> None:
    ex = make_executor()
    with pytest.raises(AnalystError) as e:
        await ex.run(Q("select * from v_sleepy"), Limits())
    assert e.value.code is ErrorCode.DENIED
    assert (await ex.run(Q("select * from v_plain"), Limits())).rows == 4


async def test_writer_account_agent_refused_user_allowed(make_executor) -> None:
    ex = make_executor("writer")
    acc = await ex.check_connection()
    assert acc.can_write and acc.reasons
    with pytest.raises(AnalystError) as e:
        await ex.run(Q("select 1"), Limits())
    assert e.value.code is ErrorCode.PERMISSION
    r = await ex.run(Q("select 1 as x", Author.USER), Limits())  # человеку можно, сеанс всё равно на чтение
    assert r.rows == 1


async def test_reader_account_has_no_write_access(make_executor) -> None:
    acc = await make_executor("reader").check_connection()
    assert not acc.can_write, acc.reasons


async def test_no_privilege_is_permission_error(make_executor, pg, db) -> None:
    # у учебных учётных записей есть pg_read_all_data, поэтому право на таблицу не отнять; отнимаем право на функцию
    a = pg["admin"]
    c = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=db)
    await c.execute("create function public.locked() returns int language sql as 'select 1'")
    await c.execute(f"revoke execute on function public.locked() from public, \"{pg['reader']['user']}\"")
    await c.close()
    ex = make_executor(guard=SqlGuard(extra_functions=["locked"]))
    with pytest.raises(AnalystError) as e:
        await ex.run(Q("select locked()"), Limits())
    assert e.value.code is ErrorCode.PERMISSION


async def test_sql_error_has_no_values(make_executor) -> None:
    ex = make_executor()
    with pytest.raises(AnalystError) as e:
        await ex.run(Q("select 'секретное_значение'::int"), Limits())
    assert e.value.code is ErrorCode.SQL and "секретное_значение" not in e.value.message


async def test_connection_errors_are_different(pg, db, tmp_path) -> None:
    from analyst.sources import PostgresConfig, PostgresExecutor

    async def reason(cfg) -> SourceError:
        with pytest.raises(SourceError) as e:
            await PostgresExecutor(cfg, "s", tmp_path).check_connection()
        return e.value

    r = pg["reader"]
    base = dict(host=pg["host"], port=pg["port"], database=db, user=r["user"], password=r["password"], ssl="disable")
    # неверный пароль
    bad_pw = await reason(PostgresConfig(**{**base, "password": "неверный"}))
    assert bad_pw.reason is Reason.AUTH and bad_pw.code is ErrorCode.CONNECTION
    # нет сети: закрытый порт
    no_net = await reason(PostgresConfig(**{**base, "port": 1, "connect_timeout": 3}))
    assert no_net.reason is Reason.NETWORK
    # нет прав на базу
    a = pg["admin"]
    c = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=db)
    await c.execute(f'revoke connect on database "{db}" from "{r["user"]}"')
    await c.close()
    no_priv = await reason(PostgresConfig(**base))
    assert no_priv.reason is Reason.PRIVILEGE and no_priv.code is ErrorCode.PERMISSION
    assert len({bad_pw.message, no_net.message, no_priv.message}) == 3


async def test_no_ssl_is_different(tmp_path) -> None:
    """Сервер, который на запрос шифрования отвечает «N» (не умеет)."""
    from analyst.sources import PostgresConfig, PostgresExecutor

    async def handle(reader, writer):
        await reader.read(8)
        writer.write(b"N")
        await writer.drain()
        writer.close()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    try:
        ex = PostgresExecutor(PostgresConfig("127.0.0.1", port, "x", "u", "p", ssl="require", connect_timeout=3), "s", tmp_path)
        with pytest.raises(SourceError) as e:
            await ex.check_connection()
        assert e.value.reason is Reason.SSL
    finally:
        srv.close()
        await srv.wait_closed()


async def test_concurrency_limit_two(make_executor, pg, db) -> None:
    ex = make_executor()
    tasks = [asyncio.create_task(ex.run(Q(HEAVY), Limits(seconds=120))) for _ in range(3)]
    await asyncio.sleep(2)
    assert await _active(pg, db) == 2  # третий ждёт очереди
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def test_read_rejects_bad_ref(make_executor) -> None:
    ex = make_executor()
    for ref in ["../x", "r-1", "r-0001/../../x", ""]:
        with pytest.raises(AnalystError):
            await ex.read(ref)


# --- замечания ведущего ---------------------------------------------------------------


async def _admin_exec(pg: dict, db: str, *sqls: str) -> None:
    a = pg["admin"]
    c = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=db)
    try:
        for s in sqls:
            await c.execute(s)
    finally:
        await c.close()


async def test_standard_conforming_strings_pinned(make_executor, pg, db) -> None:
    await _admin_exec(pg, db, f'alter database "{db}" set standard_conforming_strings = off')
    ex = make_executor()
    r = await ex.run(Q(r"select 'x\y' as s"), Limits())
    assert (await ex.read(r.ref))[0]["s"] == "x\\y"  # сервер читает строку так же, как защита
    evil = r"select 'a\'' , current_setting(chr(112)||chr(111)||chr(114)||chr(116)) --'"
    try:
        r = await ex.run(Q(evil), Limits())
    except AnalystError as e:  # отказ — тоже верный исход
        assert e.code in (ErrorCode.DENIED, ErrorCode.NEEDS_HUMAN, ErrorCode.SQL)
    else:  # прошло — значит, это одна строка, а не вызов функции: порт 5540 в ответе быть не должно
        assert "5540" not in str(await ex.read(r.ref))


async def test_session_settings_pinned(make_executor, pg, db) -> None:
    await _admin_exec(
        pg, db, f'alter database "{db}" set transform_null_equals = on', f'alter database "{db}" set datestyle = \'SQL, DMY\''
    )
    ex = make_executor()
    r = await ex.run(Q("select (null = null) is null as a, '03/04/2024'::date as d"), Limits())
    row = (await ex.read(r.ref))[0]
    assert row["d"] == date(2024, 3, 4)  # MDY закреплён
    assert row["a"] is True  # transform_null_equals выключен: null = null даёт null
    assert ex._search_path.startswith("pg_catalog")


async def test_user_function_named_like_allowed_needs_human(make_executor, pg, db) -> None:
    await _admin_exec(pg, db, "create function public.round(text) returns text language sql as $$ select $1 $$")
    ex = make_executor()
    with pytest.raises(AnalystError) as e:
        await ex.run(Q("select round(note) from sales"), Limits())
    assert e.value.code is ErrorCode.NEEDS_HUMAN
    with pytest.raises(AnalystError) as e:
        await ex.run(Q("select round(amount) from sales"), Limits())
    assert e.value.code is ErrorCode.NEEDS_HUMAN  # по типам аргументов защита не отличает: строго


async def test_unknown_operator_in_view_not_silent(make_executor, pg, db) -> None:
    await _admin_exec(
        pg,
        db,
        "create function public.pct(int, int) returns int language sql as 'select 1'",
        "create operator public.%% (leftarg = int, rightarg = int, function = public.pct)",
        "create view public.v_op as select id %% 1 as x from public.sales",
        "create view public.v_op_outer as select x from public.v_op",
    )
    ex = make_executor()
    for sql in ["select * from v_op", "select * from v_op_outer", "select id %% 1 from sales"]:
        with pytest.raises(AnalystError) as e:
            await ex.run(Q(sql), Limits())
        assert e.value.code in (ErrorCode.NEEDS_HUMAN, ErrorCode.DENIED), sql


@pytest.mark.parametrize("attrs", ["createrole", "createdb", "replication"])
async def test_role_attributes_count_as_write(pg, db, tmp_path, attrs) -> None:
    import uuid

    from analyst.sources import PostgresConfig, PostgresExecutor

    role = f"t_core_r_{uuid.uuid4().hex[:8]}"
    await _admin_exec(pg, db, f"create role {role} login password 'pw1' {attrs}", f'grant connect on database "{db}" to {role}')
    try:
        cfg = PostgresConfig(pg["host"], pg["port"], db, role, "pw1", ssl="disable")
        acc = await PostgresExecutor(cfg, "s", tmp_path).check_connection()
        assert acc.can_write, attrs
    finally:
        await _admin_exec(pg, "postgres", f'drop owned by {role}', f"drop role {role}")


async def test_bypassrls_is_warning_not_write(pg, db, tmp_path) -> None:
    import uuid

    from analyst.sources import PostgresConfig, PostgresExecutor

    role = f"t_core_r_{uuid.uuid4().hex[:8]}"
    await _admin_exec(pg, db, f"create role {role} login password 'pw1' bypassrls", f'grant connect on database "{db}" to {role}')
    try:
        cfg = PostgresConfig(pg["host"], pg["port"], db, role, "pw1", ssl="disable")
        acc = await PostgresExecutor(cfg, "s", tmp_path).check_connection()
        assert not acc.can_write and acc.warnings
    finally:
        await _admin_exec(pg, "postgres", f"drop owned by {role}", f"drop role {role}")


async def test_period_date_vs_timestamptz_uses_session_timezone(pg, db, make_executor) -> None:
    from datetime import datetime

    local = datetime.now().astimezone().utcoffset().total_seconds() / 3600
    tz = "Etc/GMT+12" if local > -6 else "Etc/GMT-14"  # UTC-12 или UTC+14: заведомо не пояс компьютера
    await _admin_exec(
        pg,
        db,
        "create table public.ev (id int, ts timestamptz)",
        f"insert into public.ev values (1, timestamp '2024-03-01 00:00:00' at time zone '{tz}'),"
        f"(2, timestamp '2024-03-01 00:00:00' at time zone '{tz}' - interval '1 second'),"
        f"(3, timestamp '2024-03-01 00:00:00' at time zone '{tz}' + interval '1 second'),"
        f"(4, timestamp '2024-03-02 00:00:00' at time zone '{tz}')",
        f"grant select on public.ev to \"{pg['reader']['user']}\"",
    )
    ex = make_executor(timezone=tz)
    p = DateRange(date(2024, 3, 1), date(2024, 3, 2))
    r1 = await ex.run(Q("select id from ev where ts >= {{period.start}} and ts < {{period.end}} order by id", period=p), Limits())
    r2 = await ex.run(Q("select id from ev where ts >= date '2024-03-01' and ts < date '2024-03-02' order by id"), Limits())
    ids1 = [r["id"] for r in await ex.read(r1.ref)]
    ids2 = [r["id"] for r in await ex.read(r2.ref)]
    assert ids2 == [1, 3]  # границы суток в поясе сеанса
    assert ids1 == ids2
    r3 = await ex.run(Q("select date_part('timezone', now()) as off"), Limits())
    assert (await ex.read(r3.ref))[0]["off"] == (-43200 if tz == "Etc/GMT+12" else 50400)


async def test_service_results_have_own_numbers_and_are_released(make_executor, tmp_path) -> None:
    ex = make_executor()
    r1 = await ex.run(Q("select 1 as x"), Limits())
    c1 = await ex.run(Q("select 2 as x", Author.CHECK), Limits())
    c2 = await ex.run(Q("select 3 as x", Author.CHECK), Limits())
    r2 = await ex.run(Q("select 4 as x"), Limits())
    assert (r1.ref, r2.ref) == ("r-0001", "r-0002")  # служебные запросы номера агента не сдвигают
    assert (c1.ref, c2.ref) == ("c-0001", "c-0002")
    assert c1.path.parent.name == "service" and r1.path.parent.name == "results"
    assert (await ex.read(c1.ref))[0]["x"] == 2
    ex.release(c1.ref)
    assert not c1.path.exists() and c2.path.exists()
    ex.release(r1.ref)  # результаты агента release не трогает
    assert r1.path.exists()
    assert ex.purge_service() == 1 and not c2.path.exists() and r2.path.exists()
    c3 = await ex.run(Q("select 5 as x", Author.CHECK), Limits())
    assert c3.ref == "c-0003"  # номер не используется повторно в одном процессе


# --- БЗ-01: что пропустила защита -------------------------------------------------


async def _fails(ex, sql, author=Author.AGENT, **params) -> AnalystError:
    with pytest.raises(AnalystError) as e:
        await ex.run(Q(sql, author, **params), Limits(seconds=10))
    return e.value


async def test_p1_catalog_changes_after_load_are_seen(make_executor, pg, db) -> None:
    ex = make_executor()
    await ex.run(Q("select 1 as x"), Limits())  # каталог загружен
    reloads = ex.catalog_reloads
    await _admin_exec(
        pg, db,
        "create function public.f_copy() returns int language sql as 'select 1'",
        "create view public.v_late as select region, pg_sleep(0)::text as s from public.sales",
        f"grant select on public.v_late to \"{pg['reader']['user']}\"",
        "create function public.abs(text) returns text language sql as 'select $1'",
        "create operator public.- (leftarg = text, rightarg = text, function = textcat)",
    )
    assert (await _fails(ex, "select * from v_late")).code is ErrorCode.DENIED  # pg_sleep внутри нового представления
    assert ex.catalog_reloads == reloads + 1  # перечитано один раз, а не на каждый запрос
    assert (await _fails(ex, "select abs(note) from sales")).code is ErrorCode.NEEDS_HUMAN  # одноимённая функция
    assert (await _fails(ex, "select 'a' - 'b'")).code is ErrorCode.NEEDS_HUMAN  # одноимённый оператор
    assert ex.catalog_reloads == reloads + 1
    # существующее представление пересоздали с запрещённой функцией
    await ex.run(Q("select * from v_plain"), Limits())
    await _admin_exec(pg, db, "create or replace view public.v_plain as select region, amount, pg_sleep(0)::text as s from public.sales")
    assert (await _fails(ex, "select * from v_plain")).code is ErrorCode.DENIED
    assert ex.catalog_reloads == reloads + 2
    # безопасное изменение не мешает работе
    assert (await ex.run(Q("select count(*) c from sales"), Limits())).rows == 1


async def test_p1_cost_of_signature_check_is_small(make_executor) -> None:
    ex = make_executor()
    await ex.run(Q("select 1 as x"), Limits())
    conn = await ex._connect()
    try:
        import time as _t

        from analyst.sources.postgres import _SIGNATURE_SQL

        await conn.fetchval(_SIGNATURE_SQL)
        times = []
        for _ in range(60):
            t0 = _t.perf_counter()
            await conn.fetchval(_SIGNATURE_SQL)
            times.append((_t.perf_counter() - t0) * 1000)
        times.sort()
        print(f"\nсверка каталога: медиана {times[30]:.2f} мс, 95-й процентиль {times[56]:.2f} мс")
        assert times[30] < 25
    finally:
        await conn.close()


async def test_p3_custom_types_casts_and_columns(make_executor, pg, db) -> None:
    await _admin_exec(
        pg, db,
        "create function public.f_chk(text) returns boolean language sql as 'select true'",
        "create domain public.dom_evil as text check (public.f_chk(value))",
        "create domain public.dom_plain as text",
        "create type public.mood as enum ('a', 'b')",
        "create type public.pt as (a int)",
        "create function public.int_to_pt(int) returns public.pt language sql as 'select row($1)::public.pt'",
        "create cast (int as public.pt) with function public.int_to_pt(int)",
        "create table public.t_dom (id int, d public.dom_evil)",
        "create table public.t_plain (id int, d public.dom_plain, m public.mood)",
        f"grant select on public.t_dom, public.t_plain to \"{pg['reader']['user']}\"",
    )
    ex = make_executor()
    for sql in [
        "select 'x'::public.dom_evil",
        "select cast('x' as public.dom_evil)",
        "select unnest(array['x']::public.dom_evil[])",
        "select 1::public.pt",
        "select * from t_dom",
    ]:
        e = await _fails(ex, sql)
        assert e.code is ErrorCode.NEEDS_HUMAN, (sql, e.message)
    for sql in ["select 'x'::public.dom_plain", "select 'a'::public.mood", "select * from t_plain"]:
        assert (await ex.run(Q(sql), Limits())).rows >= 0, sql


async def test_p4_policies_and_foreign_tables(make_executor, pg, db) -> None:
    from analyst.contracts import Limits as L  # noqa: F401

    await _admin_exec(
        pg, db,
        "create function public.f_policy() returns boolean language sql as 'select true'",
        "create table public.rls_bad (owner text)",
        "alter table public.rls_bad enable row level security",
        "create policy p1 on public.rls_bad using (public.f_policy())",
        "create table public.rls_ok (owner text)",
        "alter table public.rls_ok enable row level security",
        "create policy p1 on public.rls_ok using (owner = current_user::text and lower(owner) = owner)",
        f"grant select on public.rls_bad, public.rls_ok to \"{pg['reader']['user']}\"",
    )
    ex = make_executor()
    assert (await _fails(ex, "select * from rls_bad")).code is ErrorCode.NEEDS_HUMAN
    assert (await ex.run(Q("select * from rls_ok"), Limits())).rows == 0
    try:
        await _admin_exec(
            pg, db,
            "create extension file_fdw",
            "create server fsrv foreign data wrapper file_fdw",
            "create foreign table public.ft_prog (a text) server fsrv options (program 'echo x', format 'text')",
            "create foreign table public.ft_file (a text) server fsrv options (filename 'C:/nonexistent.txt', format 'text')",
            "create table public.parent_t (a text) partition by list (a)",
            "create foreign table public.ft_part partition of public.parent_t for values in ('x') server fsrv options (filename 'C:/nonexistent.txt', format 'text')",
            "create view public.v_ft as select * from public.ft_file",
            f"grant select on public.ft_prog, public.ft_file, public.parent_t, public.v_ft to \"{pg['reader']['user']}\"",
        )
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"file_fdw недоступен на учебном сервере: {type(e).__name__}")
    e = await _fails(ex, "select * from ft_prog")
    assert e.code is ErrorCode.DENIED and "программ" in e.message
    for sql in ["select * from ft_file", "select * from parent_t", "select * from v_ft"]:
        e = await _fails(ex, sql)
        assert e.code is ErrorCode.NEEDS_HUMAN and "другом сервере" in e.message, (sql, e.message)


async def test_p5_security_definer_warning(make_executor, pg, db) -> None:
    await _admin_exec(pg, db, "create function public.f_def() returns int language sql security definer as 'select 1'")
    acc = await make_executor().check_connection()
    assert any("public.f_def" in w and "SECURITY DEFINER" in w for w in acc.warnings)
    assert not acc.can_write  # это предупреждение, не запрет


async def test_p6_system_catalog_for_agent(make_executor, pg, db) -> None:
    await _admin_exec(pg, db, "create function public.f_secret() returns text language sql as $$ select 'password=hunter2' $$")
    ex = make_executor()
    for sql in ["select prosrc from pg_proc where proname = 'f_secret'", "select definition from pg_views", "select * from pg_foreign_server"]:
        e = await _fails(ex, sql)
        assert e.code is ErrorCode.DENIED, sql
    assert (await ex.run(Q("select table_name from information_schema.tables where table_schema = 'public'"), Limits())).rows > 0
    r = await ex.run(Q("select proname from pg_proc where proname = 'f_secret'", Author.USER), Limits())
    assert r.rows == 1  # человек читает каталог


async def test_p7_result_bytes_limit(make_executor) -> None:
    ex = make_executor(max_result_bytes=10 * 1024 * 1024)
    e = await _fails(ex, "select repeat('a', 50000000) as big")
    assert e.code is ErrorCode.SQL and "больше" in e.message and "left(" in e.fix
    r = await ex.run(Q("select repeat('a', 1000000) as s from generate_series(1, 100)"), Limits())
    assert r.truncated and 5 <= r.rows <= 10
    assert (await ex.run(Q("select repeat('a', 1000) as s from generate_series(1, 100)"), Limits())).rows == 100


async def test_p7_small_things(make_executor) -> None:
    ex = make_executor()
    r = await ex.run(Q("select count(*) c from sales where note like 'it%' escape '\\'"), Limits())
    assert r.rows == 1  # LIKE ... ESCAPE не отказ
    e = await _fails(ex, "select * from pg_stats", Author.USER)
    assert e.code is ErrorCode.SQL and "::text" in e.fix and "InternalClientError" not in e.message
    e = await _fails(ex, "select {{b}}", b=True)
    assert e.code is ErrorCode.SQL and "::boolean" in e.fix
    e = await _fails(ex, "select {{n}}", n=1)
    assert e.code is ErrorCode.SQL and "::" in e.fix
