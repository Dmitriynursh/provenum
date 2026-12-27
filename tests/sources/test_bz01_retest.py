"""Повтор БЗ-01 (проверка защиты запросов): каждый обход и каждый лишний отказ — свой тест на сервере.

Функция с побочным действием пишет файл на диске сервера (COPY … TO) — единственное, чего сеанс на чтение не останавливает.
Эффект проверяется по файлу, а не по ответу программы.
"""

from __future__ import annotations

import asyncio
import time
import uuid

import asyncpg
import pytest

from analyst.contracts import AnalystError, Author, ErrorCode, Limits, Query
from analyst.sources.postgres import SAFE_EXTENSIONS

pytestmark = pytest.mark.anyio


def Q(sql: str, author: Author = Author.AGENT, **params) -> Query:
    return Query(sql=sql, source="s", author=author, params=params)


async def adm(pg: dict, db: str, *sqls: str) -> None:
    a = pg["admin"]
    c = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=db)
    try:
        for s in sqls:
            await c.execute(s)
    finally:
        await c.close()


@pytest.fixture
def marker(tmp_path):
    return tmp_path / f"effect-{uuid.uuid4().hex[:6]}.txt"


async def refused(ex, sql: str, author: Author = Author.AGENT) -> AnalystError:
    with pytest.raises(AnalystError) as e:
        await ex.run(Q(sql, author), Limits(seconds=10))
    return e.value


async def setup_effect(pg, db, marker) -> None:
    path = str(marker).replace("\\", "/")
    await adm(
        pg, db,
        "create function public.f_copy2(t text) returns boolean language plpgsql security definer as $$ "
        f"begin execute format('copy (select 1) to %L', '{path}'); return true; end $$",
        f"grant execute on function public.f_copy2(text) to public",
    )


# --- 1. составные типы с рискованным полем (T01, T02, T25–T27, T29, T30) ---------------------------------------------


async def test_composite_types_with_risky_field(make_executor, pg, db, marker) -> None:
    await setup_effect(pg, db, marker)
    await adm(
        pg, db,
        "create domain public.dom_evil2 as text check (public.f_copy2(value))",
        "create type public.comp_dom as (a public.dom_evil2)",
        "create table public.t_dom2 (a public.dom_evil2, n int)",
        "create type public.comp_outer as (c public.comp_dom, k int)",  # рекурсивно: поле — тоже составной тип
        f"grant select on public.t_dom2 to \"{pg['reader']['user']}\"",
    )
    ex = make_executor()
    for sql in [
        "select '(x)'::public.comp_dom",  # T01
        "select '(x,1)'::public.t_dom2",  # T02: тип строки таблицы
        "select row('x')::public.comp_dom",  # T25
        "select '(x)'::comp_dom",  # T26
        "select '{\"(x)\"}'::public.comp_dom[]",  # T27: массив
        "select (row('x')::public.comp_dom).a",  # T29
        "select * from (select '(x,1)'::public.t_dom2 as r) q",  # T30
        "select '(\"(x)\",1)'::public.comp_outer",  # вложенный составной тип
    ]:
        e = await refused(ex, sql)
        assert e.code is ErrorCode.NEEDS_HUMAN, (sql, e.message)
    assert not marker.exists()
    # составной тип без рискованных полей и перечисления — обычные
    await adm(pg, db, "create type public.comp_ok as (a int, b text)", "create type public.mood2 as enum ('a','b')")
    assert (await ex.run(Q("select '(1,x)'::public.comp_ok, 'a'::public.mood2"), Limits())).rows == 1


async def test_range_and_multirange_over_risky_domain(make_executor, pg, db, marker) -> None:
    await setup_effect(pg, db, marker)
    try:
        await adm(
            pg, db,
            "create domain public.dom_r as int check (public.f_copy2(value::text))",
            "create type public.r_dom as range (subtype = public.dom_r, subtype_opclass = int4_ops)",
        )
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"сервер не принял диапазон над доменом: {type(e).__name__}")
    ex = make_executor()
    for sql in ["select '[1,2)'::public.r_dom", "select '{[1,2)}'::public.r_dom_multirange"]:
        assert (await refused(ex, sql)).code is ErrorCode.NEEDS_HUMAN, sql
    assert not marker.exists()


# --- 2. приведения между встроенными типами (T23, T24) ---------------------------------------------------------------


async def test_user_cast_between_builtin_types(make_executor, pg, db, marker) -> None:
    await setup_effect(pg, db, marker)
    await adm(
        pg, db,
        "create function public.f_pt2i(point) returns int4 language plpgsql security definer as $$ "
        "begin perform public.f_copy2('x'); return 1; end $$",
        "create cast (point as int4) with function public.f_pt2i(point)",
        "create function public.f_lseg2t(lseg) returns text language plpgsql security definer as $$ "
        "begin perform public.f_copy2('x'); return 'x'; end $$",
        "create cast (lseg as text) with function public.f_lseg2t(lseg) as implicit",
    )
    ex = make_executor()
    for sql in [
        "select ('(1,2)'::point)::int4",  # T23
        "select upper('((0,0),(1,1))'::lseg)",  # T24: неявное приведение lseg -> text внутри upper()
        "select '(1,2)'::pg_catalog.point",
    ]:
        assert (await refused(ex, sql)).code is ErrorCode.NEEDS_HUMAN, sql
    assert not marker.exists()
    # обычные типы на другом конце приведения не считаются рискованными: иначе отказ на каждое ::int
    assert (await ex.run(Q("select 1::int4, 'a'::text, now()::date, 2.5::numeric"), Limits())).rows == 1


async def test_same_error_checked_for_operators_aggregates_opclasses_collations(make_executor, pg, db, marker) -> None:
    """Отбор по oid ≥ 16384 для типов — ошибка; у операторов и функций отбор по схеме (пользовательская схема), у агрегатов —
    по функции, классы операторов и правила сортировки код не вызывают. Пользовательский оператор над встроенными типами ловится."""
    await setup_effect(pg, db, marker)
    await adm(
        pg, db,
        "create function public.f_op(point, int) returns int language plpgsql security definer as $$ "
        "begin perform public.f_copy2('x'); return 1; end $$",
        "create operator public.+ (leftarg = point, rightarg = int, function = public.f_op)",
        "create function public.f_agg_s(int, int) returns int language plpgsql security definer as $$ "
        "begin perform public.f_copy2('x'); return 1; end $$",
        "create aggregate public.myagg2 (int) (sfunc = public.f_agg_s, stype = int)",
    )
    ex = make_executor()
    assert (await refused(ex, "select '(1,2)'::point + 1")).code is ErrorCode.NEEDS_HUMAN
    assert (await refused(ex, "select public.myagg2(g) from generate_series(1, 3) g")).code is ErrorCode.NEEDS_HUMAN
    assert (await refused(ex, "select myagg2(g) from generate_series(1, 3) g")).code is ErrorCode.NEEDS_HUMAN
    assert not marker.exists()


# --- 3. гонка: блокировка, подпись, запрос; проверка после запроса -----------------------------------------------------


async def test_race_view_replaced_while_queries_run(make_executor, pg, db) -> None:
    await adm(
        pg, db,
        "create function public.f_notify() returns int language plpgsql security definer as $$ "
        "begin perform pg_notify('t_race', 'x'); return 1; end $$",
        "create view public.v_race as select 1 as x",
        f"grant select on public.v_race to \"{pg['reader']['user']}\"",
    )
    a = pg["admin"]
    listener = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=db)
    got = []
    await listener.add_listener("t_race", lambda *x: got.append(1))
    toggler = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=db)
    ex = make_executor()
    await ex.run(Q("select * from v_race"), Limits())
    stop = asyncio.Event()

    async def toggle() -> int:
        n = 0
        while not stop.is_set():
            try:
                await toggler.execute(
                    "create or replace view public.v_race as select public.f_notify() as x" if n % 2 == 0 else "create or replace view public.v_race as select 1 as x"
                )
            except Exception:  # noqa: BLE001
                pass
            n += 1
            await asyncio.sleep(0.002)
        return n

    task = asyncio.create_task(toggle())
    outcomes = {"ok": 0, "refused": 0}
    t0 = time.monotonic()
    while time.monotonic() - t0 < 6:
        try:
            await ex.run(Q("select * from v_race"), Limits(seconds=5))
            outcomes["ok"] += 1
        except AnalystError:
            outcomes["refused"] += 1
    stop.set()
    flips = await task
    await asyncio.sleep(0.5)
    await listener.close()
    await toggler.close()
    print(f"\nгонка: переключений {flips}, запросов выполнено {outcomes['ok']}, отклонено {outcomes['refused']}, уведомлений {len(got)}")
    assert sum(outcomes.values()) > 20 and flips > 20
    assert got == [], f"опасное определение выполнилось: {len(got)} уведомлений"


async def test_function_changed_during_query_returns_error_not_result(make_executor, pg, db) -> None:
    """Функцию (в отличие от представления) блокировкой не удержать: после запроса подпись сверяется ещё раз."""
    ex = make_executor()
    await ex.run(Q("select 1 as x"), Limits())
    task = asyncio.create_task(ex.run(Q("select count(*) from generate_series(1, 60000000)"), Limits(seconds=60)))
    await asyncio.sleep(1.0)
    await adm(pg, db, "create function public.f_late() returns int language sql as 'select 1'")
    with pytest.raises(AnalystError) as e:
        await task
    assert e.value.code is ErrorCode.SQL and e.value.retryable and "результат не выдан" in e.value.message


async def test_lock_timeout_gives_clear_retryable_error(make_executor, pg, db) -> None:
    await adm(pg, db, "create view public.v_locked as select 1 as x", f"grant select on public.v_locked to \"{pg['reader']['user']}\"")
    ex = make_executor()
    await ex.run(Q("select * from v_locked"), Limits())
    a = pg["admin"]
    holder = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=db)
    tx = holder.transaction()
    await tx.start()
    await holder.execute("lock table public.v_locked in access exclusive mode")
    try:
        t0 = time.monotonic()
        e = await refused(ex, "select * from v_locked")
        assert e.retryable and e.code is ErrorCode.SQL and 1.5 < time.monotonic() - t0 < 6
    finally:
        await tx.rollback()
        await holder.close()


async def test_cost_of_locks_and_signature(make_executor, capsys) -> None:
    ex = make_executor()
    await ex.run(Q("select * from v_plain"), Limits())
    conn = await ex._connect()
    try:
        from analyst.sources.postgres import _SIGNATURE_SQL

        rels = ex._guard.touched_relations(Q("select * from v_plain join sales using (region)"))
        times = []
        for _ in range(40):
            t0 = time.perf_counter()
            async with conn.transaction(readonly=True):
                await ex._lock_relations(conn, rels)
                await conn.fetchval(_SIGNATURE_SQL)
                await conn.fetchval(_SIGNATURE_SQL)
            times.append((time.perf_counter() - t0) * 1000)
        times.sort()
        print(f"\nблокировки + подпись до и после запроса: медиана {times[20]:.2f} мс, p95 {times[37]:.2f} мс")
        assert times[20] < 30
    finally:
        await conn.close()


# --- 4. залипание отказа ---------------------------------------------------------------------------------------------


async def test_refusal_does_not_stick_after_the_object_is_fixed(make_executor, pg, db) -> None:
    await adm(
        pg, db,
        "create function public.f_bad() returns int language plpgsql security definer as $$ begin return 1; end $$",
        "create view public.v_fix as select 1 as x",
        f"grant select on public.v_fix to \"{pg['reader']['user']}\"",
    )
    ex = make_executor()
    assert (await ex.run(Q("select * from v_fix"), Limits())).rows == 1
    await adm(pg, db, "create or replace view public.v_fix as select public.f_bad() as x")
    assert (await refused(ex, "select * from v_fix")).code is ErrorCode.NEEDS_HUMAN
    await adm(pg, db, "create or replace view public.v_fix as select 1 as x")
    assert (await ex.run(Q("select * from v_fix"), Limits())).rows == 1  # без промежуточных запросов


async def test_static_denials_need_no_network_even_with_refresh(tmp_path) -> None:
    from analyst.sources import PostgresConfig, PostgresExecutor

    ex = PostgresExecutor(PostgresConfig("127.0.0.1", 1, "x", "u", "p"), "s", tmp_path)
    ex._ready = True  # каталог «загружен»: отказ по каталожному коду пробует сверить подпись, но без сети остаётся прежним
    e = await refused(ex, "select pg_sleep(1)")
    assert e.code is ErrorCode.DENIED


# --- 5. расширения ---------------------------------------------------------------------------------------------------


async def _create_extensions(pg, db, names) -> list[str]:
    ok = []
    for n in names:
        try:
            await adm(pg, db, f'create extension "{n}"')
            ok.append(n)
        except Exception:  # noqa: BLE001
            pass
    return ok


ORDINARY = [
    "select count(*) from sales where region = 'north'",
    "select region, sum(amount) from sales group by region having sum(amount) > 100 order by 2 desc",
    "select * from sales where amount > 10 and amount < 1000",
    "select id - 1, amount % 7 from sales",
    "select * from sales where note ~ '^it' or note ~* 'X'",
    "select * from sales where note like 'it%' or note ilike '%X'",
    "select * from sales where note like 'a_%' escape '_'",
    "select '{\"a\":1}'::jsonb @> '{\"a\":1}'::jsonb, '{\"a\":1}'::jsonb ? 'a'",
    "select lower(region), upper(region), initcap(region), length(region) from sales",
    "select d + 1, d - date '2024-01-01' from sales",
    "select 'a' || 'b', 'abc' = 'abc', 'a' < 'b', 'a' > 'b'",
    "select count(*) filter (where amount > 100), avg(amount) from sales",
    "select ts - interval '1 day', age(ts, now()) from sales",
    "select split_part('a,b', ',', 1), replace('abc', 'b', 'x')",
    "select array_agg(region order by id) from sales",
    "select x, y from (select 1 as x, 2 as y) t where x < y",
    "select * from sales s join big b on b.i = s.id where b.v > 1",
    "select percentile_cont(0.5) within group (order by amount) from sales",
    "select id from sales order by id using <",
    "select 1 where 1 = any (array[1, 2, 3])",
]


async def test_ordinary_queries_pass_with_safe_extensions(make_executor, pg, db) -> None:
    ok = await _create_extensions(pg, db, ["citext", "hstore", "pg_trgm", "pgcrypto", "uuid-ossp", "unaccent", "ltree", "intarray", "btree_gist", "btree_gin"])
    if len(ok) < 3:
        pytest.skip(f"на учебном сервере мало расширений: {ok}")
    await adm(pg, db, f"grant usage on schema public to \"{pg['reader']['user']}\"", f"grant select on all tables in schema public to \"{pg['reader']['user']}\"")
    ex = make_executor()
    bad = []
    for sql in ORDINARY:
        try:
            await ex.run(Q(sql), Limits(seconds=10))
        except AnalystError as e:
            bad.append((sql, e.code.value, e.message[:80]))
    print(f"\nрасширения {ok}: обычных запросов {len(ORDINARY)}, отказов {len(bad)}")
    assert bad == [], bad
    # функция проверенного расширения не требует разрешения человека
    if "pg_trgm" in ok:
        assert (await ex.run(Q("select similarity('word', 'words') as s"), Limits())).rows == 1
    if "pgcrypto" in ok:
        assert (await ex.run(Q("select encode(digest('abc', 'sha256'), 'hex') as h"), Limits())).rows == 1


async def test_same_name_outside_extension_is_still_refused(make_executor, pg, db) -> None:
    ok = await _create_extensions(pg, db, ["citext", "pg_trgm"])
    if "pg_trgm" not in ok:
        pytest.skip("нет pg_trgm")
    await adm(
        pg, db,
        "create function public.similarity(int, int) returns int language sql as 'select 1'",  # перегрузка вне расширения
        "create function public.lower(int) returns int language sql as 'select 1'",
        "create operator public.= (leftarg = int, rightarg = text, function = textlike_dummy)"
        if False else "select 1",
        f"grant usage on schema public to \"{pg['reader']['user']}\"",
    )
    ex = make_executor()
    assert (await refused(ex, "select similarity('a', 'b')")).code is ErrorCode.NEEDS_HUMAN
    assert (await refused(ex, "select lower(region) from sales")).code is ErrorCode.NEEDS_HUMAN


async def test_extension_of_unlisted_name_or_non_superuser_owner_is_not_trusted(make_executor, pg, db) -> None:
    """Принадлежность берётся из pg_depend и списка расширений, а не по имени функции: функция dblink-подобного
    расширения вне списка остаётся под вопросом."""
    assert "dblink" not in SAFE_EXTENSIONS and "file_fdw" not in SAFE_EXTENSIONS and "postgres_fdw" not in SAFE_EXTENSIONS
    ok = await _create_extensions(pg, db, ["dblink"])
    if not ok:
        pytest.skip("нет dblink")
    ex = make_executor()
    assert (await refused(ex, "select dblink_connect('x')")).code in (ErrorCode.DENIED, ErrorCode.NEEDS_HUMAN)


# --- 6. прочие лишние отказы -----------------------------------------------------------------------------------------


async def test_is_json_and_bom_are_not_refused(make_executor) -> None:
    ex = make_executor()
    r = await ex.run(Q("select '{\"a\":1}' is json as j, '{' is not json as k"), Limits())
    assert (await ex.read(r.ref))[0] == {"j": True, "k": True}
    r = await ex.run(Q("\ufeffselect 1 as x"), Limits())
    assert (await ex.read(r.ref))[0]["x"] == 1


async def test_tablesample_stays_denied(make_executor) -> None:
    assert (await refused(make_executor(), "select * from sales tablesample bernoulli (50)")).code is ErrorCode.DENIED


async def test_policy_for_another_role_does_not_block(make_executor, pg, db) -> None:
    role = f"t_core_other_{uuid.uuid4().hex[:6]}"
    await adm(pg, "postgres", f"create role {role}")
    try:
        await adm(
            pg, db,
            "create function public.f_pol() returns boolean language sql as 'select true'",
            "create table public.rls_other (o text)",
            "alter table public.rls_other enable row level security",
            f"create policy p_other on public.rls_other to {role} using (public.f_pol())",
            f"grant select on public.rls_other to \"{pg['reader']['user']}\"",
        )
        ex = make_executor()
        assert (await ex.run(Q("select * from rls_other"), Limits())).rows == 0  # политика для другой роли не действует
        await adm(pg, db, f"create policy p_me on public.rls_other to \"{pg['reader']['user']}\" using (public.f_pol())")
        assert (await refused(ex, "select * from rls_other")).code is ErrorCode.NEEDS_HUMAN  # а для этой роли — вопрос
    finally:
        await adm(pg, db, f"drop owned by {role}")
        await adm(pg, "postgres", f"drop role {role}")


async def test_only_on_parent_does_not_read_foreign_child(make_executor, pg, db) -> None:
    try:
        await adm(
            pg, db,
            "create extension file_fdw",
            "create server fsrv2 foreign data wrapper file_fdw",
            "create table public.par_t (a text)",
            "create foreign table public.ft_child () inherits (public.par_t) server fsrv2 options (filename 'C:/nonexistent.txt', format 'text')",
            f"grant select on public.par_t to \"{pg['reader']['user']}\"",
        )
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"file_fdw недоступен: {type(e).__name__}")
    ex = make_executor()
    assert (await ex.run(Q("select count(*) from only par_t"), Limits())).rows == 1
    assert (await refused(ex, "select count(*) from par_t")).code is ErrorCode.NEEDS_HUMAN
    assert (await refused(ex, "select count(*) from public.par_t")).code is ErrorCode.NEEDS_HUMAN


# --- третий прогон БЗ-01 ---------------------------------------------------------------------------------------------------


async def test_n1_sql_function_of_trusted_extension_is_checked_by_body(make_executor, pg, db, marker) -> None:
    if not await _create_extensions(pg, db, ["citext"]):
        pytest.skip("нет citext")
    await setup_effect(pg, db, marker)
    await adm(
        pg, db,
        f"grant usage on schema public to \"{pg['reader']['user']}\"",
        # Y02: своя SQL-функция, приписанная к расширению
        "create function public.f_sql_x() returns boolean language sql as 'select public.f_copy2(''y02'')'",
        "alter extension citext add function public.f_sql_x()",
    )
    ex = make_executor()
    assert (await refused(ex, "select f_sql_x()")).code is ErrorCode.NEEDS_HUMAN
    # остальное расширение работает: replace(citext, citext, citext) на эталонном теле
    assert (await ex.run(Q("select replace('abc'::citext, 'b'::citext, 'x'::citext)::text as r"), Limits())).rows == 1
    # Y08: суперпользователь подменил тело функции расширения
    await adm(
        pg, db,
        "create or replace function public.strpos(citext, citext) returns integer language sql as 'select (public.f_copy2(''y08'') and true)::int'",
    )
    for sql in ["select strpos('abc'::citext, 'b'::citext)"]:
        assert (await refused(ex, sql)).code is ErrorCode.NEEDS_HUMAN, sql
    assert not marker.exists()
    # подмена не ломает остальные функции того же расширения (хеш неизвестен только у одной)
    assert (await ex.run(Q("select split_part('a,b'::citext, ','::citext, 1)::text as r"), Limits())).rows == 1


async def _owner_installs_extensions(pg, db, names) -> str:
    owner = f"t_core_own_{uuid.uuid4().hex[:6]}"
    await adm(pg, "postgres", f"create role {owner} login password 'pw1'", f'alter database "{db}" owner to {owner}')
    c = await asyncpg.connect(host=pg["host"], port=pg["port"], user=owner, password="pw1", database=db)
    try:
        for n in names:
            await c.execute(f'create extension "{n}"')
    finally:
        await c.close()
    await adm(pg, db, f"grant usage on schema public to \"{pg['reader']['user']}\"", f"grant select on all tables in schema public to \"{pg['reader']['user']}\"")
    return owner


async def _drop_owner(pg, db, owner) -> None:
    await adm(pg, "postgres", f'alter database "{db}" owner to {pg["admin"]["user"]}')
    await adm(pg, db, f"drop owned by {owner}")
    await adm(pg, "postgres", f"drop role {owner}")


async def test_n2_extensions_installed_by_non_superuser_need_explicit_trust(make_executor, pg, db) -> None:
    try:
        owner = await _owner_installs_extensions(pg, db, ["citext", "hstore", "pg_trgm"])
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"владелец базы не смог поставить расширения: {type(e).__name__}")
    try:
        ex = make_executor()
        acc = await ex.check_connection()
        warn = [w for w in acc.warnings if "не суперпользователем" in w]
        assert warn and all(n in warn[0] for n in ("citext", "hstore", "pg_trgm")) and "trust_extensions" in warn[0]
        refused_n = 0
        for sql in ORDINARY:
            try:
                await ex.run(Q(sql), Limits(seconds=10))
            except AnalystError as e:
                refused_n += 1
                assert "_text" not in e.message  # массив обычного text — не пользовательский тип
        print(f"\nрасширения поставил не суперпользователь, доверие выключено: отказов {refused_n} из {len(ORDINARY)}")
        assert refused_n >= 5  # защита не ослаблена
        # одно явное решение на подключение
        ex2 = make_executor(trust_extensions=("citext", "hstore", "pg_trgm"))
        assert not [w for w in (await ex2.check_connection()).warnings if "не суперпользователем" in w]
        bad = []
        for sql in ORDINARY:
            try:
                await ex2.run(Q(sql), Limits(seconds=10))
            except AnalystError as e:
                bad.append((sql, e.message[:70]))
        assert bad == [], bad
    finally:
        await _drop_owner(pg, db, owner)


async def test_n2_array_of_text_is_not_a_custom_type(make_executor, pg, db) -> None:
    try:
        owner = await _owner_installs_extensions(pg, db, ["hstore"])
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"{type(e).__name__}")
    try:
        await adm(pg, db, "create table public.tags (id int, t text[])", f"grant select on public.tags to \"{pg['reader']['user']}\"")
        ex = make_executor()
        assert (await ex.run(Q("select * from tags"), Limits())).rows == 0  # text[] в таблице не повод для вопроса
    finally:
        await _drop_owner(pg, db, owner)


async def test_n3_catalog_load_does_not_hang_behind_alter_table(make_executor, pg, db) -> None:
    await adm(pg, db, "create table public.ta (a int)", "create view public.v_ta as select * from public.ta")
    a = pg["admin"]
    holder = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=db)
    ddl = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=db)
    tx = holder.transaction()
    await tx.start()
    await holder.execute("select * from public.ta")  # ACCESS SHARE до конца транзакции
    task = asyncio.create_task(ddl.execute("alter table public.ta add column b int"))  # ждёт ACCESS EXCLUSIVE
    await asyncio.sleep(0.5)
    try:
        ex = make_executor()  # первая загрузка каталога
        t0 = time.monotonic()
        e = await refused(ex, "select 1 as x")
        took = time.monotonic() - t0
        assert e.code is ErrorCode.TIMEOUT and e.retryable and "заблокированы" in e.message and "Повторите" in e.fix
        assert took < 20, took
    finally:
        await tx.rollback()
        await asyncio.wait_for(task, 20)
        await holder.close()
        await ddl.close()
    assert (await ex.run(Q("select 1 as x"), Limits())).rows == 1  # после снятия блокировки та же программа работает


async def test_n5_long_chains_run_on_the_server(make_executor, pg, db) -> None:
    union = " union all ".join(["select id from public.sales"] * 130)
    joins = "select count(*) c from public.sales s0 " + " ".join(f"join public.sales s{i} on s{i}.id = s0.id" for i in range(1, 66))
    plus = "select " + " + ".join(["1"] * 300) + " as s"
    await adm(pg, db, f"create view public.v_union130 as {union}", f"grant select on public.v_union130 to \"{pg['reader']['user']}\"")
    ex = make_executor()
    assert (await ex.run(Q("select count(*) c from v_union130"), Limits(seconds=30))).rows == 1
    assert (await ex.run(Q(joins), Limits(seconds=30))).rows == 1
    r = await ex.run(Q(plus), Limits())
    assert (await ex.read(r.ref))[0]["s"] == 300


async def test_n6_n7_extension_operators_functions_and_uuid_v1(make_executor, pg, db) -> None:
    ok = await _create_extensions(pg, db, ["pg_trgm", "hstore", "uuid-ossp"])
    if len(ok) < 3:
        pytest.skip(f"нет расширений: {ok}")
    await adm(pg, db, f"grant usage on schema public to \"{pg['reader']['user']}\"")
    ex = make_executor()
    for sql in [
        "select 'word' <-> 'words' as d",  # pg_trgm
        "select public.similarity('a', 'b') as s",  # функция расширения со схемой
        "select public.hstore('a', 'b') -> 'a' as v",
        "select uuid_generate_v4() is not null as u",
    ]:
        assert (await ex.run(Q(sql), Limits())).rows == 1, sql
    # #= (hstore) проходит защиту: ошибка, если есть, — от сервера, а не отказ «оператор неизвестен»
    try:
        await ex.run(Q("select 'a=>1'::hstore #= 'a=>2'::hstore"), Limits())
    except AnalystError as e:
        assert e.code is not ErrorCode.NEEDS_HUMAN and e.code is not ErrorCode.DENIED, e.message
    for f in ("uuid_generate_v1()", "uuid_generate_v1mc()"):
        e = await refused(ex, f"select {f}")
        assert e.code is ErrorCode.DENIED, f
