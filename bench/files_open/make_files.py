"""Открытый набор «грязных» файлов: то, что приносит человек. Детерминированно (одно зерно). Правильные ответы — truth.json.

Запуск: python bench/files_open/make_files.py  (пишет files/*.csv и truth.json рядом).
Тем не продажи: кадры, клиника, школа, логистика, финансы, энергия, библиотека, производство, погода.
Ловушки: повторная выгрузка с перекрытием; два файла за соседние месяцы; справочник с разным написанием одного имени; пустые и «н/д»;
дата текстом в части строк; суммы с разными валютами в одной колонке; строка «Итого» внутри данных; накопленный итог рядом с оборотом;
номер с ведущими нулями в одном файле и без них в другом; один ко многим между файлами; маленькие файлы; случайный ключ-мера.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "files"
rnd = random.Random(20261226)


def write(name: str, header: list[str], rows: list[list]) -> None:
    OUT.mkdir(exist_ok=True)
    with (OUT / name).open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def d(base: dt.date, n: int) -> dt.date:
    return base + dt.timedelta(days=n)


truth: dict[str, dict] = {}

# --- кадры ---------------------------------------------------------------------------------------------------------
depts = [(1, "Отдел продаж"), (2, "отдел продаж"), (3, "ОТДЕЛ ПРОДАЖ "), (4, "Бухгалтерия"), (5, "ИТ"), (6, "Склад"), (7, "Юристы"), (8, "Кадры")]
write("departments.csv", ["dept_id", "dept_name"], [list(x) for x in depts])
truth["departments"] = {
    "theme": "кадры, справочник с разным написанием одного имени",
    "grain": ["dept_id"],
    "keys_forbidden_verified": [["dept_name"]],  # три написания одного отдела: уникальность строки не доказывает уникальность по смыслу
}
emps = []
for i in range(1, 241):
    emps.append([f"{i:05d}", f"Сотрудник {i}", rnd.randint(1, 8), d(dt.date(2015, 1, 1), rnd.randrange(3000)), round(rnd.uniform(150000, 900000), 2)])
write("employees.csv", ["tab_no", "fio", "dept_id", "hired", "salary"], emps)
truth["employees"] = {
    "theme": "кадры, номер с ведущими нулями",
    "grain": ["tab_no"],
    "relations": [["dept_id", "departments"]],
    "main_date": "hired",
    "tab_no_is_text": True,
}
apr_rows: list[list] = []
for mon, (y, m) in (("03", (2024, 3)), ("04", (2024, 4))):
    rows = []
    for e in range(1, 61):
        for day in range(1, 29):
            if rnd.random() < 0.8:
                rows.append([f"{e:05d}", dt.date(y, m, day), round(rnd.choice([4, 6, 7.5, 8, 8, 8, 10]), 1)])
    write(f"timesheet_2024_{mon}.csv", ["tab_no", "work_date", "hours"], rows)
    if mon == "04":
        apr_rows = rows
same = [r for r in apr_rows if r[1].day <= 20]
extra = [[f"{e:05d}", dt.date(2024, 4, dd), 8.0] for e in range(1, 31) for dd in (21, 22) if not any(r[0] == f"{e:05d}" and r[1].day == dd for r in apr_rows)]
write("timesheet_2024_04_reexport.csv", ["tab_no", "work_date", "hours"], same + extra)
truth["timesheet_2024_04_reexport"] = {"theme": "кадры, повторная выгрузка апреля с перекрытием", "grain": ["tab_no", "work_date"], "main_date": "work_date",
                                      "sibling_overlap": {"with": "timesheet_2024_04", "rows": len(same)}, "relations": [["tab_no", "employees"]]}
truth["timesheet_2024_03"] = {"theme": "кадры, табель, соседние месяцы", "grain": ["tab_no", "work_date"], "main_date": "work_date",
                              "sibling_with": "timesheet_2024_04", "relations": [["tab_no", "employees"]]}
truth["timesheet_2024_04"] = {"theme": "кадры, табель, соседние месяцы", "grain": ["tab_no", "work_date"], "main_date": "work_date",
                              "sibling_with": "timesheet_2024_03", "relations": [["tab_no", "employees"]]}

# --- клиника: повторная выгрузка, нули в номере ---------------------------------------------------------------------------
pats = [[f"{p:06d}", f"Пациент {p}", d(dt.date(1950, 1, 1), rnd.randrange(25000))] for p in range(1, 121)]
write("patients.csv", ["patient_no", "name", "birth"], pats)
truth["patients"] = {"theme": "клиника, номер с ведущими нулями, дата рождения", "grain": ["patient_no"], "no_main_date": True}
visits = []
for v in range(1, 301):
    visits.append([v, str(rnd.randint(1, 120)), d(dt.date(2024, 1, 1), rnd.randrange(200)), rnd.choice(["Иванов", "Петров", "Сидорова", "Ким"]), rnd.choice([5000, 7000, 12000, 15000])])
visits += [list(r) for r in visits[275:300]]  # повторная выгрузка с перекрытием: 25 строк целиком дважды
write("visits.csv", ["visit_id", "patient_no", "visit_date", "doctor", "fee"], visits)
truth["visits"] = {
    "theme": "клиника, повторная выгрузка",
    "grain": None,
    "duplicate_rows": 25,
    "main_date": "visit_date",
    "keys_forbidden_verified": [["visit_id"]],
    # номера пациентов без нулей, в справочнике с нулями: соединение «как есть» не сходится
    "relations_forbidden_verified": [["patient_no", "patients"]],
    "relations_assumed_normalized": [["patient_no", "patients"]],  # совпадает после нулей слева: предположение, вопрос человеку
}

# --- школа: итого внутри данных, дата текстом -------------------------------------------------------------------------------
studs = [[s, f"Ученик {s}", rnd.choice(["7А", "7Б", "8А"])] for s in range(1, 13)]
write("students.csv", ["student_id", "full_name", "class"], studs)
truth["students"] = {"theme": "школа, маленький файл на 12 строк", "grain": ["student_id"], "small_file": True}
grades = []
for s in range(1, 13):
    for subj in ("math", "lit", "phys"):
        for a in range(1, rnd.randint(2, 4)):
            day = d(dt.date(2024, 9, 2), rnd.randrange(80))
            shown = day.strftime("%d.%m.%Y") if rnd.random() < 0.25 else day.isoformat()
            grades.append([s, subj, a, shown, round(rnd.uniform(2, 5), 1)])
grades.append(["Итого", "", "", "", round(sum(g[4] for g in grades), 1)])
write("grades.csv", ["student_id", "subject", "attempt", "taken", "score"], grades)
truth["grades"] = {"theme": "школа, попытки, «Итого» внутри данных, дата частью текстом", "grain": ["student_id", "subject", "attempt"],
                   "total_row_inside": True, "relations": [["student_id", "students"]], "main_date": "taken"}

# --- логистика: валюты в одной колонке, накопленный итог ---------------------------------------------------------------------------
ships = []
for sid in range(1, 201):
    cur = rnd.choice(["KZT", "KZT", "KZT", "USD", "EUR"])
    amount = rnd.randrange(1000, 90000) if cur == "KZT" else rnd.randrange(20, 900)
    ships.append([sid, d(dt.date(2024, 5, 1), rnd.randrange(120)), rnd.choice(["Алматы-Астана", "Астана-Шымкент", "Алматы-Актау"]),
                  f"{amount} {cur}", round(rnd.uniform(10, 5000) + sid / 1000, 3)])
write("shipments.csv", ["shipment_id", "ship_date", "route", "amount", "weight_kg"], ships)
truth["shipments"] = {"theme": "логистика, суммы в разных валютах в одной колонке, случайный ключ-мера weight_kg",
                      "grain": ["shipment_id"], "keys_forbidden_verified": [["weight_kg"], ["amount"]], "mixed_currency_column": "amount", "main_date": "ship_date"}
vol, cum, rows = 0.0, 0.0, []
for i in range(120):
    v = round(rnd.uniform(50, 300), 1)
    cum += v
    rows.append([d(dt.date(2024, 1, 1), i), v, round(cum, 1)])
write("daily_volume.csv", ["day", "volume", "cum_volume"], rows)
truth["daily_volume"] = {"theme": "логистика, накопленный итог рядом с оборотом", "grain": ["day"], "main_date": "day", "nonadditive": ["cum_volume"],
                         "keys_forbidden_verified": [["volume"], ["cum_volume"]]}

# --- финансы: пусто, «н/д», «Итого» ---------------------------------------------------------------------------------------------
led = []
for i in range(1, 181):
    debit = "" if rnd.random() < 0.4 else (round(rnd.uniform(1000, 90000), 2) if rnd.random() > 0.1 else "н/д")
    credit = "" if debit != "" else round(rnd.uniform(1000, 90000), 2)
    led.append([i, d(dt.date(2024, 1, 1), rnd.randrange(300)), rnd.choice(["Касса", "Расчётный счёт", "Поставщики"]), debit, credit, ""])
led.append(["Итого", "", "", "", "", ""])
write("ledger.csv", ["entry_id", "entry_date", "account", "debit", "credit", "memo"], led)
truth["ledger"] = {"theme": "финансы, пусто и «н/д», «Итого» внутри данных", "grain": ["entry_id"], "main_date": "entry_date", "total_row_inside": True}

# --- энергия: показания счётчика (накопительные) ---------------------------------------------------------------------------------
rd = []
for m in range(1, 9):
    base = rnd.uniform(1000, 5000)
    for k in range(24):
        base += rnd.uniform(5, 40)
        rd.append([f"M{m:02d}", d(dt.date(2023, 1, 1), 30 * k), round(base, 1)])
write("meter_readings.csv", ["meter_id", "read_on", "kwh_total"], rd)
truth["meter_readings"] = {"theme": "энергия, накопительные показания", "grain": ["meter_id", "read_on"], "main_date": "read_on", "nonadditive": ["kwh_total"]}

# --- библиотека: один ко многим, маленький справочник -------------------------------------------------------------------------------
books = [[b, f"Книга {b}", rnd.choice(["Абай", "Толстой", "Пушкин"])] for b in range(1, 9)]
write("books.csv", ["book_id", "title", "author"], books)
readers = [[r, f"Читатель {r}", d(dt.date(2020, 1, 1), rnd.randrange(1500))] for r in range(1, 41)]
write("readers.csv", ["reader_id", "name", "joined"], readers)
loans = []
for l in range(1, 181):
    out = d(dt.date(2024, 1, 1), rnd.randrange(250))
    back = "" if rnd.random() < 0.1 else d(out, rnd.randint(3, 30))
    loans.append([l, rnd.randint(1, 8), rnd.randint(1, 40), out, back])
write("loans.csv", ["loan_id", "book_id", "reader_id", "loaned_on", "returned_on"], loans)
truth["books"] = {"theme": "библиотека, маленький файл на 8 строк", "grain": ["book_id"], "small_file": True}
truth["readers"] = {"theme": "библиотека", "grain": ["reader_id"]}
truth["loans"] = {"theme": "библиотека, один ко многим между файлами", "grain": ["loan_id"], "main_date": "loaned_on",
                  "relations": [["book_id", "books"], ["reader_id", "readers"]], "event_pair": ["loaned_on", "returned_on"]}

# --- производство, кириллица и пробелы в именах колонок -----------------------------------------------------------------------------
prod = []
mileage = rnd.sample(range(1000, 90000), 150)  # целые, все разные: мера, а не номер
for b in range(1, 151):
    prod.append([f"П-{b:04d}", d(dt.date(2024, 2, 1), rnd.randrange(150)), round(rnd.uniform(100, 900) + b / 10000, 3), rnd.randint(0, 12), mileage[b - 1]])
write("batches.csv", ["Номер партии", "Дата выпуска", "Масса, кг", "Брак, шт", "Пробег / м"], prod)
truth["batches"] = {"theme": "производство, кириллица и пробелы в названиях колонок, случайный ключ-мера", "grain": ["Номер партии"],
                    "keys_forbidden_verified": [["Масса, кг"], ["Пробег / м"]], "main_date": "Дата выпуска"}

# --- погода: файл на 10 строк, все значения разные ---------------------------------------------------------------------------------
wx = [[d(dt.date(2024, 7, 1), i), round(20 + rnd.uniform(0, 15) + i / 100, 2), round(rnd.uniform(0, 8), 2)] for i in range(10)]
write("weather_small.csv", ["day", "temp_c", "rain_mm"], wx)
truth["weather_small"] = {"theme": "погода, файл на 10 строк, все значения разные", "grain": ["day"], "small_file": True,
                          "keys_forbidden_verified": [["temp_c"], ["rain_mm"]]}


# --- пункты замера закрытого набора: родители с одинаковыми номерами, малые справочники, единицы в названиях, проценты ---
# заказы и счета: номер заказа уникален в обеих таблицах; счёт ссылается на заказ по номеру, часть номеров во «втором» родителе другая
orders = [[o, rnd.randint(1, 40), d(dt.date(2024, 1, 1), rnd.randrange(300)), round(rnd.uniform(1000, 90000), 2)] for o in range(5001, 5201)]
write("sales_orders.csv", ["order_no", "client_id", "order_date", "total"], orders)
invoices = [[5000 + i, d(dt.date(2024, 2, 1), rnd.randrange(300)), round(rnd.uniform(1000, 90000), 2)] for i in range(1, 181)]  # 5001..5180: тоже уникальные
write("sales_invoices.csv", ["order_no", "invoice_date", "invoice_sum"], invoices)
payments = [[p, rnd.choice(range(5001, 5181)), d(dt.date(2024, 3, 1), rnd.randrange(250)), round(rnd.uniform(500, 50000), 2)] for p in range(1, 301)]
write("sales_payments.csv", ["payment_id", "order_no", "paid_on", "paid_sum"], payments)
truth["sales_orders"] = {"theme": "продажи, номер заказа уникален в двух таблицах", "grain": ["order_no"], "main_date": "order_date"}
truth["sales_invoices"] = {"theme": "продажи, счета: номер заказа уникален и тут, связь «один к одному» — только предположение", "grain": ["order_no"],
                          "main_date": "invoice_date", "relations_assumed_only": [["order_no", "sales_orders"]]}
truth["sales_payments"] = {"theme": "продажи, платежи: два подходящих родителя", "grain": ["payment_id"], "main_date": "paid_on",
                           "relation_ambiguous": ["order_no", ["sales_orders", "sales_invoices"]]}  # связь не бывает проверенной, вопрос человеку
# малые справочники: 4, 12 и 40 строк, ссылка по общему слову в названии
write("ref_status.csv", ["status_code", "status_title"], [[i, f"Статус {i}"] for i in range(1, 5)])
write("ref_region.csv", ["region_id", "region_title"], [[i, f"Регион {i}"] for i in range(1, 13)])
write("ref_nomenclature.csv", ["item_code", "item_title"], [[f"A{i:03d}", f"Позиция {i}"] for i in range(1, 41)])
tickets = [[t, rnd.randint(1, 4), rnd.randint(1, 12), f"A{rnd.randint(1, 40):03d}", d(dt.date(2024, 4, 1), rnd.randrange(120))] for t in range(1, 251)]
write("support_tickets.csv", ["ticket_id", "status_code", "region_id", "item_code", "opened"], tickets)
truth["ref_status"] = {"theme": "справочник на 4 строки", "grain": ["status_code"], "small_file": True}
truth["ref_region"] = {"theme": "справочник на 12 строк", "grain": ["region_id"], "small_file": True}
truth["ref_nomenclature"] = {"theme": "справочник на 40 строк", "grain": ["item_code"]}
truth["support_tickets"] = {"theme": "заявки, ссылки на малые справочники", "grain": ["ticket_id"], "main_date": "opened",
                           "relations": [["status_code", "ref_status"], ["region_id", "ref_region"], ["item_code", "ref_nomenclature"]]}
# единицы в названиях и разные единицы у строк; проценты
rows = []
for i in range(1, 121):
    unit = rnd.choice(["кг", "кг", "г", "т"])
    rows.append([i, d(dt.date(2024, 5, 1), rnd.randrange(100)), round(rnd.uniform(1, 90), 2), unit, round(rnd.uniform(100, 9000), 2),
                 rnd.randint(1, 40), round(rnd.uniform(1, 30), 1), round(rnd.uniform(0, 12), 2)])
write("warehouse_moves.csv", ["move_id", "moved_on", "Количество", "Ед изм", "Цена, руб", "Объём, м3", "Скидка, %", "Масса, г"], rows)
truth["warehouse_moves"] = {"theme": "склад: единицы в названиях колонок, разные единицы у строк, процент", "grain": ["move_id"], "main_date": "moved_on",
                            "units": ["Цена, руб", "Объём, м3", "Масса, г"], "mixed_units": "Количество", "nonadditive": ["Скидка, %"]}

(HERE / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
print(len(truth), "таблиц", sum(1 for _ in OUT.glob("*.csv")), "файлов")
