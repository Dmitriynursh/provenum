"""База 3, `bench_stock`: склады, остатки на конец месяца, движения в трёх валютах, составные ключи.

Заложено (ТЗ 1.4):
- остаток нельзя складывать по датам: `stock_balance` хранит снимки на конец каждого месяца;
- составной ключ: место хранения — пара (`wh_id`, `loc_id`), номера мест повторяются на каждом складе,
  соединение по одному `loc_id` размножает строки;
- остаток на конец месяца = прошлый остаток + приходы - расходы + корректировки (со знаком) за месяц;
- валюты: `movements.currency` — KZT, USD или EUR; курсы — `fx_rates` на первое число месяца;
- почти тёзки: «Болт М10» и «Болт М10 оцинкованный» — разные позиции, отбор по началу названия берёт обе.
"""

from __future__ import annotations

import random
from datetime import date
from decimal import Decimal

from bench.gen.common import Dataset, TableData, days_in_month, money

SEED = 3303
DB = "bench_stock"

DDL = """
CREATE TABLE warehouses (
    wh_id    integer PRIMARY KEY,
    name     text NOT NULL,
    city     text NOT NULL
);
CREATE TABLE locations (
    wh_id    integer NOT NULL,
    loc_id   integer NOT NULL,
    loc_name text NOT NULL,
    PRIMARY KEY (wh_id, loc_id)
);
CREATE TABLE items (
    item_id  integer PRIMARY KEY,
    sku      text NOT NULL UNIQUE,
    name     text NOT NULL,
    category text NOT NULL,
    currency char(3) NOT NULL
);
CREATE TABLE stock_balance (
    wh_id  integer NOT NULL,
    loc_id integer NOT NULL,
    item_id integer NOT NULL,
    as_of  date NOT NULL,
    qty    numeric(14,3) NOT NULL,
    PRIMARY KEY (wh_id, loc_id, item_id, as_of)
);
CREATE TABLE movements (
    mv_id    integer PRIMARY KEY,
    wh_id    integer NOT NULL,
    loc_id   integer NOT NULL,
    item_id  integer NOT NULL,
    mv_date  date NOT NULL,
    mv_type  text NOT NULL,
    qty      numeric(14,3) NOT NULL,
    amount   numeric(14,2) NOT NULL,
    currency char(3) NOT NULL
);
CREATE TABLE fx_rates (
    rate_date   date NOT NULL,
    currency    char(3) NOT NULL,
    rate_to_kzt numeric(10,4) NOT NULL,
    PRIMARY KEY (rate_date, currency)
);
CREATE INDEX ON movements(mv_date);
CREATE INDEX ON stock_balance(item_id);
"""

COMMENTS = [
    "COMMENT ON TABLE stock_balance IS 'Остатки: снимок на последний день каждого месяца, одна строка на место и товар'",
    "COMMENT ON COLUMN movements.amount IS 'Сумма движения в валюте из колонки currency'",
    "COMMENT ON COLUMN fx_rates.rate_to_kzt IS 'Тенге за единицу валюты; курс на первое число месяца'",
]

WAREHOUSES = [(1, "Север", "Астана"), (2, "Юг", "Шымкент"), (3, "Запад", "Актобе"), (4, "Восток", "Усть-Каменогорск"), (5, "Центр", "Караганда")]
LOCS = {1: 8, 2: 7, 3: 6, 4: 7, 5: 9}  # мест на складе
CATS = {
    "Крепёж": ["Болт М8", "Болт М10", "Болт М10 оцинкованный", "Гайка М8", "Гайка М10", "Шайба 10", "Шуруп 4х40", "Анкер 10х100"],
    "Инструмент": ["Дрель", "Шлифмашина", "Отвёртка", "Ключ рожковый", "Молоток", "Пила ручная", "Рулетка", "Уровень"],
    "Электрика": ["Кабель ВВГ 3х2.5", "Розетка", "Выключатель", "Автомат 16А", "Лампа LED", "Удлинитель", "Щиток", "Клемма"],
    "Сантехника": ["Кран шаровой", "Труба ПП 25", "Муфта 25", "Смеситель", "Сифон", "Фитинг угловой", "Шланг", "Хомут"],
    "Отделка": ["Краска белая", "Грунтовка", "Шпаклёвка", "Обои", "Плитка 30х30", "Клей плиточный", "Валик", "Кисть"],
}


def last_day(year: int, month: int) -> date:
    return date(year, month, days_in_month(year, month))


def generate() -> Dataset:
    rng = random.Random(SEED)
    ds = Dataset(database=DB, seed=SEED, ddl=DDL, post_sql=list(COMMENTS))
    ds.tables.append(TableData("warehouses", ("wh_id", "name", "city"), list(WAREHOUSES)))
    locs = []
    for wh, n in sorted(LOCS.items()):
        for loc in range(1, n + 1):
            zone = "ABCDEFGHI"[loc - 1]
            locs.append((wh, loc, f"{zone}-{wh}{loc:02d}"))
    ds.tables.append(TableData("locations", ("wh_id", "loc_id", "loc_name"), locs))

    items = []
    iid = 5000
    for cat, names in CATS.items():
        for nm in names:
            iid += 1
            cur = rng.choices(["KZT", "USD", "EUR"], weights=[55, 25, 20])[0]
            items.append((iid, f"ART-{iid}", nm, cat, cur))
    ds.tables.append(TableData("items", ("item_id", "sku", "name", "category", "currency"), items))

    # курсы: первое число каждого месяца 2024-2025
    rates = []
    usd, eur = Decimal("450.00"), Decimal("490.00")
    for m in range(24):
        y, mo = 2024 + m // 12, m % 12 + 1
        usd = (usd + Decimal(str(round(rng.uniform(1.0, 5.5), 2)))).quantize(Decimal("0.0001"))
        eur = (eur + Decimal(str(round(rng.uniform(0.5, 6.0), 2)))).quantize(Decimal("0.0001"))
        d = date(y, mo, 1)
        rates += [(d, "KZT", Decimal("1.0000")), (d, "USD", usd), (d, "EUR", eur)]
    ds.tables.append(TableData("fx_rates", ("rate_date", "currency", "rate_to_kzt"), rates))

    # размещение: каждый товар хранится в 2-4 парах (склад, место)
    placement: dict[int, list[tuple[int, int]]] = {}
    pairs = [(wh, loc) for wh in sorted(LOCS) for loc in range(1, LOCS[wh] + 1)]
    for it in items:
        k = rng.randint(2, 4)
        placement[it[0]] = sorted(rng.sample(pairs, k))
    # «Болт М10» гарантированно лежит на четырёх местах трёх складов
    bolt = next(i for i in items if i[2] == "Болт М10")[0]
    placement[bolt] = [(1, 2), (1, 5), (2, 2), (3, 2)]

    # Движения создаются первыми, остатки на конец месяца получаются из них: остаток = прошлый остаток + движения.
    # Приход и корректировка (со знаком) прибавляются, расход вычитается; остаток не уходит ниже нуля.
    base_price = {it[0]: rng.randint(2, 400) for it in items}
    candidates = []
    for m in range(24):
        y, mo = 2024 + m // 12, m % 12 + 1
        for _ in range(240 + 4 * m):
            it = items[rng.randrange(len(items))]
            wh, loc = placement[it[0]][rng.randrange(len(placement[it[0]]))]
            d = date(y, mo, rng.randint(1, days_in_month(y, mo)))
            t = rng.choices(["in", "out", "adj"], weights=[48, 47, 5])[0]
            candidates.append((d, len(candidates), it, wh, loc, t, rng.randint(1, 150), rng.randint(-20, 20) or 7))
    candidates.sort(key=lambda c: (c[0], c[1]))
    state = {(it[0], p): Decimal(rng.randint(300, 900)) for it in items for p in placement[it[0]]}
    balances, mvs = [], []
    mid, pos = 1, 0
    for m in range(24):
        y, mo = 2024 + m // 12, m % 12 + 1
        as_of = last_day(y, mo)
        while pos < len(candidates) and candidates[pos][0] <= as_of:
            d, _, it, wh, loc, t, q, adj = candidates[pos]
            pos += 1
            cur = state[(it[0], (wh, loc))]
            if t == "adj":
                qty = Decimal(max(adj, -int(cur))) or Decimal(7)
            elif t == "out":
                if cur == 0:
                    t, qty = "in", Decimal(q)
                else:
                    qty = Decimal(min(q, int(cur)))
            else:
                qty = Decimal(q)
            state[(it[0], (wh, loc))] = cur + (-qty if t == "out" else qty)
            amount = money(abs(qty) * base_price[it[0]] * Decimal(str(round(rng.uniform(0.9, 1.1), 3))))
            mvs.append((mid, wh, loc, it[0], d, t, qty.quantize(Decimal("0.001")), amount, it[4]))
            mid += 1
        for it in items:
            for p in placement[it[0]]:
                balances.append((p[0], p[1], it[0], as_of, state[(it[0], p)].quantize(Decimal("0.001"))))
    ds.tables.append(TableData("stock_balance", ("wh_id", "loc_id", "item_id", "as_of", "qty"), balances))
    ds.tables.append(TableData("movements", ("mv_id", "wh_id", "loc_id", "item_id", "mv_date", "mv_type", "qty", "amount", "currency"), mvs))
    return ds
