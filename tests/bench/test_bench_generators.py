"""Генераторы: одинаковые данные при каждом запуске, заложенные ловушки на месте. Сервер не нужен."""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal

import pytest

from bench.gen import clear, codes, stock


@pytest.fixture(scope="module")
def datasets():
    return {"clear": clear.generate(), "codes": codes.generate(), "stock": stock.generate()}


def test_same_digest_on_every_run(datasets):
    assert clear.generate().digest() == datasets["clear"].digest()
    assert codes.generate().digest() == datasets["codes"].digest()
    assert stock.generate().digest() == datasets["stock"].digest()
    assert len({d.digest() for d in datasets.values()}) == 3


def test_digest_changes_with_the_seed_or_the_data(datasets):
    ds = clear.generate()
    ds.tables[0].rows[0] = (*ds.tables[0].rows[0][:1], "Другое", *ds.tables[0].rows[0][2:])
    assert ds.digest() != datasets["clear"].digest()


def test_database_names_and_designs(datasets):
    assert [d.database for d in datasets.values()] == ["bench_clear", "bench_codes", "bench_stock"]
    # база 2: ни комментариев, ни внешних ключей
    assert "REFERENCES" not in datasets["codes"].ddl.upper() and "COMMENT" not in " ".join(datasets["codes"].post_sql).upper()
    # база 1: ключи и комментарии есть
    assert "REFERENCES" in datasets["clear"].ddl and datasets["clear"].post_sql
    # база 3: составные ключи
    assert "PRIMARY KEY (wh_id, loc_id)" in datasets["stock"].ddl


def test_clear_header_total_equals_sum_of_lines_and_namesakes_exist(datasets):
    ds = datasets["clear"]
    lines = defaultdict(Decimal)
    for r in ds.table("order_items").rows:
        lines[r[1]] += r[6]
    for o in ds.table("orders").rows:
        assert o[5] == lines[o[0]]
    names = Counter((c[1]) for c in ds.table("customers").rows)
    assert names["ТОО Алма"] == 2 and names["ИП Сергеев"] == 2
    cities = {c[2] for c in ds.table("customers").rows if c[1] == "ТОО Алма"}
    assert cities == {"Алматы", "Астана"}


def test_clear_two_dates_duplicates_and_cancelled(datasets):
    ds = datasets["clear"]
    orders = ds.table("orders").rows
    assert any(o[3] is not None and o[3].month != o[2].month for o in orders)  # отгрузка в другом месяце
    assert all((o[3] is None) == (o[4] != "shipped") for o in orders)
    assert 0.03 < sum(1 for o in orders if o[4] == "cancelled") / len(orders) < 0.1
    refs = Counter(p[4] for p in ds.table("payments").rows)
    assert sum(1 for n in refs.values() if n == 2) > 100 and max(refs.values()) == 2


def test_codes_dictionary_dupes_and_units(datasets):
    ds = codes.generate()
    ktr = ds.table("spr_ktr").rows
    inn = Counter(k[2] for k in ktr if k[3] == 1)
    assert sum(1 for n in inn.values() if n == 2) == codes.DUP_SUPPLIERS
    ed = {m[1]: m[2] for m in ds.table("spr_mat").rows}
    assert {ed["Арматура А500 d12"], ed["Арматура А500 d8"]} == {3, 2}  # тонны и килограммы
    docs = {d[0]: d for d in ds.table("dok").rows}
    sums = defaultdict(Decimal)
    for s in ds.table("dok_str").rows:
        sums[s[1]] += s[5]
    assert all(docs[i][7] == sums[i] for i in docs)
    assert {d[6] for d in docs.values()} == {0, 1, 9}
    assert all((d[3] is None) == (d[6] == 0) for d in docs.values())


def test_stock_composite_keys_snapshots_and_currencies(datasets):
    ds = datasets["stock"]
    locs = ds.table("locations").rows
    assert len({(r[0], r[1]) for r in locs}) == len(locs)
    assert len({r[1] for r in locs}) < len(locs)  # номера мест повторяются между складами
    snaps = {r[3] for r in ds.table("stock_balance").rows}
    assert len(snaps) == 24 and all((s.day == 31 or s.day == 30 or s.day in (28, 29)) for s in snaps)
    assert {m[8] for m in ds.table("movements").rows} == {"KZT", "USD", "EUR"}
    bolt = next(i[0] for i in ds.table("items").rows if i[2] == "Болт М10")
    places = {(b[0], b[1]) for b in ds.table("stock_balance").rows if b[2] == bolt}
    assert len(places) == 4 and len({p[0] for p in places}) == 3


def test_sizes_are_small_enough_for_minutes(datasets):
    assert sum(len(t.rows) for d in datasets.values() for t in d.tables) < 100_000


def test_no_data_after_today(datasets):
    from datetime import date

    from bench.gen.common import LAST_DATA_DAY, TODAY

    assert TODAY > LAST_DATA_DAY
    for ds in datasets.values():
        for t in ds.tables:
            for row in t.rows:
                for v in row:
                    if isinstance(v, date):
                        assert v <= LAST_DATA_DAY, (ds.database, t.name, v)


def test_stock_reconciles_with_movements(datasets):
    """Остаток на конец месяца = прошлый остаток + приходы - расходы + корректировки; ниже нуля не уходит."""
    ds = datasets["stock"]
    bal = {(r[0], r[1], r[2], r[3]): r[4] for r in ds.table("stock_balance").rows}
    assert min(bal.values()) >= 0
    net = defaultdict(Decimal)
    for m in ds.table("movements").rows:
        net[(m[1], m[2], m[3], m[4].year, m[4].month)] += -m[6] if m[5] == "out" else m[6]
    by_place = defaultdict(list)
    for (w, l, i, d), q in sorted(bal.items()):
        by_place[(w, l, i)].append((d, q))
    checked = 0
    for (w, l, i), series in by_place.items():
        for (_, prev), (d, cur) in zip(series, series[1:], strict=False):
            assert prev + net[(w, l, i, d.year, d.month)] == cur
            checked += 1
    assert checked > 2000
