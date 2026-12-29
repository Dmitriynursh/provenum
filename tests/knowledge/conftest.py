"""Маленькая база с заложенными ловушками. Создаётся на учебном сервере под уникальным именем и удаляется после теста.

Нет файла .local/pg.json или сервер не отвечает — тесты пропускаются с причиной (пропуск — не успех).
"""

from __future__ import annotations

import json
import subprocess
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import asyncpg
import pytest

from analyst.sources import PostgresConfig, PostgresExecutor


def _load() -> dict | None:
    try:
        common = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, check=True, cwd=Path(__file__).parent,
        ).stdout.strip()
    except Exception:
        return None
    p = Path(common).parent / ".local" / "pg.json"
    return json.loads(p.read_text(encoding="utf8")) if p.is_file() else None


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def pg() -> dict:
    cfg = _load()
    if cfg is None:
        pytest.skip("нет .local/pg.json: учебный сервер не поднят")
    return cfg


async def admin(pg: dict, database: str = "postgres") -> asyncpg.Connection:
    a = pg["admin"]
    try:
        return await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=database, timeout=5)
    except Exception as e:
        pytest.skip(f"учебный сервер не отвечает: {type(e).__name__}")


# Ловушки:
#  t_orders.ref_no      — почти уникален (5 повторов): ложный ключ; настоящий ключ order_no
#  t_orders.created / shipped — две даты; shipped пуст у 10%
#  t_orders.cur         — три валюты; amount — деньги
#  t_lines              — составной ключ (order_no, line_no); 4% строк с order_no, которого нет в t_orders (висячие)
#  t_lines.qty          — числа 1..8: совпадают с ключами справочника случайно
#  t_stock              — остатки: сетка «дата × склад × товар» заполнена полностью
#  x1/x2/x3             — бессмысленные имена, без комментариев и внешних ключей
SCHEMA = """
create table public.dim_c (cid int primary key, cname text, grp text);
insert into public.dim_c select g, 'client ' || g, case when g % 3 = 0 then 'a' when g % 3 = 1 then 'b' else 'c' end from generate_series(1, 50) g;

create table public.t_orders (
  order_no int not null, ref_no text, cid int, created date, shipped date, cur char(3), amount numeric(14,2));
insert into public.t_orders
select g, 'R' || case when g <= 5 then 1000 else g end, 1 + g % 50, date '2024-01-01' + (g % 300),
       case when g % 10 = 0 then null else date '2024-01-01' + (g % 300) + 3 end,
       (array['USD','EUR','KZT'])[1 + g % 3], (g * 1.25)::numeric(14,2)
from generate_series(1, 1000) g;

create table public.t_lines (order_no int, line_no int, sku int, qty int, price numeric(14,2));
insert into public.t_lines
select case when g % 25 = 0 then 5000 + g else 1 + g % 1000 end, 1 + g / 1000, g % 40, 1 + g % 8, 0.5
from generate_series(1, 3000) g;

create table public.t_stock (dt date, wh int, sku int, onhand numeric(14,3));
insert into public.t_stock select date '2024-01-31' + (m * 30), w, s, (w * s * 1.5)::numeric(14,3)
from generate_series(0, 5) m, generate_series(1, 4) w, generate_series(1, 10) s;

create table public.x1 (a int, b int, c text, d date, e numeric(14,2));
insert into public.x1 select g, 1 + g % 20, 'k' || (g % 5), date '2024-03-01' + (g % 90), g * 2 from generate_series(1, 600) g;
create table public.x2 (k int, v text);
insert into public.x2 select g, 'v' || g from generate_series(1, 20) g;
create table public.x3 (kind text, code int, label text);
insert into public.x3 values ('x1.c', 0, 'нуль'), ('x1.c', 1, 'один');
"""


@pytest.fixture
async def kdb(pg: dict) -> AsyncIterator[str]:
    name = f"t_kn_{uuid.uuid4().hex[:12]}"
    adm = await admin(pg)
    try:
        await adm.execute(f'create database "{name}"')
    finally:
        await adm.close()
    conn = await admin(pg, name)
    try:
        await conn.execute(SCHEMA)
        await conn.execute("analyze")
        r = pg["reader"]["user"]
        await conn.execute(f'grant connect on database "{name}" to "{r}"')
        await conn.execute(f'grant usage on schema public to "{r}"')
        await conn.execute(f'grant select on all tables in schema public to "{r}"')
    finally:
        await conn.close()
    try:
        yield name
    finally:
        adm = await admin(pg)
        try:
            await adm.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = $1", name)
            await adm.execute(f'drop database if exists "{name}"')
        finally:
            await adm.close()


@pytest.fixture
def executor(pg: dict, kdb: str, tmp_path) -> PostgresExecutor:
    r = pg["reader"]
    return PostgresExecutor(PostgresConfig(pg["host"], pg["port"], kdb, r["user"], r["password"], ssl="disable"), "s", tmp_path / "res")


@pytest.fixture(scope="session")
def pg_json_path(pg: dict) -> Path:
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True, check=True, cwd=Path(__file__).parent
    ).stdout.strip()
    return Path(common).parent / ".local" / "pg.json"


# Вторая база, с другими именами: проверяет те же вещи, что первая, но не подогнана под неё.
SCHEMA2 = """
create table public.humans (pcode text primary key, nm text, born date, tax_no text);
insert into public.humans select 'P' || g, 'n' || g, date '1960-01-01' + g * 10, 'T' || lpad((case when g <= 20 then g + 20 else g end)::text, 8, '0')
from generate_series(1, 1000) g;

create table public.vis (vid bigint primary key, humans_id text, d_reg timestamp, d_visit timestamp, amt_cent bigint, vq int);
insert into public.vis select 700000 + g, 'P' || (1 + g % 1000), timestamp '2024-01-01' + g * interval '1 hour',
       timestamp '2024-01-01' + g * interval '1 hour' + interval '2 days', 100 + (g % 97) * 150, 1 + g % 3
from generate_series(1, 1200) g;

create table public.pay (pay_no int primary key, vis bigint, sum_ numeric(14,2));
insert into public.pay select g, 700000 + g, g * 1.5 from generate_series(1, 450) g;
alter table public.pay add constraint pay_vis_u unique (vis);

create table public.pay2 (x1 bigint primary key, y numeric(14,2));
insert into public.pay2 select 700000 + g, g from generate_series(1, 700) g;

create table public.tariff (tar_code text, d_from date, d_to date, price numeric(12,2));
insert into public.tariff select 'S' || c, date '2023-01-01', date '2023-12-31', c * 10 from generate_series(1, 30) c;
insert into public.tariff select 'S' || c, date '2024-01-01', null, c * 11 from generate_series(1, 30) c;

create table public.vis_lines (vid bigint, line_no int, tar_code text, qty int);
insert into public.vis_lines select 700001 + (g % 600), 1 + g / 600, 'S' || (1 + g % 30), 1 + g % 3 from generate_series(1, 1200) g;

create table public.vis_arch as select * from public.vis where vid <= 700200;

create table public.ledger (lid int primary key, dt text, amt_cent bigint, ccy char(3));
insert into public.ledger select g, to_char(date '2024-01-01' + g, 'DD.MM.YYYY'), g * 100, 'KZT' from generate_series(1, 300) g;

create table public.stf (sid int primary key, nm text);
insert into public.stf select g, 'doc' || g from generate_series(1, 40) g;
create table public.tmp_x (a int primary key, b int);
insert into public.tmp_x select g, 1 + g % 40 from generate_series(1, 500) g;

create table public.t3 as select x as a, y as b, z as c,
 abs(hashtext(x || '-' || y || '-' || z || '-0')) % 23 as m1,
 abs(hashtext(x || '-' || y || '-' || z || '-1')) % 23 as m2,
 abs(hashtext(x || '-' || y || '-' || z || '-2')) % 23 as m3,
 abs(hashtext(x || '-' || y || '-' || z || '-3')) % 23 as m4,
 abs(hashtext(x || '-' || y || '-' || z || '-4')) % 23 as m5,
 abs(hashtext(x || '-' || y || '-' || z || '-5')) % 23 as m6,
 abs(hashtext(x || '-' || y || '-' || z || '-6')) % 23 as m7,
 abs(hashtext(x || '-' || y || '-' || z || '-7')) % 23 as m8,
 abs(hashtext(x || '-' || y || '-' || z || '-8')) % 23 as m9,
 abs(hashtext(x || '-' || y || '-' || z || '-9')) % 23 as m10,
 abs(hashtext(x || '-' || y || '-' || z || '-10')) % 23 as m11,
 abs(hashtext(x || '-' || y || '-' || z || '-11')) % 23 as m12,
 abs(hashtext(x || '-' || y || '-' || z || '-12')) % 23 as m13,
 1 + (x + y + z) % 5 as grade, 'L' || ((x * 7 + y * 3 + z) % 25) as lbl, 1.5::numeric(14,2) as v
from generate_series(1, 8) x, generate_series(1, 8) y, generate_series(1, 8) z;

create table public.dense_c (code int primary key, d text);
insert into public.dense_c select g, 'c' || g from generate_series(1, 300) g;
create table public.dense_d (code int primary key, d text);
insert into public.dense_d select g, 'd' || g from generate_series(1, 250) g;
create table public.dense_b (rid int primary key, code int);
insert into public.dense_b select g, 1 + g % 200 from generate_series(1, 1000) g;

create table public.pay_t (id int primary key, price_tiyn bigint, amount_c bigint, qty int);
insert into public.pay_t select g, g * 1000 + g % 7, g * 100 + g % 11, 1 + g % 4 from generate_series(1, 200) g;
comment on column public.pay_t.amount_c is 'сумма в центах';

create table public.t_empty (id int primary key, dead text, dead2 int, live int);
insert into public.t_empty select g, null, null, g from generate_series(1, 20) g;

create table public.sales_2023 (id int primary key, d date, amt numeric(14,2), region text);
insert into public.sales_2023 select g, date '2023-01-01' + g, g * 1.5, 'r' || (g % 3) from generate_series(1, 100) g;
create table public.sales_2024 (id int primary key, d date, amt numeric(14,2), region text);
insert into public.sales_2024 select g, date '2024-01-01' + g, g * 2.5, 'r' || (g % 3) from generate_series(1, 100) g;

create table public.staff20 (sid int primary key, fio text, born date, city text, hired date, sex char(1));
insert into public.staff20
select g, 'Фамилия' || g || ' Имя', date '1970-03-09' + g * 371,
       case when g <= 12 then 'Алматы' when g <= 16 then 'Тараз' else 'Атбасар' end,
       case when g <= 10 then date '2020-05-05' else date '2021-01-01' + g end,
       case when g % 2 = 0 then 'М' else 'Ж' end
from generate_series(1, 20) g;

create table public.badge (bno int primary key, who text);
insert into public.badge select g * 7, 'w' || g from generate_series(1, 60) g;
create table public.entry (eid int primary key, bref int, bref2 int, qty int, few int);
insert into public.entry select g, (1 + g % 40) * 7, (1 + g % 40) * 7, 1 + g % 5, (1 + g % 3) * 7 from generate_series(1, 400) g;
create table public.emp (tabn int primary key, nm text);
insert into public.emp select 700 + g, 'e' || g from generate_series(1, 40) g;
create table public.shift (sid int primary key, tref int);
insert into public.shift select g, 701 + g % 40 from generate_series(1, 300) g;
create table public.cardx (ckey text primary key);
insert into public.cardx select 'K-' || lpad(g::text, 6, '0') from generate_series(1, 300) g;
create table public.scan (sid int primary key, kref text);
insert into public.scan select g, 'K-' || lpad((1 + g % 100)::text, 6, '0') from generate_series(1, 500) g;

create table public.mat_ref (mat_id int primary key, nm text);
insert into public.mat_ref select g, 'm' || g from generate_series(1, 30) g;
create table public.branch_dir (bid int primary key, nm text);
insert into public.branch_dir select g, 'b' || g from generate_series(1, 15) g;
create table public.depot_a (aid int primary key);
insert into public.depot_a select g from generate_series(1, 10) g;
create table public.depot_b (bid2 int primary key);
insert into public.depot_b select g from generate_series(1, 10) g;
create table public.ord_line (olid int primary key, mat int, qty int, cnt int, bran int, depo int);
insert into public.ord_line select g, 1 + g % 30, 1 + g % 5, 1 + g % 20, 1 + g % 15, 1 + g % 10 from generate_series(1, 600) g;
create table public.ledger_m (lid int primary key, per text, v int);
insert into public.ledger_m select g, to_char(date '2023-01-01' + (g % 24) * interval '1 month', 'MM/YYYY'), g from generate_series(1, 240) g;
"""


@pytest.fixture
async def kdb2(pg: dict) -> AsyncIterator[str]:
    name = f"t_kn_{uuid.uuid4().hex[:12]}"
    adm = await admin(pg)
    try:
        await adm.execute(f'create database "{name}"')
    finally:
        await adm.close()
    conn = await admin(pg, name)
    try:
        await conn.execute(SCHEMA2)
        await conn.execute("analyze")
        r = pg["reader"]["user"]
        await conn.execute(f'grant connect on database "{name}" to "{r}"')
        await conn.execute(f'grant usage on schema public to "{r}"')
        await conn.execute(f'grant select on all tables in schema public to "{r}"')
    finally:
        await conn.close()
    try:
        yield name
    finally:
        adm = await admin(pg)
        try:
            await adm.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = $1", name)
            await adm.execute(f'drop database if exists "{name}"')
        finally:
            await adm.close()


@pytest.fixture
def executor2(pg: dict, kdb2: str, tmp_path) -> PostgresExecutor:
    r = pg["reader"]
    return PostgresExecutor(PostgresConfig(pg["host"], pg["port"], kdb2, r["user"], r["password"], ssl="disable"), "s", tmp_path / "res2")


# Третья база: темы не из торговли (больница, школа, датчики, кадры, библиотека). Каждый класс промаха — «найти» и «промолчать».
SCHEMA3 = """
-- 1. периоды действия
create table public.staff_post as
select e as emp, 'post' || k as post, date '2020-01-01' + ((k - 1) * 400) as since,
       case when k < 3 then date '2020-01-01' + (k * 400) end as until
from generate_series(1, 30) e, generate_series(1, 3) k;
create table public.room_rate as
select r as room, date '2021-01-01' + (k - 1) * 100 as d1, case when k < 4 then date '2021-01-01' + (k - 1) * 100 + 99 end as d2,
       (50 + r + k)::numeric(8,2) as tariff_val
from generate_series(1, 20) r, generate_series(1, 4) k;
create table public.contract_pt (cid int primary key, start_dt date, end_dt date);
insert into public.contract_pt select g, date '2022-01-01' + g,
       case when g % 5 < 2 then date '9999-12-31' else date '2022-01-01' + g + 30 + (g % 200) end from generate_series(1, 60) g;
create table public.ticket (tid int primary key, opened date, closed date);
insert into public.ticket select 5000 + g * 13, date '2023-01-01' + g, case when g % 10 < 3 then null else date '2023-01-01' + g + (g % 17) end
from generate_series(1, 200) g;

-- 2. версии и попытки
create table public.doc_ver as
select d as doc, v as ver, 'Title ' || d as title, 'author' || (d % 7) as author, 100 + v * 10 + d as size_kb
from generate_series(1, 40) d, generate_series(1, 3) v where v <= 1 + d % 3;
create table public.lesson as
select r as room, l as line, 'S' || ((r * l) % 7) as subject, 'T' || ((r + l * 3) % 9) as teacher
from generate_series(1, 10) r, generate_series(1, 5) l;
create table public.exam_try as
select s as student, e as exam, a as attempt, 'Exam ' || e as exam_name, 40 + (abs(hashtext(s || '-' || e || '-' || a)) % 60) as pts
from generate_series(1, 30) s, generate_series(1, 2) e, generate_series(1, 3) a where a <= 1 + (s + e) % 3;

-- 3. числа, похожие на код
create table public.ward (ward_id int primary key, ward_name text);
insert into public.ward values (1, 'Терапия'), (2, 'Хирургия'), (3, 'Неврология'), (4, 'Педиатрия');
create table public.stay (sid int primary key, ward int, score int, headcount int, seq int, status_code int, kind_c int);
insert into public.stay select g, 1 + g % 4, 1 + g % 5, 20 + g % 21, 1 + g % 12, 1 + g % 2, 1 + g % 3 from generate_series(1, 300) g;
comment on column public.stay.status_code is 'состояние: 1 — новое, 2 — закрыто';
create table public.code_dict (tbl text, code int, label text);
insert into public.code_dict values ('stay.kind_c', 1, 'плановая'), ('stay.kind_c', 2, 'срочная'), ('stay.kind_c', 3, 'повторная');

-- 4. остаток или поток
create table public.bed_day as
select w as ward, date '2024-01-01' + d as day, 30 + w * 5 + (abs(hashtext(w || '/' || d)) % 5) - 2 as occupied
from generate_series(1, 4) w, generate_series(0, 39) d;
create table public.sensor_day as
select s as sensor, date '2024-01-01' + d as day, abs(hashtext(s || '/' || d)) % 600 as active_min
from generate_series(1, 5) s, generate_series(0, 39) d;
-- выпуск по цехам за месяц держится от месяца к месяцу не хуже остатка, но это оборот; число действующих линий и запас — на дату
create table public.mart_output_month as
select date '2021-01-01' + (m || ' month')::interval as mon, w as shop_sk, 'Цех ' || w as shop_name,
  (1000 * (w / 3) + (m * 7) % 90)::numeric(12,2) as made_t, 5 + w / 4 as lines_active, (400 * (w / 3) + (m * 3) % 40)::numeric(12,2) as stock_t
from generate_series(1, 25) w, generate_series(0, 35) m;
alter table public.mart_output_month alter column mon type date;
comment on table public.mart_output_month is 'Выработка по цехам за месяц';

-- 5. несуммируемое
create table public.lab (lab_id int primary key, qty int, unit_p numeric(10,2), line_total numeric(12,2), a1 numeric(10,2), a2 int,
                         a3 numeric(12,2), temp_c numeric(4,1), pass_ratio numeric(4,3), quiz_score int, headcount int);
insert into public.lab
select g, 1 + g % 9, p, round((1 + g % 9) * p, 2), q, 1 + g % 7, round(q * (1 + g % 7), 2),
       36 + (abs(hashtext('t' || g)) % 35) / 10.0, (abs(hashtext('r' || g)) % 1000) / 1000.0, 1 + abs(hashtext('s' || g)) % 10, 20 + g % 30
from (select g, (10 + abs(hashtext('p' || g)) % 900) / 10.0 as p, (5 + abs(hashtext('q' || g)) % 700) / 10.0 as q from generate_series(1, 200) g) x;

-- 6. версии справочников: к периодам можно, к событиям нельзя
create table public.rate_card as
select 'R' || c as rcode, date '2023-01-01' + (k - 1) * 90 as d1, case when k < 3 then date '2023-01-01' + k * 90 end as d2, c * 10 + k as price_val
from generate_series(1, 25) c, generate_series(1, 3) k;
create table public.rate_use (uid int primary key, rcode text);
insert into public.rate_use select g, 'R' || (1 + g % 25) from generate_series(1, 300) g;
create table public.dim_event as
select 'E' || c as ecode, date '2023-01-01' + (abs(hashtext(c || '/' || k)) % 300) as happened, 'n' || k as note
from generate_series(1, 40) c, generate_series(1, 6) k where (c + k) % 3 <> 0;
create table public.evt_use (uid int primary key, ecode text);
insert into public.evt_use select g, 'E' || (1 + g % 40) from generate_series(1, 300) g;

-- 7. неденежные единицы
create table public.work_log (wid int primary key, duration_hours numeric(5,2), wait_min int, humidity_pct numeric(5,2),
                              distance_km numeric(8,2), mass numeric(8,2), mass_unit text, eff numeric(6,2), amount numeric(12,2));
insert into public.work_log select g, 1 + (g % 80) / 10.0, 5 + g % 55, 30 + (g % 600) / 10.0, 1 + (g % 900) / 10.0, 10 + g % 70,
       case when g % 3 = 0 then 'kg' when g % 3 = 1 then 't' else 'kg' end, 20 + (g % 500) / 10.0, 1000 + g * 7 from generate_series(1, 150) g;
comment on column public.work_log.eff is 'в градусах';
create table public.uom (uid int primary key, uname text);
insert into public.uom values (1, 'hour'), (2, 'minute'), (3, 'kg');
create table public.meas (mid int primary key, val numeric(10,2), unit_id int);
insert into public.meas select g, g * 1.5, 1 + g % 3 from generate_series(1, 120) g;

-- 8. часовой пояс
create table public.login_log (id int primary key, at_utc timestamptz, at_local timestamp, d date);
insert into public.login_log select g, timestamptz '2024-03-01 00:00+00' + g * interval '7 hours', timestamp '2024-03-01 00:00' + g * interval '7 hours',
       date '2024-03-01' + g from generate_series(1, 80) g;

-- периоды: у большинства сущностей одна строка, повторы у меньшинства; ключ не содержит начала периода
create table public.transfer as
select e as emp, 'dept' || k as dept, date '2020-01-01' + (k - 1) * 300 as since, case when k < 2 then date '2020-01-01' + 300 end as until
from generate_series(1, 100) e, generate_series(1, 2) k where k = 1 or e <= 12;
-- событие с длительностью: начало и конец почти всегда заполнены, цепочки нет
create table public.session_log (sid int primary key, user_id int, started timestamp, finished timestamp);
insert into public.session_log select g, 1 + g % 30, timestamp '2024-02-01' + g * interval '3 hours',
       timestamp '2024-02-01' + g * interval '3 hours' + (1 + abs(hashtext('s' || g)) % 90) * interval '1 minute' from generate_series(1, 150) g;
-- только имена и пустой конец, цепочки нет: различить нельзя, остаётся период с assumed
create table public.rule_cfg (rid int primary key, eff_from date, eff_to date);
insert into public.rule_cfg select g, date '2024-01-01' + g, case when g % 5 < 2 then null else date '2024-01-01' + g + 40 end from generate_series(1, 100) g;

-- попытки: меняется всё, но дата растёт вместе с номером; позиции документа — дата общая
create table public.quiz_round as
select s as student, q as quiz, r as round_no, date '2024-01-01' + q * 30 + (r - 1) * 7 + s % 5 as taken,
       abs(hashtext(s || '-' || q || '-' || r)) % 100 as result, chr(65 + abs(hashtext('m' || s || q || r)) % 5) as mark
from generate_series(1, 40) s, generate_series(1, 2) q, generate_series(1, 3) r where r <= 1 + (s + q) % 3;
create table public.doc_lines as
select d as doc, p as pos, 'I' || (abs(hashtext(d || '/' || p)) % 50) as item, 1 + abs(hashtext('q' || d || p)) % 9 as qty,
       date '2024-03-01' + d as doc_date
from generate_series(1, 40) d, generate_series(1, 4) p where p <= 1 + d % 4;
-- версия в длинном ключе: (сущность, месяц, вид, версия)
create table public.monthly_ver as
select e as entity, date '2024-01-01' + m * interval '1 month' as month, k as kind, v as ver, round((abs(hashtext('x' || e || m || k || v)) % 1000) / 10.0, 1) as val,
       timestamp '2024-04-01' + (e * 7 + m) * interval '1 hour' + v * interval '1 day' as saved
from generate_series(1, 15) e, generate_series(0, 2) m, (values ('a'), ('b')) kk(k), generate_series(1, 3) v where v <= 1 + (e + m) % 3;

-- связь: справочник с уникальным кодом ← таблица периодов с повторяющимся кодом (направление только такое)
create table public.item_dict (icode text primary key, iname text);
insert into public.item_dict select 'C' || g, 'name' || g from generate_series(1, 20) g;
create table public.item_price as
select 'C' || c as icode, date '2024-01-01' + (k - 1) * 100 as d_from, case when k < 3 then date '2024-01-01' + k * 100 end as d_to, c * 10 + k as price
from generate_series(1, 20) c, generate_series(1, 3) k;
-- границы периодов: стык «конец = начало следующего», «конец + 1 день = начало следующего», смесь, мало пар
create table public.per_excl as select e as ent, date '2024-01-01' + (k - 1) * 30 as s_from, date '2024-01-01' + k * 30 as s_to from generate_series(1, 20) e, generate_series(1, 3) k;
create table public.per_incl as select e as ent, date '2024-01-01' + (k - 1) * 30 as s_from, date '2024-01-01' + k * 30 - 1 as s_to from generate_series(1, 20) e, generate_series(1, 3) k;
create table public.per_mixed as select e as ent, date '2024-01-01' + (k - 1) * 30 as s_from, date '2024-01-01' + k * 30 - (e % 2) as s_to from generate_series(1, 20) e, generate_series(1, 3) k;
create table public.per_small as select e as ent, date '2024-01-01' + (k - 1) * 30 as s_from, date '2024-01-01' + k * 30 - 1 as s_to from generate_series(1, 3) e, generate_series(1, 3) k;
"""


@pytest.fixture
async def kdb3(pg: dict) -> AsyncIterator[str]:
    name = f"t_kn_{uuid.uuid4().hex[:12]}"
    adm = await admin(pg)
    try:
        await adm.execute(f'create database "{name}"')
    finally:
        await adm.close()
    conn = await admin(pg, name)
    try:
        await conn.execute(SCHEMA3)
        await conn.execute("analyze")
        r = pg["reader"]["user"]
        await conn.execute(f'grant connect on database "{name}" to "{r}"')
        await conn.execute(f'grant usage on schema public to "{r}"')
        await conn.execute(f'grant select on all tables in schema public to "{r}"')
    finally:
        await conn.close()
    try:
        yield name
    finally:
        adm = await admin(pg)
        try:
            await adm.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = $1", name)
            await adm.execute(f'drop database if exists "{name}"')
        finally:
            await adm.close()


@pytest.fixture
def executor3(pg: dict, kdb3: str, tmp_path) -> PostgresExecutor:
    r = pg["reader"]
    return PostgresExecutor(PostgresConfig(pg["host"], pg["port"], kdb3, r["user"], r["password"], ssl="disable"), "s", tmp_path / "res3")


# --- регрессии замера: дерево в одной таблице, версии при длинном ключе, ложная связь к таблице событий --------------------------------
SCHEMA4 = """
create table org_unit as select i as unit_id,
  case when i <= 3 then null else floor((i - 2) / 2.0)::int end as parent_unit_id, 'Unit ' || i as unit_name
  from generate_series(1, 60) g(i);
create table accrual as
  select e as emp, date '2024-01-01' + ((m - 1) * 31)::int as month, k as kind, v as ver, (e * 10 + m + v * 3)::numeric(12, 2) as amount,
    timestamp '2024-04-01 00:00:00' + (e * 1000 + m * 100 + v * 10 + (k = 'bonus')::int)::int * interval '1 minute' as updated_at,
    case when v = 1 then 'initial' else 'correction ' || (e + m + v) end as reason
  from generate_series(1, 40) e(e) cross join generate_series(1, 3) m(m) cross join (values ('base'), ('bonus')) kk(k)
  cross join generate_series(1, 3) v(v) where v <= 1 + (e + m) % 3;
create table staff as select i as emp_id, 'Person ' || i as person from generate_series(1, 40) g(i);
create table timesheet as select e as emp_id, date '2024-01-01' + d::int as work_date, (4 + (e + d) % 5)::numeric(4, 1) as hours
  from generate_series(1, 40) e(e) cross join generate_series(0, 231) d(d);
create table payroll as select i as pay_id, 1 + (i * 7) % 40 as emp_id, date '2024-02-01' + (i % 100)::int as pay_date, (1000 + i * 13)::numeric(12, 2) as pay_sum
  from generate_series(1, 150) g(i);
"""


@pytest.fixture
async def kdb4(pg: dict) -> AsyncIterator[str]:
    name = f"t_kn_{uuid.uuid4().hex[:12]}"
    adm = await admin(pg)
    try:
        await adm.execute(f'create database "{name}"')
    finally:
        await adm.close()
    conn = await admin(pg, name)
    try:
        await conn.execute(SCHEMA4)
        await conn.execute("analyze")
        r = pg["reader"]["user"]
        await conn.execute(f'grant connect on database "{name}" to "{r}"')
        await conn.execute(f'grant usage on schema public to "{r}"')
        await conn.execute(f'grant select on all tables in schema public to "{r}"')
    finally:
        await conn.close()
    try:
        yield name
    finally:
        adm = await admin(pg)
        try:
            await adm.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = $1", name)
            await adm.execute(f'drop database if exists "{name}"')
        finally:
            await adm.close()


@pytest.fixture
def executor4(pg: dict, kdb4: str, tmp_path) -> PostgresExecutor:
    r = pg["reader"]
    return PostgresExecutor(PostgresConfig(pg["host"], pg["port"], kdb4, r["user"], r["password"], ssl="disable"), "s", tmp_path / "res4")
