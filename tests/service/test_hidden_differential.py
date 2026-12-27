"""Главный тест скрытых колонок на настоящих PostgreSQL и DuckDB.

Две одинаковые базы различаются только значениями скрытой колонки t.email. Один запрос на обеих: колонка результата, чьи значения
различаются, обязана быть скрытой. Формы: руки автора (в том числе все формы ведущего) и случайные сочетания с постоянным зерном.
"""

from __future__ import annotations

import asyncio
import re

import duckdb
import pytest
from hidden_forms import HAND, LEAD_FORMS, SEED, generate, generate2
from pg_support import pg_info

from analyst.service.hidden import env_from_source, hidden_positions

ENV = env_from_source(["public.t.email"])
TCOLS = {"t": ["id", "name", "email", "n"], "public.t": ["id", "name", "email", "n"],
         "o": ["id", "tid", "label", "amount", "email"], "public.o": ["id", "tid", "label", "amount", "email"]}

DDL = [
    "create table t (id int, name text, email text, n int)",
    "create table o (id int, tid int, label text, amount numeric(10,2), email text)",
]
T_NAMES = ["k1", "k2", "k1", "k3", "k2", "k4", "k1", "k5"]
EMAILS = {
    1: ["a1@x.kz", "b22@y.ru", "m3@z.com", "q444@w.org", "a5@v.net", "z66@u.io", "c7@t.kz", "n88@s.ru"],
    2: ["zz9@aa.de", "k1@bb.fr", "a22@cc.uk", "bbb3@dd.us", "m55@ee.jp", "qq6@ff.cn", "xx77@gg.br", "d8@hh.in"],
}
O_ROWS = [(1, 1, "k1x", 10.5, "same1"), (2, 1, "kb", 20.0, "same2"), (3, 2, "ab", 5.25, "same3"), (4, 3, "k9", 7.0, "same4"),
          (5, 5, "zz", 1.0, "same5"), (6, 8, "kk", 3.5, "same6")]


def fill_sql(variant: int) -> list[str]:
    rows = ", ".join(f"({i + 1}, '{T_NAMES[i]}', '{EMAILS[variant][i]}', {i % 5 + 1})" for i in range(8))
    orows = ", ".join(f"({a}, {b}, '{c}', {d}, '{e}')" for a, b, c, d, e in O_ROWS)
    return [f"insert into t values {rows}", f"insert into o values {orows}"]


def norm(rows) -> list[list[str]]:
    cols: list[list[str]] = []
    for r in rows:
        for j, v in enumerate(r):
            while len(cols) <= j:
                cols.append([])
            cols[j].append(str(v))
    return cols


def run_duck(sqls: list[str]) -> dict[str, list]:
    conns = []
    for variant in (1, 2):
        c = duckdb.connect(":memory:")
        c.execute("pragma threads=1")
        for s in [*DDL, *fill_sql(variant)]:
            c.execute(s)
        conns.append(c)
    out: dict[str, list] = {}
    for q in sqls:
        try:
            res = []
            for c in conns:
                cur = c.execute(q)
                res.append((len(cur.description), cur.fetchall()))
            out[q] = res
        except Exception:  # noqa: BLE001 - форма не годится для этого движка
            pass
    return out


async def run_pg_async(info: dict, sqls: list[str]) -> dict[str, list]:
    import asyncpg

    admin = info["admin"]
    names = ["prv_hid_1", "prv_hid_2"]
    root = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=admin["user"], password=admin["password"], database="postgres")
    conns = []
    try:
        for variant, name in enumerate(names, 1):
            await root.execute(f'drop database if exists "{name}"')
            await root.execute(f'create database "{name}"')
            c = await asyncpg.connect(host=info["host"], port=int(info["port"]), user=admin["user"], password=admin["password"], database=name)
            for s in [*DDL, *fill_sql(variant)]:
                await c.execute(s)
            conns.append(c)
        out: dict[str, list] = {}
        for q in sqls:
            try:
                res = []
                for c in conns:
                    stmt = await c.prepare(q)
                    rows = await stmt.fetch()
                    res.append((len(stmt.get_attributes()), [tuple(r.values()) for r in rows]))
                out[q] = res
            except Exception:  # noqa: BLE001
                pass
        return out
    finally:
        for c in conns:
            await c.close()
        for name in names:
            await root.execute(f'drop database if exists "{name}"')
        await root.close()


def differing(res: list) -> tuple[int, set[int]]:
    (n1, rows1), (n2, rows2) = res
    assert n1 == n2
    if len(rows1) != len(rows2):
        return n1, set(range(n1))
    a, b = norm(rows1), norm(rows2)
    return n1, {j for j in range(n1) if (a[j] if j < len(a) else []) != (b[j] if j < len(b) else [])}


@pytest.fixture(scope="module")
def forms() -> list[str]:
    return list(dict.fromkeys([*HAND, *generate(400)]))


RANDOM = 6500  # кандидатов на движок; выполнившихся без ошибки должно быть не меньше 2000


@pytest.fixture(scope="module")
def pg_forms(forms) -> list[str]:
    return list(dict.fromkeys([*forms, *generate2("postgres", RANDOM)]))


@pytest.fixture(scope="module")
def duck_forms(forms) -> list[str]:
    return list(dict.fromkeys([*forms, *generate2("duckdb", RANDOM)]))


@pytest.fixture(scope="module")
def pg_results(pg_forms):
    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    return asyncio.run(run_pg_async(info, pg_forms))


@pytest.fixture(scope="module")
def duck_results(duck_forms):
    return run_duck(duck_forms)


def check(results: dict[str, list], dialect: str) -> tuple[int, list[str], int, int]:
    missed: list[str] = []
    visible = hidden_total = 0
    for q, res in results.items():
        n, diff = differing(res)
        hidden = hidden_positions(q, ENV, n, dialect, TCOLS)
        if not diff <= hidden:
            missed.append(f"{q}  -> различаются {sorted(diff)}, скрыто {sorted(hidden)}")
        visible += n - len(hidden)
        hidden_total += len(hidden)
    return len(results), missed, visible, hidden_total


def test_hand_forms_are_at_least_150_and_include_every_form_of_the_lead():
    assert len(HAND) >= 150
    for must in ["select upper(email) from t", "select string_agg(email, ',') from t", "select name from t union all select email from t",
                 "with a(x) as (select email from t) select x from a", "select x from (select email from t) q(x)", "select c from t q(a, b, c, d)",
                 "select t from t", "select to_jsonb(t) from t", "select row_to_json(q) from (select id, email from t) q",
                 "select * from t, lateral (select email as e) l", "select unnest(array[email]) from t", "select j.email from (t join o on o.tid = t.id) j"]:
        assert must in HAND, must


def test_postgres_no_hidden_value_leaks_into_a_visible_column(pg_results, pg_forms):
    done, missed, visible, hidden = check(pg_results, "postgres")
    print(f"\nPostgreSQL: зерно {SEED}, форм {len(pg_forms)}, выполнено без ошибки {done}, колонок скрыто {hidden}, видно {visible}")
    assert done >= 2000, f"выполнено на PostgreSQL только {done} форм из {len(pg_forms)}"
    assert not missed, f"{len(missed)} форм пропускают скрытое:\n" + "\n".join(missed[:25])


def test_duckdb_no_hidden_value_leaks_into_a_visible_column(duck_results, duck_forms):
    done, missed, visible, hidden = check(duck_results, "duckdb")
    print(f"\nDuckDB: зерно {SEED}, форм {len(duck_forms)}, выполнено без ошибки {done}, колонок скрыто {hidden}, видно {visible}")
    assert done >= 2000, f"выполнено на DuckDB только {done} форм из {len(duck_forms)}"
    assert not missed, f"{len(missed)} форм пропускают скрытое:\n" + "\n".join(missed[:25])


def test_the_rule_does_not_hide_everything(pg_results):
    assert LEAD_FORMS
    """Лишнее скрытие: колонка скрыта, а на самом деле от скрытой не зависит (значения на двух базах совпали)."""
    unneeded = total = 0
    plain_hidden = plain_total = 0
    for q, res in pg_results.items():
        n, diff = differing(res)
        hidden = hidden_positions(q, ENV, n, "postgres", TCOLS)
        total += n
        unneeded += len(hidden - diff)
        if not re.search(r"\bt\b", q.lower()) and "email" not in q.lower():
            plain_total += n
            plain_hidden += len(hidden)
            if hidden:
                print("лишнее на обычном:", q, sorted(hidden))
    # обычные запросы без таблицы со скрытой колонкой не прячутся совсем
    assert plain_hidden == 0 and plain_total > 0
    share = unneeded / total
    print(f"\nлишнее скрытие на PostgreSQL: {unneeded} из {total} колонок ({share:.1%}); колонок без скрытой таблицы {plain_total}, скрыто {plain_hidden}")
    assert share < 0.35


ORDINARY = [
    "select id, name, n from t", "select name, sum(n) from t group by name", "select count(*) from o", "select label, amount from o order by amount",
    "select t.name, count(*) from t join o on o.tid = t.id group by t.name", "select id from t where n > 2 order by id", "select name from t where id > 3",
    "select o.label from o join t on t.id = o.tid", "select email from o", "select o.email, t.name from t join o on o.tid = t.id",
    "select name, count(*) from t group by name having count(*) > 1", "select x.name from (select id, name from t) x", "with a as (select id, name from t) select name from a",
    "select name as email from t", "select id as email, name from t", "select (select count(*) from o where o.tid = t.id) from t",
    "select v.a from (values (1, 2)) v(a, b)", "select max(n) from t", "select name from t union all select label from o",
    "select name, row_number() over (order by id) from t", "select * from o", "select o.* from o", "select count(*) from t", "select t.id, o.id from t join o on o.tid = t.id",
]


def test_ordinary_queries_keep_every_column_visible():
    bad = []
    for q in ORDINARY:
        n = len(_cols(q))
        hidden = hidden_positions(q, ENV, n, "postgres", TCOLS)
        if hidden:
            bad.append((q, sorted(hidden)))
    assert not bad, bad


def _cols(q: str) -> list[int]:
    c = duckdb.connect(":memory:")
    for s in [*DDL, *fill_sql(1)]:
        c.execute(s)
    return list(range(len(c.execute(q).description)))


@pytest.mark.parametrize(
    ("sql", "hidden"),
    [
        ("select name, upper(email) from t", {1}),
        ("select upper(email), name from t", {0}),
        ("select name from t union all select email from t", {0}),
        ("select email as name, name as email from t", {0}),
        ("select id, email from t", {1}),
        ("select name from t order by email", {0}),
        ("select count(*) from t where email like 'a%'", {0}),
        ("select name, (select max(email) from t) from t", {1}),
        ("select id, name, n from t", set()),
        ("select x from (select email from t) q(x)", {0}),
        ("select a, b from t q(a, b)", set()),
        ("select c from t q(a, b, c, d)", {0}),
        ("select t.name, o.label from t join o on o.label = t.email", {0, 1}),
        ("select o.label, o.email from t join o on o.tid = t.id", set()),
    ],
)
def test_exact_positions(sql, hidden):
    n = len(_cols(sql))
    assert hidden_positions(sql, ENV, n, "duckdb", TCOLS) == hidden


def test_unknown_forms_and_broken_sql_hide_the_whole_result():
    assert hidden_positions("select email from", ENV, 2) == {0, 1}
    assert hidden_positions("table t", ENV, 4) == {0, 1, 2, 3}  # TABLE t = select * from t: колонок 4, строгое скрытие
    assert hidden_positions("select * from t", ENV, 4, "postgres", None) == {0, 1, 2, 3}  # нет списка колонок — скрыто всё
    assert hidden_positions("select 1", ENV, 1) == set()
    assert hidden_positions("select email from t", {}, 1) == set()


@pytest.mark.parametrize(
    ("sql", "needs"),
    [
        ("select name from t where email = 'a1@x.kz'", True),
        ("select name from t where email like 'a%'", True),
        ("select name from t where length(email) > 5", True),
        ("select name from t where email in ('a', 'b')", True),
        ("select id from t order by email", True),
        ("select name, count(*) from t group by name having max(email) > 'm'", True),
        ("select name from t group by name, email", True),
        ("select t.name from t join o on t.email = 'x'", True),
        ("select name from (select name, email e from t) q where e = 'a'", True),
        ("select name from t where id in (select tid from o where label = t.email)", False),
        ("select t.name from t join o on o.label = t.email", False),
        ("select t.name from t join o on o.email = t.email", False),
        ("select name from t where id > 2", False),
        ("select upper(email) from t", False),
        ("select email from o where email = 'x'", False),
    ],
)
def test_agent_comparisons_with_hidden_values_need_a_human(sql, needs):
    from analyst.service.hidden import agent_needs_human

    got = agent_needs_human(sql, ENV, "postgres", TCOLS)
    assert (got is not None) is needs, (sql, got)
    if needs:
        assert "человек" in got
