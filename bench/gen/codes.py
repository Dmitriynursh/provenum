"""База 2, `bench_codes`: учёт закупок и продаж по-старому. Короткие имена, числовые коды, ни комментариев,
ни внешних ключей.

Заложено (ТЗ 1.4):
- размножение строк: `dok.summa` в шапке документа, строк в `dok_str` несколько;
- две даты: `dt1` (дата документа) и `dt2` (дата проведения; деньги считают по ней);
- коды: `vid` 1 приход, 2 расход, 3 возврат поставщику; `sost` 0 черновик, 1 проведён, 9 удалён
  (словарь `spr_kod` есть, но связи с таблицами не объявлены);
- дубли: у 8 поставщиков две записи в справочнике с одним ИНН и разным написанием;
- единицы: у материалов группы «арматура» количество то в килограммах, то в тоннах (`spr_mat.ed`).
"""

from __future__ import annotations

import random
from datetime import date
from decimal import Decimal

from bench.gen.common import LAST_DATA_DAY, Dataset, TableData, add_days, days_in_month, money, weighted_cum

SEED = 2202
DB = "bench_codes"

DDL = """
CREATE TABLE spr_ktr (
    id   integer PRIMARY KEY,
    naim text NOT NULL,
    inn  text NOT NULL,
    tip  smallint NOT NULL,
    gor  text
);
CREATE TABLE spr_mat (
    id   integer PRIMARY KEY,
    naim text NOT NULL,
    ed   smallint NOT NULL,
    grp  smallint NOT NULL
);
CREATE TABLE spr_kod (
    tbl text NOT NULL,
    kod integer NOT NULL,
    txt text NOT NULL
);
CREATE TABLE dok (
    id    integer PRIMARY KEY,
    nom   text NOT NULL,
    dt1   date NOT NULL,
    dt2   date,
    ktr   integer NOT NULL,
    vid   smallint NOT NULL,
    sost  smallint NOT NULL,
    summa numeric(14,2) NOT NULL,
    usr   integer
);
CREATE TABLE dok_str (
    id  integer PRIMARY KEY,
    dok integer NOT NULL,
    mat integer NOT NULL,
    kol numeric(14,3) NOT NULL,
    cena numeric(14,2) NOT NULL,
    sm  numeric(14,2) NOT NULL
);
CREATE INDEX ON dok(dt2);
CREATE INDEX ON dok_str(dok);
"""

WORDS = [
    "Альфа", "Бета", "Гамма", "Дельта", "Заря", "Восток", "Запад", "Нур", "Сункар", "Тулпар",
    "Алтын", "Кайрат", "Береке", "Атлант", "Сигма", "Омега", "Вега", "Орбита", "Меридиан", "Горизонт",
    "Прогресс", "Эталон", "Монолит", "Сатурн", "Юпитер", "Титан", "Кристалл", "Родник", "Визит", "Азия",
]
KIND = ["Металл", "Снаб", "Строй", "Торг", "Инвест"]
CITIES = ["Алматы", "Астана", "Караганда", "Шымкент"]

# (наименование, группа, единица: 1 шт, 2 кг, 3 т, базовая цена за единицу)
MATERIALS = [
    ("Арматура А500 d12", 1, 3, 295000),
    ("Арматура А500 d16", 1, 3, 288000),
    ("Арматура А240 d10", 1, 2, 310),
    ("Катанка 6.5", 1, 3, 262000),
    ("Проволока вязальная", 1, 2, 420),
    ("Арматура А500 d8", 1, 2, 300),
    ("Цемент М400", 2, 3, 38000),
    ("Цемент М500", 2, 3, 43000),
    ("Песок строительный", 3, 3, 4200),
    ("Щебень 5-20", 3, 3, 5800),
    ("Кирпич облицовочный", 4, 1, 85),
    ("Кирпич рядовой", 4, 1, 52),
    ("Газоблок D500", 4, 1, 1350),
    ("Плита перекрытия", 4, 1, 54000),
    ("Профнастил С8", 5, 1, 3100),
    ("Профнастил НС35", 5, 1, 4200),
    ("Труба 57х3", 5, 2, 520),
    ("Лист 3 мм", 5, 3, 340000),
    ("Саморез 4.2х75", 6, 1, 6),
    ("Дюбель-гвоздь", 6, 1, 4),
]
CODES = [
    ("dok.vid", 1, "Приход"),
    ("dok.vid", 2, "Расход"),
    ("dok.vid", 3, "Возврат поставщику"),
    ("dok.sost", 0, "Черновик"),
    ("dok.sost", 1, "Проведён"),
    ("dok.sost", 9, "Удалён"),
    ("spr_ktr.tip", 1, "Поставщик"),
    ("spr_ktr.tip", 2, "Покупатель"),
    ("spr_mat.ed", 1, "шт"),
    ("spr_mat.ed", 2, "кг"),
    ("spr_mat.ed", 3, "т"),
]
DUP_SUPPLIERS = 8


def generate() -> Dataset:
    rng = random.Random(SEED)
    ds = Dataset(database=DB, seed=SEED, ddl=DDL)

    ktr: list[tuple] = []
    kid = 1
    # поставщики
    suppliers = []
    for i in range(150):
        naim = f'ТОО "{WORDS[i % 30]}-{KIND[i // 30]}"'
        inn = f"{rng.randint(10**11, 10**12 - 1)}"
        suppliers.append((kid, naim, inn, 1, CITIES[rng.randrange(4)]))
        kid += 1
    ktr.extend(suppliers)
    buyers = []
    for i in range(120):
        naim = f'ТОО "{WORDS[(i * 7) % 30]}-{KIND[(i * 3 + i // 30) % 5]}-{i}"'
        inn = f"{rng.randint(10**11, 10**12 - 1)}"
        buyers.append((kid, naim, inn, 2, CITIES[rng.randrange(4)]))
        kid += 1
    ktr.extend(buyers)
    # дубли: тот же ИНН, другое написание. Дубли получают заметную долю закупок
    dup_ids: list[int] = []
    for k in range(DUP_SUPPLIERS):
        base = suppliers[k * 3]
        variant = base[1].replace("-", " ").replace('"', "«", 1).replace('"', "»", 1)
        ktr.append((kid, variant, base[2], 1, base[4]))
        dup_ids.append(kid)
        kid += 1
    ds.tables.append(TableData("spr_ktr", ("id", "naim", "inn", "tip", "gor"), ktr))

    mats = [(100 + i, m[0], m[2], m[1]) for i, m in enumerate(MATERIALS)]
    ds.tables.append(TableData("spr_mat", ("id", "naim", "ed", "grp"), mats))
    ds.tables.append(TableData("spr_kod", ("tbl", "kod", "txt"), list(CODES)))

    supplier_ids = [s[0] for s in suppliers] + dup_ids
    buyer_ids = [b[0] for b in buyers]
    sup_cum = weighted_cum([1.0 / (i + 1) ** 0.6 for i in range(len(supplier_ids))])
    buy_cum = weighted_cum([1.0 / (i + 1) ** 0.6 for i in range(len(buyer_ids))])

    docs, rows = [], []
    did, rid = 50000, 1
    for m in range(36):
        year, month = 2023 + m // 12, m % 12 + 1
        count = 90 + 3 * m + rng.randint(-8, 8)
        for _ in range(count):
            did += 1
            dt1 = date(year, month, rng.randint(1, days_in_month(year, month)))
            r = rng.random()
            vid = 1 if r < 0.60 else (2 if r < 0.95 else 3)
            if vid == 2:
                partner = buyer_ids[rng.choices(range(len(buyer_ids)), cum_weights=buy_cum)[0]]
            else:
                partner = supplier_ids[rng.choices(range(len(supplier_ids)), cum_weights=sup_cum)[0]]
            s = rng.random()
            sost = 1 if s < 0.88 else (0 if s < 0.93 else 9)
            dt2 = add_days(dt1, rng.randint(0, 5)) if sost != 0 else None
            if dt2 is not None and dt2 > LAST_DATA_DAY:  # ещё не проведён
                sost, dt2 = 0, None
            lines = []
            for _ in range(rng.choices([1, 2, 3, 4], weights=[35, 35, 20, 10])[0]):
                mt = MATERIALS[rng.randrange(len(MATERIALS))]
                mid = 100 + MATERIALS.index(mt)
                unit = mt[2]
                if unit == 1:
                    kol = Decimal(rng.randint(10, 800))
                elif unit == 2:
                    kol = Decimal(rng.randint(100, 9000))
                else:
                    kol = Decimal(rng.randint(5, 400)) / Decimal(10)
                price = money(Decimal(mt[3]) * Decimal(str(1 + 0.05 * (year - 2023) + rng.uniform(-0.04, 0.04))))
                sm = money(kol * price)
                lines.append((rid, did, mid, kol.quantize(Decimal("0.001")), price, sm))
                rid += 1
            total = sum((ln[5] for ln in lines), Decimal(0))
            docs.append((did, f"{'ПРХ' if vid == 1 else 'РСХ' if vid == 2 else 'ВЗВ'}-{did}", dt1, dt2, partner, vid, sost, total, rng.randint(1, 9)))
            rows.extend(lines)
    ds.tables.append(TableData("dok", ("id", "nom", "dt1", "dt2", "ktr", "vid", "sost", "summa", "usr"), docs))
    ds.tables.append(TableData("dok_str", ("id", "dok", "mat", "kol", "cena", "sm"), rows))
    return ds
