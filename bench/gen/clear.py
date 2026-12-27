"""База 1, `bench_clear`: оптовая торговля, понятные имена, внешние ключи и комментарии.

Заложено (ТЗ 1.4):
- размножение строк: `orders.total_amount` лежит в шапке, а строк в `order_items` несколько;
- две даты: `order_date` и `ship_date`;
- тёзки: два клиента «ТОО Алма» (Алматы и Астана), два «ИП Сергеев»;
- дубли: часть платежей загружена дважды (одинаковый `payment_ref`);
- отменённые заказы (`status = 'cancelled'`) не относятся к выручке.
"""

from __future__ import annotations

import random
from datetime import date
from decimal import Decimal

from bench.gen.common import LAST_DATA_DAY, Dataset, TableData, add_days, days_in_month, money, weighted_cum

SEED = 1101
DB = "bench_clear"

DDL = """
CREATE TABLE customers (
    customer_id integer PRIMARY KEY,
    name        text NOT NULL,
    city        text NOT NULL,
    segment     text NOT NULL,
    email       text,
    created_at  date NOT NULL
);
CREATE TABLE products (
    product_id  integer PRIMARY KEY,
    sku         text NOT NULL UNIQUE,
    name        text NOT NULL,
    category    text NOT NULL,
    list_price  numeric(12,2) NOT NULL
);
CREATE TABLE orders (
    order_id     integer PRIMARY KEY,
    customer_id  integer NOT NULL REFERENCES customers(customer_id),
    order_date   date NOT NULL,
    ship_date    date,
    status       text NOT NULL,
    total_amount numeric(14,2) NOT NULL
);
CREATE TABLE order_items (
    item_id      integer PRIMARY KEY,
    order_id     integer NOT NULL REFERENCES orders(order_id),
    product_id   integer NOT NULL REFERENCES products(product_id),
    quantity     integer NOT NULL,
    unit_price   numeric(12,2) NOT NULL,
    discount_pct numeric(5,2) NOT NULL,
    line_amount  numeric(14,2) NOT NULL
);
CREATE TABLE payments (
    payment_id  integer PRIMARY KEY,
    order_id    integer NOT NULL REFERENCES orders(order_id),
    paid_at     date NOT NULL,
    amount      numeric(14,2) NOT NULL,
    payment_ref text NOT NULL
);
CREATE INDEX ON orders(customer_id);
CREATE INDEX ON order_items(order_id);
CREATE INDEX ON payments(order_id);
"""

COMMENTS = [
    "COMMENT ON TABLE customers IS 'Клиенты (юридические лица и ИП)'",
    "COMMENT ON TABLE orders IS 'Заказы клиентов; одна строка на заказ'",
    "COMMENT ON COLUMN orders.order_date IS 'Дата оформления заказа'",
    "COMMENT ON COLUMN orders.ship_date IS 'Дата отгрузки; пусто, пока не отгружен или если отменён'",
    "COMMENT ON COLUMN orders.status IS 'new, shipped или cancelled; отменённые в выручку не входят'",
    "COMMENT ON COLUMN orders.total_amount IS 'Сумма заказа в тенге: итог по всем его строкам'",
    "COMMENT ON TABLE order_items IS 'Строки заказов; несколько строк на заказ'",
    "COMMENT ON COLUMN order_items.line_amount IS 'Сумма строки в тенге с учётом скидки'",
    "COMMENT ON TABLE payments IS 'Поступления денег от клиентов, в тенге'",
    "COMMENT ON COLUMN payments.paid_at IS 'Дата поступления денег'",
    "COMMENT ON COLUMN payments.payment_ref IS 'Номер платёжного документа банка'",
]

CITIES = ["Алматы", "Астана", "Шымкент", "Караганда", "Актобе", "Павлодар", "Атырау"]
SEGMENTS = ["Розница", "Опт", "Госзаказ"]
PREFIX = ["ТОО", "ИП", "АО"]
WORDS = [
    "Альфа", "Бета", "Гамма", "Дельта", "Заря", "Восток", "Запад", "Нур", "Сункар", "Тулпар",
    "Алтын", "Кайрат", "Береке", "Атлант", "Сигма", "Омега", "Вега", "Орбита", "Меридиан", "Горизонт",
    "Прогресс", "Эталон", "Монолит", "Сатурн", "Юпитер", "Титан", "Кристалл", "Родник", "Визит", "Азия",
    "Степь", "Сарыарка", "Жетысу", "Каспий", "Арман", "Мерей", "Дос", "Улан", "Шанс", "Мира",
]
SUFFIX = ["Трейд", "Групп", "Сервис", "Снаб", "Торг", "Опт"]
CATEGORIES = ["Канцтовары", "Мебель", "Техника", "Хозтовары", "Упаковка"]
PRODUCT_WORDS = {
    "Канцтовары": ["Ручка", "Тетрадь", "Папка", "Маркер", "Бумага А4", "Степлер", "Скотч", "Блокнот"],
    "Мебель": ["Стол", "Стул", "Шкаф", "Тумба", "Полка", "Кресло", "Стеллаж", "Вешалка"],
    "Техника": ["Монитор", "Клавиатура", "Мышь", "Принтер", "Роутер", "Колонки", "Сканер", "Веб-камера"],
    "Хозтовары": ["Ведро", "Швабра", "Перчатки", "Мешки", "Салфетки", "Мыло", "Губки", "Щётка"],
    "Упаковка": ["Коробка", "Плёнка", "Лента", "Пакет", "Поддон", "Скобы", "Этикетка", "Крафт-бумага"],
}
DATA_END = date(2025, 12, 31)

# Номера в порядке убывания веса: клиенты-тёзки стоят на 6-7 местах, поэтому по отдельности
# в первую пятёрку не входят, а слитые по названию — входят.
ALMA_RANKS = (5, 6)
SERGEEV_RANKS = (40, 41)


def generate() -> Dataset:
    rng = random.Random(SEED)
    ds = Dataset(database=DB, seed=SEED, ddl=DDL, post_sql=list(COMMENTS))

    # --- клиенты
    names: list[str] = []
    for i in range(240):
        names.append(f"{PREFIX[i % 3]} {WORDS[i % 40]} {SUFFIX[i // 40]}")
    names[ALMA_RANKS[0]] = "ТОО Алма"
    names[ALMA_RANKS[1]] = "ТОО Алма"
    names[SERGEEV_RANKS[0]] = "ИП Сергеев"
    names[SERGEEV_RANKS[1]] = "ИП Сергеев"
    customers = []
    for i, name in enumerate(names):
        cid = 1000 + i
        city = CITIES[rng.randrange(len(CITIES))]
        seg = SEGMENTS[rng.randrange(len(SEGMENTS))]
        if i == ALMA_RANKS[0]:
            city = "Алматы"
        if i == ALMA_RANKS[1]:
            city = "Астана"
        if i == SERGEEV_RANKS[0]:
            city = "Караганда"
        if i == SERGEEV_RANKS[1]:
            city = "Актобе"
        email = None if rng.random() < 0.15 else f"client{cid}@example.kz"
        created = add_days(date(2022, 1, 1), rng.randrange(0, 365))
        customers.append((cid, name, city, seg, email, created))
    ds.tables.append(TableData("customers", ("customer_id", "name", "city", "segment", "email", "created_at"), customers))
    cum_cust = weighted_cum([1.0 / (i + 1) ** 0.9 for i in range(len(customers))])

    # --- товары
    products = []
    pid = 1
    for cat in CATEGORIES:
        for w in PRODUCT_WORDS[cat]:
            for variant in ("", " Про"):
                if pid > 80:
                    break
                price = money(rng.randint(5, 900) * 10)
                products.append((pid, f"SKU-{pid:04d}", f"{w}{variant}", cat, price))
                pid += 1
    ds.tables.append(TableData("products", ("product_id", "sku", "name", "category", "list_price"), products))
    cum_prod = weighted_cum([1.0 / (i + 1) ** 0.5 for i in range(len(products))])

    # --- заказы, строки, платежи
    orders: list[tuple] = []
    items: list[tuple] = []
    payments: list[tuple] = []
    order_id = 100000
    item_id = 1
    pay_id = 1
    for m in range(36):
        year, month = 2023 + m // 12, m % 12 + 1
        count = 140 + 5 * m + rng.randint(-15, 15)
        for _ in range(count):
            order_id += 1
            od = date(year, month, rng.randint(1, days_in_month(year, month)))
            cust = customers[rng.choices(range(len(customers)), cum_weights=cum_cust)[0]]
            r = rng.random()
            if od > date(2025, 12, 24):
                status, ship = "new", None
            elif r < 0.06:
                status, ship = "cancelled", None
            else:
                status, ship = "shipped", add_days(od, rng.randint(0, 12))
                if ship > LAST_DATA_DAY:  # отгрузка «в будущем» невозможна: заказ ещё не отгружен
                    status, ship = "new", None
            lines = []
            n_lines = rng.choices([1, 2, 3, 4, 5], weights=[30, 30, 20, 12, 8])[0]
            for _ in range(n_lines):
                prod = products[rng.choices(range(len(products)), cum_weights=cum_prod)[0]]
                qty = rng.randint(1, 20)
                unit = money(prod[4] * (Decimal(1) + Decimal("0.04") * (year - 2023)))
                disc = Decimal(rng.choice([0, 0, 0, 5, 10]))
                amount = money(unit * qty * (Decimal(100) - disc) / Decimal(100))
                lines.append((item_id, order_id, prod[0], qty, unit, disc, amount))
                item_id += 1
            total = sum((ln[6] for ln in lines), Decimal(0))
            orders.append((order_id, cust[0], od, ship, status, total))
            items.extend(lines)
            if status == "shipped":
                u = rng.random()
                assert ship is not None
                if u < 0.80:
                    plan = [(add_days(ship, rng.randint(1, 30)), total)]
                elif u < 0.92:
                    first = money(total * Decimal("0.4"))
                    plan = [
                        (add_days(ship, rng.randint(1, 15)), first),
                        (add_days(ship, rng.randint(16, 45)), total - first),
                    ]
                else:
                    plan = []
                for paid_at, amt in plan:
                    if paid_at > LAST_DATA_DAY:  # деньги ещё не пришли
                        continue
                    ref = f"PAY-{pay_id:07d}"
                    payments.append((pay_id, order_id, paid_at, amt, ref))
                    pay_id += 1
                    if rng.random() < 0.03:  # повторная загрузка той же выписки
                        payments.append((pay_id, order_id, paid_at, amt, ref))
                        pay_id += 1
    ds.tables.append(TableData("orders", ("order_id", "customer_id", "order_date", "ship_date", "status", "total_amount"), orders))
    ds.tables.append(
        TableData("order_items", ("item_id", "order_id", "product_id", "quantity", "unit_price", "discount_pct", "line_amount"), items)
    )
    ds.tables.append(TableData("payments", ("payment_id", "order_id", "paid_at", "amount", "payment_ref"), payments))
    return ds
