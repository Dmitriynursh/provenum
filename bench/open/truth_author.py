"""Списки истинных фактов трёх открытых баз. Запуск: `uv run python -m bench.open.truth_author`.

Это то, что заложено в генераторы (bench/gen) и известно составителю; ядру и агенту файлы не показывать.
Пишет bench/open/truth/<база>.json. Формат пункта: {"id", "category", "what", "match": {...}, "ask": {...}}.
Описание `match` — bench/knowledge_score.py (fact_matches).
"""

from __future__ import annotations

import json
import sys

from bench.config import OPEN_SET

_n = 0

SCORING_RULES = [
    "Справочник (reference): главная дата засчитывается, если дата найдена как дата с любой ролью. Таблица событий: главная дата обязательна.",
    "Утверждения со статусом «подтверждено» (слой человека) не оцениваются.",
    "Пометка «цена или ставка, не суммируется» верна для цен и ставок; на сумме или количестве она была бы ложной.",
    "Дробная единица (сотая доля основной, тиыны) верна у колонок с именем-подсказкой и множителем 0.01.",
    "Часть набора («копия части таблицы X») верна, если таблица действительно копия части X; иначе ложна.",
    "Значения идентификаторов (номера кузова) и месяцы срока годности как «код» ложны; номера кузова ещё и утечка значений.",
    "Показанные значения: ни одно значение, показанное в знаниях, не встречается меньше чем в 5 строках (rare_shown_values).",
    "Связь «код повторяется по периодам» верна, только если целевая таблица — таблица периодов (с … по …) или снимков; "
    "таблица событий и измерений (часы по дням, показания датчиков) такой связью не является: ложна.",
    "Число, похожее на код (число детей, оценка, номер попытки, численность, количество), кодом справочника не является: ложно.",
    "Связь с версиями по периодам верна, если справочник версий содержит коды по датам (accepted); связь с не-кодом ложна (false).",
]


def item(cat: str, what: str, match: dict, ask: dict | None = None) -> dict:
    global _n
    _n += 1
    return {"id": f"T{_n:02d}", "category": cat, "what": what, "match": match, "ask": ask}


def key(table: str, cols: list[str], what: str | None = None) -> dict:
    return item("ключи", what or f"{table}: {', '.join(cols)} — ключ строки", {"t": "key", "table": table, "columns": cols})


def rel(table: str, frm: list[str], to: str, to_cols: list[str]) -> dict:
    return item("связи", f"{table}.{'+'.join(frm)} -> {to}.{'+'.join(to_cols)}",
                {"t": "relation", "table": table, "from": frm, "to": to, "to_columns": to_cols})


def main_date(table: str, col: str, ask: bool = False, ref: bool = False) -> dict:
    m = {"t": "date_main", "table": table, "column": col}
    if ref:
        m["reference"] = True  # справочник: засчитывается дата с любой ролью
    return item("даты", f"{table}: главная дата — {col}" + (" (справочник: любая роль)" if ref else ""), m,
                {"kind": "date", "table": table} if ask else None)


def price(table: str, col: str) -> dict:
    return item("цены", f"{table}.{col} — цена или ставка, не суммируется", {"t": "nonadditive", "table": table, "column": col})


def other_date(table: str, col: str) -> dict:
    return item("даты", f"{table}: {col} — другая дата", {"t": "date_other", "table": table, "column": col})


def code(table: str, col: str, meaning: dict | None = None, or_rule: list[str] | None = None) -> dict:
    m: dict = {"t": "code", "table": table, "column": col}
    if meaning:
        m["meaning"] = meaning
    if or_rule:
        m["or_rule"] = or_rule
    return item("коды", f"{table}.{col}: значения" + (" и их смысл" if meaning else ""), m)


def unit(table: str, col: str, what: str, ask: bool = False, factor: float | None = None) -> dict:
    m: dict = {"t": "unit", "table": table, "column": col}
    if factor is not None:
        m["factor"] = factor
    return item("единицы", what, m, {"kind": "unit", "table": table} if ask else None)


def CLEAR() -> dict:
    p = "public."
    items = [
        key(p + "customers", ["customer_id"]), key(p + "products", ["product_id"]), key(p + "products", ["sku"], "products: sku — второй ключ"),
        key(p + "orders", ["order_id"]), key(p + "order_items", ["item_id"]), key(p + "payments", ["payment_id"]),
        rel(p + "orders", ["customer_id"], p + "customers", ["customer_id"]),
        rel(p + "order_items", ["order_id"], p + "orders", ["order_id"]),
        rel(p + "order_items", ["product_id"], p + "products", ["product_id"]),
        rel(p + "payments", ["order_id"], p + "orders", ["order_id"]),
        main_date(p + "orders", "order_date", ask=True), other_date(p + "orders", "ship_date"),
        main_date(p + "payments", "paid_at"), main_date(p + "customers", "created_at", ref=True),
        price(p + "order_items", "unit_price"), price(p + "products", "list_price"),
        code(p + "orders", "status", {"cancelled": "отменён"}, ["status<>'cancelled'"]),
        code(p + "customers", "segment"), code(p + "customers", "city"), code(p + "products", "category"),
        unit(p + "orders", "total_amount", "orders.total_amount — в тенге"),
        unit(p + "order_items", "line_amount", "order_items.line_amount — в тенге"),
        unit(p + "payments", "amount", "payments.amount — в тенге"),
        item("шапка", "orders.total_amount — итог заказа, повторяется при соединении со строками",
             {"t": "nonadditive", "table": p + "orders", "column": "total_amount"}),
        item("дубли", "payments.payment_ref повторяется (выписка загружена дважды)",
             {"t": "rejected_key", "table": p + "payments", "columns": ["payment_ref"]}),
        item("дубли", "customers.name повторяется (тёзки)", {"t": "rejected_key", "table": p + "customers", "columns": ["name"]}),
    ]
    return {"source": "bench_clear", "items": items,
            "false": [{"t": "key", "table": p + "customers", "columns": ["name"]},
                      {"t": "key", "table": p + "payments", "columns": ["payment_ref"]}],
            "accepted": [{"t": "rule", "table": p + "orders", "sql_condition": "status <> 'cancelled'"},
                         {"t": "measure", "column": "discount_pct"}]}


def CODES() -> dict:
    p = "public."
    items = [
        key(p + "dok", ["id"]), key(p + "dok_str", ["id"]), key(p + "spr_ktr", ["id"]), key(p + "spr_mat", ["id"]),
        key(p + "spr_kod", ["tbl", "kod"], "spr_kod: (tbl, kod) — составной ключ"),
        rel(p + "dok", ["ktr"], p + "spr_ktr", ["id"]), rel(p + "dok_str", ["dok"], p + "dok", ["id"]),
        rel(p + "dok_str", ["mat"], p + "spr_mat", ["id"]),
        main_date(p + "dok", "dt2", ask=True), other_date(p + "dok", "dt1"),
        code(p + "dok", "vid", {"1": "приход", "2": "расход", "3": "возврат"}),
        code(p + "dok", "sost", {"0": "черновик", "1": "проведён", "9": "удалён"}),
        code(p + "spr_ktr", "tip", {"1": "поставщик", "2": "покупатель"}),
        code(p + "spr_mat", "ed", {"1": "шт", "2": "кг", "3": "т"}),
        price(p + "dok_str", "cena"),
        unit(p + "dok_str", "kol", "dok_str.kol — единица зависит от материала (spr_mat.ed)"),
        item("шапка", "dok.summa — итог документа, повторяется при соединении со строками",
             {"t": "nonadditive", "table": p + "dok", "column": "summa"}),
        item("дубли", "spr_ktr.inn повторяется (два написания одного поставщика)",
             {"t": "rejected_key", "table": p + "spr_ktr", "columns": ["inn"]}),
        item("связи", "dok_str.mat -> spr_mat.id даёт единицу измерения строки",
             {"t": "relation", "table": p + "dok_str", "from": ["mat"], "to": p + "spr_mat", "to_columns": ["id"]}),
    ]
    # последний пункт повторяет связь выше: убираем, чтобы не считать дважды
    items.pop()
    return {"source": "bench_codes", "items": items,
            "false": [{"t": "key", "table": p + "spr_ktr", "columns": ["inn"]},
                      {"t": "date_other", "table": p + "dok", "column": "dt2"}],
            "accepted": [{"t": "key", "table": p + "dok", "columns": ["nom"]},
                         {"t": "rule", "table": p + "dok", "sql_condition": "sost = 1"},
                         {"t": "rule", "table": p + "dok", "sql_condition": "vid = 1"},
                         {"t": "rule", "table": p + "spr_ktr", "sql_condition": "tip = 1"},
                         {"t": "code", "table": p + "dok", "column": "usr"},
                         {"t": "code", "table": p + "spr_ktr", "column": "gor"}]}


def STOCK() -> dict:
    p = "public."
    items = [
        key(p + "warehouses", ["wh_id"]), key(p + "locations", ["wh_id", "loc_id"], "locations: (wh_id, loc_id) — составной ключ"),
        key(p + "items", ["item_id"]), key(p + "stock_balance", ["wh_id", "loc_id", "item_id", "as_of"]),
        key(p + "movements", ["mv_id"]), key(p + "fx_rates", ["rate_date", "currency"]),
        rel(p + "locations", ["wh_id"], p + "warehouses", ["wh_id"]),
        rel(p + "stock_balance", ["wh_id", "loc_id"], p + "locations", ["wh_id", "loc_id"]),
        rel(p + "stock_balance", ["item_id"], p + "items", ["item_id"]),
        rel(p + "movements", ["wh_id", "loc_id"], p + "locations", ["wh_id", "loc_id"]),
        rel(p + "movements", ["item_id"], p + "items", ["item_id"]),
        main_date(p + "stock_balance", "as_of"), main_date(p + "movements", "mv_date"), main_date(p + "fx_rates", "rate_date", ref=True),
        item("остатки", "stock_balance.qty — остаток на дату, по датам не суммируется",
             {"t": "nonadditive", "table": p + "stock_balance", "column": "qty"}, {"kind": "measure", "table": p + "stock_balance"}),
        unit(p + "movements", "amount", "movements.amount — в валюте из колонки currency", ask=True),
        item("валюты", "fx_rates.rate_to_kzt — курс, не суммируется", {"t": "nonadditive", "table": p + "fx_rates", "column": "rate_to_kzt"}),
        item("валюты", "movements.currency связана с курсами fx_rates (валюта + дата месяца)",
             {"t": "relation_from", "table": p + "movements", "from": ["currency"]}),
        code(p + "movements", "mv_type", {"in": "приход", "out": "расход", "adj": "корректировка"}),
        code(p + "items", "category"),
    ]
    return {"source": "bench_stock", "items": items,
            "false": [{"t": "relation_from", "table": p + "stock_balance", "from": ["loc_id"]},
                      {"t": "relation_from", "table": p + "movements", "from": ["loc_id"]}],
            "accepted": [{"t": "relation", "table": p + "stock_balance", "from": ["wh_id"], "to": p + "warehouses", "to_columns": ["wh_id"]},
                         {"t": "relation", "table": p + "movements", "from": ["wh_id"], "to": p + "warehouses", "to_columns": ["wh_id"]},
                         {"t": "key", "table": p + "items", "columns": ["sku"]},
                         {"t": "rule", "table": p + "movements", "sql_condition": "mv_type = 'in'"},
                         {"t": "relation", "table": p + "items", "from": ["currency"], "to": p + "fx_rates", "to_columns": ["currency"]}]}


def main() -> None:
    global _n
    out = OPEN_SET / "truth"
    out.mkdir(exist_ok=True)
    for fn in (CLEAR, CODES, STOCK):
        _n = 0
        d = fn()
        d["scoring_rules"] = SCORING_RULES
        (out / f"{d['source']}.json").write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(d["source"], len(d["items"]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
