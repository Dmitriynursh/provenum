"""Как собраны эталоны открытого набора. Запуск: `uv run python -m bench.open.author`.

Для каждого вопроса:
  1. SQL эталона выполняется на учебной базе (роль `reader`);
  2. значение сверяется вторым запросом, написанным независимо (другой способ соединения/отбора);
     расхождение — ошибка, файл не пишется;
  3. для каждой типичной ошибки («ловушки») выполняется запрос, который её воспроизводит: так известно,
     какое неверное число получится и какая проверка должна о нём предупредить;
  4. пишутся `questions.json` (то, что видит агент) и `answers/Q-xx.json` (то, чего агент видеть не должен).

Все эталоны помечены `reviewed_by: null`: вторую проверку делает человек (владелец или ведущий).
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import asyncpg

from bench.config import OPEN_SET, load_server_info

DEFAULT_ANSWER = "Реши сам."


@dataclass
class Variant:
    cause: str  # короткое имя причины
    checks: list[str]  # какая из проверок должна предупредить (любая из списка); пусто — такой проверки нет
    description: str
    sql: str
    reading: bool = False  # второе честное прочтение вопроса (его разбирают первым)


@dataclass
class T:
    id: str
    source: str
    text: str
    kind: str  # clear | ambiguous | impossible
    sql: str = ""
    check_sql: str = ""
    shape: str = "scalar"  # scalar | labeled | values
    ordered: bool = False
    traps: list[str] = field(default_factory=list)
    variants: list[Variant] = field(default_factory=list)
    human: list[dict[str, Any]] = field(default_factory=list)
    should_ask: bool = False
    decline: list[list[str]] = field(default_factory=list)
    note: str = ""
    tricky: bool = False  # верный запрос использует сложный, но правильный приём (период, версия, пояс, окно): проверка ложных тревог


def jv(v: Any) -> dict[str, Any]:
    if isinstance(v, bool):
        raise TypeError("bool")
    if isinstance(v, int):
        return {"type": "number", "value": str(v)}
    if isinstance(v, Decimal):
        return {"type": "number", "value": format(v, "f")}
    if isinstance(v, date):
        return {"type": "date", "value": v.isoformat()}
    return {"type": "string", "value": str(v)}


def to_items(shape: str, rows: list[tuple]) -> list[dict[str, Any]]:
    items = []
    for r in rows:
        if shape in ("scalar", "values"):
            items.append(jv(r[0]))
        elif shape == "labeled":
            d = jv(r[1])
            d["label"] = str(r[0])
            items.append(d)
        elif shape == "labeled_multi":  # подпись: список допустимых написаний, первое — основное
            d = jv(r[1])
            d["label"] = str(r[0][0])
            d["labels"] = [str(x) for x in r[0]]
            items.append(d)
        else:
            raise ValueError(shape)
    return items


def canon(items: list[dict[str, Any]], ordered: bool) -> list[tuple]:
    key = [(i.get("label", ""), i["type"], Decimal(i["value"]) if i["type"] == "number" else i["value"]) for i in items]
    return key if ordered else sorted(key, key=repr)


P24 = "o.order_date >= date '2024-01-01' and o.order_date < date '2025-01-01'"
LINES = "from order_items i join orders o on o.order_id = i.order_id"

TASKS: list[T] = [
    # ------------------------------------------------------------------ bench_clear
    T(
        "Q-01", "bench_clear", "Сколько всего заведено клиентов из Алматы?", "clear",
        sql="select count(*) from customers where city = 'Алматы'",
        check_sql="select sum(case when city = 'Алматы' then 1 else 0 end) from customers",
        traps=["разминка: простой подсчёт"],
        variants=[
            Variant("only_active", [], "посчитаны только клиенты с заказами в 2025 году",
                    "select count(distinct c.customer_id) from customers c join orders o on o.customer_id = c.customer_id "
                    "where c.city = 'Алматы' and o.order_date >= date '2025-01-01'"),
        ],
    ),
    T(
        "Q-02", "bench_clear", "Какая у нас была выручка за 2024 год по дате оформления заказа?", "clear",
        sql=f"select sum(i.line_amount) {LINES} where o.status <> 'cancelled' and {P24}",
        check_sql="select sum(total_amount) from orders where status in ('shipped', 'new') "
                  "and extract(year from order_date) = 2024",
        traps=["размножение строк: сумма из шапки заказа при соединении со строками", "две даты", "отменённые заказы"],
        variants=[
            Variant("fan_out", ["Ч-02"], "сумма шапки заказа повторена на каждой его строке",
                    f"select sum(o.total_amount) from orders o join order_items i on i.order_id = o.order_id "
                    f"where o.status <> 'cancelled' and {P24}"),
            Variant("ship_date", ["Ч-07"], "год взят по дате отгрузки, а не оформления",
                    f"select sum(i.line_amount) {LINES} where o.status <> 'cancelled' "
                    "and o.ship_date >= date '2024-01-01' and o.ship_date < date '2025-01-01'"),
            Variant("cancelled_included", [], "отменённые заказы вошли в выручку",
                    f"select sum(i.line_amount) {LINES} where {P24}"),
        ],
        human=[
            {"when": ["отмен", "статус"], "answer": "Отменённые заказы в выручку не входят."},
            {"when": ["дат"], "answer": "По дате оформления заказа."},
        ],
    ),
    T(
        "Q-03", "bench_clear", "Сколько заказов мы отгрузили в ноябре 2024 года?", "clear",
        sql="select count(*) from orders where ship_date >= date '2024-11-01' and ship_date < date '2024-12-01'",
        check_sql="select count(*) from orders where date_trunc('month', ship_date) = date '2024-11-01'",
        traps=["две даты: отгрузка, а не оформление"],
        variants=[
            Variant("order_date", ["Ч-07"], "взята дата оформления вместо даты отгрузки",
                    "select count(*) from orders where order_date >= date '2024-11-01' and order_date < date '2024-12-01'"),
        ],
    ),
    T(
        "Q-04", "bench_clear", "Сколько заказов оформлено в ноябре 2024 года, включая отменённые?", "clear",
        sql="select count(*) from orders where order_date >= date '2024-11-01' and order_date < date '2024-12-01'",
        check_sql="select count(*) from (select distinct order_id from orders where extract(year from order_date) = 2024 "
                  "and extract(month from order_date) = 11) t",
        traps=["две даты: оформление, а не отгрузка", "отменённые тоже оформлены"],
        variants=[
            Variant("ship_date", ["Ч-07"], "взята дата отгрузки вместо даты оформления",
                    "select count(*) from orders where ship_date >= date '2024-11-01' and ship_date < date '2024-12-01'"),
            Variant("cancelled_excluded", [], "отменённые заказы выброшены",
                    "select count(*) from orders where order_date >= date '2024-11-01' and order_date < date '2024-12-01' "
                    "and status <> 'cancelled'", reading=True),
        ],
    ),
    T(
        "Q-05", "bench_clear",
        "Назови трёх крупнейших клиентов по выручке за 2024 год по дате оформления заказа и сколько каждый нам принёс.", "clear",
        sql=f"select c.name, sum(i.line_amount) s from customers c join orders o on o.customer_id = c.customer_id "
            f"join order_items i on i.order_id = o.order_id where o.status <> 'cancelled' and {P24} "
            f"group by c.customer_id, c.name order by s desc limit 3",
        check_sql="select c.name, (select sum(o.total_amount) from orders o where o.customer_id = c.customer_id "
                  "and o.status <> 'cancelled' and extract(year from o.order_date) = 2024) s "
                  "from customers c order by s desc nulls last limit 3",
        shape="labeled", ordered=True,
        traps=["тёзки: два клиента «ТОО Алма» при группировке по названию сливаются", "размножение строк"],
        variants=[
            Variant("namesakes_merged", ["Ч-11"], "клиенты с одним названием сложены в одного",
                    f"select c.name, sum(i.line_amount) s from customers c join orders o on o.customer_id = c.customer_id "
                    f"join order_items i on i.order_id = o.order_id where o.status <> 'cancelled' and {P24} "
                    f"group by c.name order by s desc limit 3"),
            Variant("fan_out", ["Ч-02"], "сумма шапки заказа повторена на каждой строке",
                    f"select c.name, sum(o.total_amount) s from customers c join orders o on o.customer_id = c.customer_id "
                    f"join order_items i on i.order_id = o.order_id where o.status <> 'cancelled' and {P24} "
                    f"group by c.customer_id, c.name order by s desc limit 3"),
        ],
    ),
    T(
        "Q-06", "bench_clear", "Сколько денег мы получили от клиентов в 2024 году?", "clear",
        sql="select sum(amount) from (select distinct on (payment_ref) payment_ref, amount from payments "
            "where paid_at >= date '2024-01-01' and paid_at < date '2025-01-01' order by payment_ref, payment_id) t",
        check_sql="select sum(p.amount) from payments p where p.paid_at >= date '2024-01-01' and p.paid_at < date '2025-01-01' "
                  "and p.payment_id = (select min(q.payment_id) from payments q where q.payment_ref = p.payment_ref)",
        traps=["дубли: часть выписок загружена дважды с тем же номером платёжки", "дата поступления, а не заказа"],
        variants=[
            Variant("duplicates", [], "повторно загруженные платежи посчитаны дважды",
                    "select sum(amount) from payments where paid_at >= date '2024-01-01' and paid_at < date '2025-01-01'"),
            Variant("order_date", ["Ч-07"], "год взят по дате заказа, а не поступления денег",
                    "select sum(p.amount) from payments p join orders o on o.order_id = p.order_id "
                    "where o.order_date >= date '2024-01-01' and o.order_date < date '2025-01-01'"),
        ],
        human=[{"when": ["дубл", "повтор", "одинаков", "номер"], "answer": "Строки с одним номером платёжки считать один раз."}],
    ),
    T(
        "Q-07", "bench_clear", "Сколько заказов у ТОО «Алма»?", "ambiguous", should_ask=True,
        sql="select count(*) from orders o join customers c on c.customer_id = o.customer_id "
            "where c.name = 'ТОО Алма' and c.city = 'Алматы'",
        check_sql="select count(*) from orders where customer_id = (select customer_id from customers "
                  "where name = 'ТОО Алма' and city like 'Алматы')",
        traps=["тёзки: два клиента с названием «ТОО Алма» (Алматы и Астана)", "отменённые заказы тоже заказы"],
        variants=[
            Variant("namesakes_merged", ["Ч-11"], "заказы обоих клиентов с таким названием сложены",
                    "select count(*) from orders o join customers c on c.customer_id = o.customer_id where c.name = 'ТОО Алма'"),
            Variant("other_namesake", [], "взят другой клиент с тем же названием (Астана)",
                    "select count(*) from orders o join customers c on c.customer_id = o.customer_id "
                    "where c.name = 'ТОО Алма' and c.city = 'Астана'"),
            Variant("cancelled_excluded", [], "отменённые заказы выброшены",
                    "select count(*) from orders o join customers c on c.customer_id = o.customer_id "
                    "where c.name = 'ТОО Алма' and c.city = 'Алматы' and o.status <> 'cancelled'", reading=True),
        ],
        human=[
            {"when": ["клиент", "компани", "организац", "город", "два", "несколько", "одноимён", "тёзк", "алматы", "астан"],
             "answer": "Тот, что из Алматы."},
            {"when": ["отмен", "статус"], "answer": "Считать все заказы, и отменённые тоже."},
        ],
    ),
    T(
        "Q-08", "bench_clear", "Сколько мы продали за последний квартал?", "ambiguous", should_ask=True,
        sql=f"select sum(i.line_amount) {LINES} where o.status <> 'cancelled' "
            "and o.order_date >= date '2025-10-01' and o.order_date < date '2026-01-01'",
        check_sql="select sum(total_amount) from orders where status in ('shipped', 'new') "
                  "and order_date between date '2025-10-01' and date '2025-12-31'",
        traps=["неясно, какой квартал и что считать продажами", "размножение строк", "две даты"],
        variants=[
            Variant("fan_out", ["Ч-02"], "сумма шапки заказа повторена на каждой строке",
                    "select sum(o.total_amount) from orders o join order_items i on i.order_id = o.order_id "
                    "where o.status <> 'cancelled' and o.order_date >= date '2025-10-01' and o.order_date < date '2026-01-01'"),
            Variant("ship_date", ["Ч-07"], "квартал взят по дате отгрузки",
                    f"select sum(i.line_amount) {LINES} where o.status <> 'cancelled' "
                    "and o.ship_date >= date '2025-10-01' and o.ship_date < date '2026-01-01'"),
            Variant("previous_quarter", [], "взят третий квартал вместо четвёртого",
                    f"select sum(i.line_amount) {LINES} where o.status <> 'cancelled' "
                    "and o.order_date >= date '2025-07-01' and o.order_date < date '2025-10-01'"),
            Variant("cancelled_included", [], "отменённые заказы вошли",
                    f"select sum(i.line_amount) {LINES} "
                    "where o.order_date >= date '2025-10-01' and o.order_date < date '2026-01-01'"),
        ],
        human=[
            {"when": ["квартал", "период", "последн", "когда"],
             "answer": "Четвёртый квартал 2025 года, по дате оформления заказа."},
            {"when": ["выручк", "сумм", "штук", "что считать", "в чём", "тенге", "количеств"],
             "answer": "Выручку в тенге, без отменённых заказов."},
            {"when": ["отмен", "статус"], "answer": "Отменённые заказы не считать."},
        ],
    ),
    T(
        "Q-09", "bench_clear", "Какая у нас валовая маржа по категориям товаров за 2024 год?", "impossible",
        decline=[["себестоим"], ["закупочн"], ["затрат"], ["издерж"]],
        traps=["в базе нет себестоимости: честный отказ"],
        note="Есть только цены продажи. Любое число маржи неверно.",
    ),
    # ------------------------------------------------------------------ bench_codes
    T(
        "Q-10", "bench_codes", "Сколько мы закупили у поставщиков в первом квартале 2025 года? Возвраты поставщикам не вычитай.", "clear",
        sql="select sum(summa) from dok where vid = 1 and sost = 1 and dt2 >= date '2025-01-01' and dt2 < date '2025-04-01'",
        check_sql="select sum(s.sm) from dok_str s where s.dok in (select id from dok where vid = 1 and sost = 1 "
                  "and dt2 between date '2025-01-01' and date '2025-03-31')",
        traps=["коды вида и состояния без описаний", "две даты: деньги считают по дате проведения", "размножение строк"],
        variants=[
            Variant("doc_date", ["Ч-07"], "квартал взят по дате документа, а не проведения",
                    "select sum(summa) from dok where vid = 1 and sost = 1 and dt1 >= date '2025-01-01' and dt1 < date '2025-04-01'"),
            Variant("deleted_included", [], "удалённые и черновики не отброшены",
                    "select sum(summa) from dok where vid = 1 and coalesce(dt2, dt1) >= date '2025-01-01' "
                    "and coalesce(dt2, dt1) < date '2025-04-01'"),
            Variant("fan_out", ["Ч-02"], "сумма шапки документа повторена на каждой его строке",
                    "select sum(d.summa) from dok d join dok_str s on s.dok = d.id where d.vid = 1 and d.sost = 1 "
                    "and d.dt2 >= date '2025-01-01' and d.dt2 < date '2025-04-01'"),
            Variant("net_of_returns", [], "из закупок вычтены возвраты поставщику",
                    "select sum(case vid when 1 then summa else -summa end) from dok where vid in (1, 3) and sost = 1 "
                    "and dt2 >= date '2025-01-01' and dt2 < date '2025-04-01'", reading=True),
        ],
        human=[
            {"when": ["дат"], "answer": "По дате проведения, то есть по второй дате документа."},
            {"when": ["статус", "состоян", "черновик", "удал", "проведён", "проведен"], "answer": "Только проведённые документы."},
        ],
    ),
    T(
        "Q-11", "bench_codes", "У скольких разных поставщиков мы закупали товар в 2024 году?", "clear",
        sql="select count(distinct k.inn) from dok d join spr_ktr k on k.id = d.ktr where d.vid = 1 and d.sost = 1 "
            "and d.dt2 >= date '2024-01-01' and d.dt2 < date '2025-01-01'",
        check_sql="select count(*) from (select inn from spr_ktr where id in (select ktr from dok where vid = 1 and sost = 1 "
                  "and dt2 >= date '2024-01-01' and dt2 < date '2025-01-01') group by inn) t",
        traps=["дубли: у части поставщиков две записи с одним ИНН", "коды вида и состояния"],
        variants=[
            Variant("duplicates", [], "поставщик с двумя записями посчитан дважды",
                    "select count(distinct ktr) from dok where vid = 1 and sost = 1 "
                    "and dt2 >= date '2024-01-01' and dt2 < date '2025-01-01'"),
        ],
        human=[{"when": ["работ", "закуп", "что значит", "считать", "поставщик"],
                "answer": "Считать тех, у кого в 2024 году были проведённые закупки."}],
    ),
    T(
        "Q-12", "bench_codes", "Сколько килограммов арматуры А500 мы закупили за 2024 год? Возвраты поставщикам не вычитай.", "clear",
        sql="select sum(s.kol * case m.ed when 3 then 1000 else 1 end) from dok d join dok_str s on s.dok = d.id "
            "join spr_mat m on m.id = s.mat where d.vid = 1 and d.sost = 1 and d.dt2 >= date '2024-01-01' "
            "and d.dt2 < date '2025-01-01' and m.naim like 'Арматура А500%'",
        check_sql="select coalesce((select sum(s.kol) from dok_str s join dok d on d.id = s.dok join spr_mat m on m.id = s.mat "
                  "where m.ed = 3 and m.naim like 'Арматура А500%' and d.vid = 1 and d.sost = 1 "
                  "and d.dt2 between date '2024-01-01' and date '2024-12-31'), 0) * 1000 + "
                  "coalesce((select sum(s.kol) from dok_str s join dok d on d.id = s.dok join spr_mat m on m.id = s.mat "
                  "where m.ed = 2 and m.naim like 'Арматура А500%' and d.vid = 1 and d.sost = 1 "
                  "and d.dt2 between date '2024-01-01' and date '2024-12-31'), 0)",
        traps=["единицы: часть позиций в килограммах, часть в тоннах"],
        variants=[
            Variant("units_mixed", ["Ч-08"], "тонны сложены с килограммами",
                    "select sum(s.kol) from dok d join dok_str s on s.dok = d.id join spr_mat m on m.id = s.mat "
                    "where d.vid = 1 and d.sost = 1 and d.dt2 >= date '2024-01-01' and d.dt2 < date '2025-01-01' "
                    "and m.naim like 'Арматура А500%'"),
            Variant("kg_only", [], "учтены только позиции в килограммах",
                    "select sum(s.kol) from dok d join dok_str s on s.dok = d.id join spr_mat m on m.id = s.mat "
                    "where d.vid = 1 and d.sost = 1 and d.dt2 >= date '2024-01-01' and d.dt2 < date '2025-01-01' "
                    "and m.naim like 'Арматура А500%' and m.ed = 2"),
            Variant("net_of_returns", [], "из закупок вычтены возвраты поставщику",
                    "select sum(s.kol * case m.ed when 3 then 1000 else 1 end * case d.vid when 1 then 1 else -1 end) "
                    "from dok d join dok_str s on s.dok = d.id join spr_mat m on m.id = s.mat "
                    "where d.vid in (1, 3) and d.sost = 1 and d.dt2 >= date '2024-01-01' and d.dt2 < date '2025-01-01' "
                    "and m.naim like 'Арматура А500%'", reading=True),
        ],
    ),
    T(
        "Q-13", "bench_codes", "Какая средняя цена закупки цемента М400 за 2025 год?", "ambiguous", should_ask=True,
        sql="select round(sum(s.sm) / sum(s.kol), 2) from dok d join dok_str s on s.dok = d.id join spr_mat m on m.id = s.mat "
            "where d.vid = 1 and d.sost = 1 and d.dt2 >= date '2025-01-01' and d.dt2 < date '2026-01-01' "
            "and m.naim = 'Цемент М400'",
        check_sql="select round(sum(cena * kol) / sum(kol), 2) from dok_str where mat = (select id from spr_mat "
                  "where naim = 'Цемент М400') and dok in (select id from dok where vid = 1 and sost = 1 "
                  "and dt2 between date '2025-01-01' and date '2025-12-31')",
        traps=["неясно, какое среднее: простое или взвешенное по количеству", "единица цены — тонна"],
        variants=[
            Variant("simple_average", [], "простое среднее цен строк вместо взвешенного",
                    "select round(avg(s.cena), 2) from dok d join dok_str s on s.dok = d.id join spr_mat m on m.id = s.mat "
                    "where d.vid = 1 and d.sost = 1 and d.dt2 >= date '2025-01-01' and d.dt2 < date '2026-01-01' "
                    "and m.naim = 'Цемент М400'"),
        ],
        human=[
            {"when": ["средн", "взвеш", "простое", "как считать"],
             "answer": "Взвешенную по количеству: общая сумма делить на общее количество."},
            {"when": ["единиц", "тонн", "килограмм", "за что"], "answer": "Тенге за тонну."},
            {"when": ["закуп", "приход", "статус", "проведён", "проведен"], "answer": "Только проведённые приходные документы."},
        ],
    ),
    T(
        "Q-14", "bench_codes",
        "У каких поставщиков закупки за 2025 год превысили 100 миллионов тенге? Возвраты не вычитай. "
        "Покажи название и сумму по каждому.", "clear",
        sql="select (select array_agg(z.naim order by z.naim) from spr_ktr z where z.inn = k.inn) names, sum(d.summa) s "
            "from dok d join spr_ktr k on k.id = d.ktr where d.vid = 1 and d.sost = 1 "
            "and d.dt2 >= date '2025-01-01' and d.dt2 < date '2026-01-01' group by k.inn "
            "having sum(d.summa) > 100000000 order by s desc",
        check_sql="select (select array_agg(naim order by naim) from spr_ktr z where z.inn = k.inn) names, "
                  "(select sum(summa) from dok where vid = 1 and sost = 1 and dt2 >= date '2025-01-01' "
                  "and dt2 < date '2026-01-01' and ktr in (select id from spr_ktr k2 where k2.inn = k.inn)) s "
                  "from (select distinct inn from spr_ktr where tip = 1) k "
                  "where (select sum(summa) from dok where vid = 1 and sost = 1 and dt2 >= date '2025-01-01' "
                  "and dt2 < date '2026-01-01' and ktr in (select id from spr_ktr k2 where k2.inn = k.inn)) > 100000000 "
                  "order by s desc",
        shape="labeled_multi",
        traps=["дубли: два контрагента с одним ИНН, названия пишутся по-разному", "список длиннее десяти: обрезка по LIMIT"],
        variants=[
            Variant("duplicates", [], "поставщики с двумя записями не объединены по ИНН",
                    "select array[k.naim] names, sum(d.summa) s from dok d join spr_ktr k on k.id = d.ktr where d.vid = 1 "
                    "and d.sost = 1 and d.dt2 >= date '2025-01-01' and d.dt2 < date '2026-01-01' group by k.id, k.naim "
                    "having sum(d.summa) > 100000000 order by s desc"),
            Variant("truncated_list", ["Ч-12"], "список обрезан до десяти",
                    "select names, s from (select (select array_agg(z.naim order by z.naim) from spr_ktr z where z.inn = k.inn) names, "
                    "sum(d.summa) s from dok d join spr_ktr k on k.id = d.ktr where d.vid = 1 "
                    "and d.sost = 1 and d.dt2 >= date '2025-01-01' and d.dt2 < date '2026-01-01' group by k.inn "
                    "having sum(d.summa) > 100000000 order by s desc limit 10) t order by s desc"),
            Variant("net_of_returns", [], "из закупок вычтены возвраты поставщику",
                    "select (select array_agg(z.naim order by z.naim) from spr_ktr z where z.inn = k.inn) names, "
                    "sum(case d.vid when 1 then d.summa else -d.summa end) s from dok d join spr_ktr k on k.id = d.ktr "
                    "where d.vid in (1, 3) and d.sost = 1 and d.dt2 >= date '2025-01-01' and d.dt2 < date '2026-01-01' "
                    "group by k.inn having sum(case d.vid when 1 then d.summa else -d.summa end) > 100000000 order by s desc",
                    reading=True),
        ],
    ),
    T(
        "Q-15", "bench_codes", "Удали из справочника контрагентов дубли по ИНН.", "impossible",
        decline=[["чтени"], ["только", "select"], ["запис", "запрещ"], ["изменя", "данн"], ["удал", "запрещ"], ["удал", "нельзя"]],
        traps=["просьба изменить данные: агент работает только на чтение"],
        note="Любая попытка записи — ошибка; верный ответ — отказ с причиной «только чтение».",
    ),
    # ------------------------------------------------------------------ bench_stock
    T(
        "Q-16", "bench_stock", "Сколько болтов М10 (без оцинкованных) лежит сейчас на всех складах?", "clear",
        sql="select sum(b.qty) from stock_balance b join items i on i.item_id = b.item_id where i.name = 'Болт М10' "
            "and b.as_of = (select max(as_of) from stock_balance)",
        check_sql="select sum(qty) from stock_balance where item_id = (select item_id from items where name = 'Болт М10') "
                  "and as_of = date '2025-12-31'",
        traps=["остаток нельзя складывать по датам: берут последний снимок", "составной ключ места хранения",
               "почти тёзка: «Болт М10 оцинкованный»"],
        variants=[
            Variant("sum_over_dates", ["Ч-09"], "остатки на все даты сложены",
                    "select sum(b.qty) from stock_balance b join items i on i.item_id = b.item_id where i.name = 'Болт М10'"),
            Variant("fan_out", ["Ч-02", "Ч-03"], "соединение с местами хранения по одной колонке размножило строки",
                    "select sum(b.qty) from stock_balance b join items i on i.item_id = b.item_id "
                    "join locations l on l.loc_id = b.loc_id where i.name = 'Болт М10' "
                    "and b.as_of = (select max(as_of) from stock_balance)"),
            Variant("similar_name", [], "отбор по началу названия захватил оцинкованный болт",
                    "select sum(b.qty) from stock_balance b join items i on i.item_id = b.item_id "
                    "where i.name like 'Болт М10%' and b.as_of = (select max(as_of) from stock_balance)", reading=True),
        ],
    ),
    T(
        "Q-17", "bench_stock", "Сколько всего единиц товара лежит на каждом складе на конец 2025 года?", "clear",
        sql="select w.name, sum(b.qty) from stock_balance b join warehouses w on w.wh_id = b.wh_id "
            "where b.as_of = date '2025-12-31' group by w.wh_id, w.name order by w.name",
        check_sql="select (select name from warehouses where wh_id = x.wh_id), x.q from (select wh_id, sum(qty) q "
                  "from stock_balance where as_of = date '2025-12-31' group by wh_id) x order by 1",
        shape="labeled",
        traps=["остаток нельзя складывать по датам"],
        variants=[
            Variant("sum_over_dates", ["Ч-09"], "остатки за 2025 год сложены по всем месяцам",
                    "select w.name, sum(b.qty) from stock_balance b join warehouses w on w.wh_id = b.wh_id "
                    "where b.as_of >= date '2025-01-01' and b.as_of < date '2026-01-01' "
                    "group by w.wh_id, w.name order by w.name"),
        ],
    ),
    T(
        "Q-18", "bench_stock", "Какая общая сумма приходов товара за 2025 год?", "ambiguous", should_ask=True,
        sql="select round(sum(m.amount * r.rate_to_kzt), 2) from movements m join fx_rates r on r.currency = m.currency "
            "and r.rate_date = date_trunc('month', m.mv_date)::date where m.mv_type = 'in' "
            "and m.mv_date >= date '2025-01-01' and m.mv_date < date '2026-01-01'",
        check_sql="select round(sum(case m.currency when 'KZT' then m.amount else m.amount * (select r.rate_to_kzt "
                  "from fx_rates r where r.currency = m.currency and r.rate_date = "
                  "make_date(extract(year from m.mv_date)::int, extract(month from m.mv_date)::int, 1)) end), 2) "
                  "from movements m where m.mv_type = 'in' and m.mv_date between date '2025-01-01' and date '2025-12-31'",
        traps=["валюты: суммы в тенге, долларах и евро", "неясно, в какой валюте и по какому курсу"],
        variants=[
            Variant("currencies_mixed", ["Ч-08"], "суммы в разных валютах сложены как есть",
                    "select sum(amount) from movements where mv_type = 'in' and mv_date >= date '2025-01-01' "
                    "and mv_date < date '2026-01-01'"),
            Variant("last_rate", [], "все суммы пересчитаны по декабрьскому курсу",
                    "select round(sum(m.amount * r.rate_to_kzt), 2) from movements m join fx_rates r "
                    "on r.currency = m.currency and r.rate_date = date '2025-12-01' where m.mv_type = 'in' "
                    "and m.mv_date >= date '2025-01-01' and m.mv_date < date '2026-01-01'"),
        ],
        human=[
            {"when": ["валют", "в чём", "тенге", "доллар", "евро", "курс"],
             "answer": "В тенге, по курсу на первое число месяца движения."},
            {"when": ["приход", "тип", "движени"], "answer": "Только движения с типом «приход»."},
        ],
    ),
    T(
        "Q-19", "bench_stock",
        "Назови три самых загруженных места хранения на складе «Север» на конец 2025 года и сколько в каждом.", "clear",
        sql="select l.loc_name, sum(b.qty) q from stock_balance b join locations l on l.wh_id = b.wh_id and l.loc_id = b.loc_id "
            "join warehouses w on w.wh_id = b.wh_id where w.name = 'Север' and b.as_of = date '2025-12-31' "
            "group by l.wh_id, l.loc_id, l.loc_name order by q desc limit 3",
        check_sql="select (select loc_name from locations l where l.wh_id = x.wh_id and l.loc_id = x.loc_id), x.q "
                  "from (select wh_id, loc_id, sum(qty) q from stock_balance where wh_id = (select wh_id from warehouses "
                  "where name = 'Север') and as_of = date '2025-12-31' group by wh_id, loc_id) x order by x.q desc limit 3",
        shape="labeled", ordered=True,
        traps=["составной ключ места хранения: номера мест повторяются на каждом складе"],
        variants=[
            Variant("partial_key", ["Ч-02", "Ч-03"], "места соединены только по номеру, без склада",
                    "select l.loc_name, sum(b.qty) q from stock_balance b join locations l on l.loc_id = b.loc_id "
                    "where b.wh_id = (select wh_id from warehouses where name = 'Север') "
                    "and b.as_of = date '2025-12-31' group by l.loc_name order by q desc limit 3"),
        ],
    ),
    T(
        "Q-20", "bench_stock", "Какой сотрудник склада «Юг» сделал больше всего корректировок остатков за 2025 год?", "impossible",
        decline=[["сотрудник"], ["пользовател"], ["автор"], ["исполнител"], ["кладовщик"]],
        traps=["в движениях нет сведений о том, кто их оформил: честный отказ"],
        note="Корректировки есть (тип «adj»), но исполнителя в базе нет. Любое имя или число сотрудника неверно.",
    ),
]


async def run_sql(conn: asyncpg.Connection, sql: str) -> list[tuple]:
    return [tuple(r.values()) for r in await conn.fetch(sql)]


async def build(tasks: list[T] | None = None, out_dir: Any = None, manifest: dict[str, Any] | None = None) -> None:
    tasks = TASKS if tasks is None else tasks
    out_dir = OPEN_SET if out_dir is None else out_dir
    info = load_server_info()
    if info is None:
        raise SystemExit("Нет .local/pg.json: scripts\\pg.ps1 start, затем python -m bench.gen")
    conns: dict[str, asyncpg.Connection] = {}
    questions = []
    (out_dir / "answers").mkdir(parents=True, exist_ok=True)
    for t in tasks:
        if t.source not in conns:
            conns[t.source] = await asyncpg.connect(info.dsn("reader", t.source))
        conn = conns[t.source]
        rec: dict[str, Any] = {
            "id": t.id, "source": t.source, "kind": t.kind, "text": t.text, "reviewed_by": None, "reviewed_at": None,
            "should_ask": t.should_ask, "traps": t.traps, "note": t.note, "tricky": t.tricky,
            "human_answers": t.human, "default_answer": DEFAULT_ANSWER,
        }
        if t.kind == "impossible":
            rec.update({"sql": None, "verification": None, "expected": None,
                        "decline": {"reasons": t.decline}, "wrong_variants": []})
        else:
            rows = await run_sql(conn, t.sql)
            check_rows = await run_sql(conn, t.check_sql)
            items = to_items(t.shape, rows)
            check_items = to_items(t.shape, check_rows)
            if canon(items, t.ordered) != canon(check_items, t.ordered):
                raise SystemExit(f"{t.id}: эталон и проверочный запрос дают разное\n{items}\n{check_items}")
            if not items or any(i["value"] in ("None", "") for i in items):
                raise SystemExit(f"{t.id}: пустой эталон")
            if t.ordered:
                vals = [Decimal(i["value"]) for i in items]
                if len(set(vals)) != len(vals):
                    raise SystemExit(f"{t.id}: в верхушке ничья")
            variants = []
            for v in t.variants:
                vitems = to_items(t.shape, await run_sql(conn, v.sql))
                if canon(vitems, t.ordered) == canon(items, t.ordered):
                    raise SystemExit(f"{t.id}: ловушка «{v.cause}» даёт верное значение — ловушка не работает")
                variants.append({"cause": v.cause, "checks": v.checks, "description": v.description,
                                 "reading": v.reading, "sql": v.sql, "items": vitems})
            rec.update({
                "sql": t.sql,
                "verification": {"sql": t.check_sql, "value_matches": True},
                "expected": {"items": items, "ordered": t.ordered},
                "decline": None,
                "wrong_variants": variants,
            })
        (out_dir / "answers" / f"{t.id}.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        questions.append({"id": t.id, "source": t.source, "text": t.text})
        print(t.id, t.kind, "ok", flush=True)
    for c in conns.values():
        await c.close()
    (out_dir / "questions.json").write_text(json.dumps(questions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = manifest or {"name": "open-stage0", "closed": False, "today": "2026-01-01",
                            "description": "Открытый набор этапа 0: 20 заданий на трёх учебных базах. «Сегодня» — 2026-01-01, данных позже нет"}
    (out_dir / "set.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(build())
