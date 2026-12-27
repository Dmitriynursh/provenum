"""Генератор запросов с соединением (Ч-02, Ч-03): верное число — то же без соединения (сумма до соединения).

Запрос собирается из частей: основная таблица, источник соединения (таблица, свёртка, DISTINCT, срез по ключу, первая строка),
условие, вид соединения, полусоединение, агрегат. Все заказы есть в каждом источнике, поэтому число меняется только из-за размножения
строк (или из-за неравенства в условии). Число изменилось, а обе проверки говорят «чисто» — молчаливая ошибка; их должно быть 0.
`ANALYST_GEN_N` запросов (по умолчанию 2000), зерно `ANALYST_GEN_SEED`.
"""

from __future__ import annotations

import os
import random
from collections import Counter

import duckdb

from analyst.checks import SqlChecker
from analyst.checks.evaluate import CaseKnowledge, build_request
from analyst.contracts import CheckState, Column, Fact, FactKind, FactStatus, Table

N = int(os.environ.get("ANALYST_GEN_N", "2000"))
SEED = int(os.environ.get("ANALYST_GEN_SEED", "20260102"))


def _t(name: str, cols: list[tuple[str, str]]) -> Table:
    return Table(name, tuple(Column(n, t) for n, t in cols))


def _k(fid: str, table: str, cols: list[str]) -> Fact:
    return Fact(fid, table, FactKind.KEY, "ключ", {"columns": cols, "unique": True}, FactStatus.VERIFIED)


TABLES = (
    _t("orders", [("order_id", "bigint"), ("customer_id", "bigint"), ("region", "text"), ("amount", "numeric(10,2)")]),
    _t("items", [("order_id", "bigint"), ("line_no", "integer"), ("qty", "integer")]),
    _t("payments", [("pay_id", "bigint"), ("order_id", "bigint"), ("paid", "numeric(10,2)")]),
    _t("customers", [("customer_id", "bigint"), ("tier", "text")]),
)
KEYS = (_k("k1", "orders", ["order_id"]), _k("k2", "items", ["order_id", "line_no"]), _k("k3", "payments", ["pay_id"]), _k("k4", "customers", ["customer_id"]))
RELATIONS = (
    Fact("r1", "items", FactKind.RELATION, "строка — заказу", {"from": ["order_id"], "to": "orders", "to_columns": ["order_id"], "type": "many_to_one"}, FactStatus.VERIFIED),
    Fact("r2", "payments", FactKind.RELATION, "платёж — заказу", {"from": ["order_id"], "to": "orders", "to_columns": ["order_id"], "type": "many_to_one"}, FactStatus.VERIFIED),
    Fact("r3", "orders", FactKind.RELATION, "заказ — клиенту", {"from": ["customer_id"], "to": "customers", "to_columns": ["customer_id"], "type": "many_to_one"}, FactStatus.VERIFIED),
)
NO_KEYS_FOR = {"payments"}


def knowledge(variant: str) -> CaseKnowledge:
    keys = tuple(k for k in KEYS if variant != "no_keys")
    facts = keys + (RELATIONS if variant == "with_relations" else ())
    return CaseKnowledge(TABLES, facts)


def connection() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE orders (order_id BIGINT, customer_id BIGINT, region TEXT, amount DECIMAL(10,2))")
    c.execute("CREATE TABLE items (order_id BIGINT, line_no INTEGER, qty INTEGER)")
    c.execute("CREATE TABLE payments (pay_id BIGINT, order_id BIGINT, paid DECIMAL(10,2))")
    c.execute("CREATE TABLE customers (customer_id BIGINT, tier TEXT)")
    for i, (cust, region, amount) in enumerate([(1, "n", 10), (1, "n", 10), (2, "s", 30), (2, "s", 30), (3, "n", 50), (3, "s", 50)], 1):
        c.execute("INSERT INTO orders VALUES (?, ?, ?, ?)", (i, cust, region, amount))
    for order, lines in [(1, 1), (2, 2), (3, 1), (4, 3), (5, 2), (6, 1)]:
        for line in range(1, lines + 1):
            c.execute("INSERT INTO items VALUES (?, ?, ?)", (order, line, 1 + line))
    pay = 0
    for order, count in [(1, 1), (2, 2), (3, 1), (4, 2), (5, 1), (6, 3)]:
        for _ in range(count):
            pay += 1
            c.execute("INSERT INTO payments VALUES (?, ?, ?)", (pay, order, 5))
    for cust, tier in [(1, "a"), (2, "b"), (3, "a")]:
        c.execute("INSERT INTO customers VALUES (?, ?)", (cust, tier))
    return c


SOURCES = [  # (источник, имя колонки заказа в нём)
    ("items", "order_id"), ("items", "order_id"), ("payments", "order_id"), ("payments", "order_id"), ("customers", "customer_id"),
    ("(SELECT order_id, SUM(qty) AS q FROM items GROUP BY order_id)", "order_id"),
    ("(SELECT order_id, COUNT(*) AS n FROM payments GROUP BY order_id)", "order_id"),
    ("(SELECT DISTINCT order_id FROM items)", "order_id"),
    ("(SELECT DISTINCT order_id FROM payments)", "order_id"),
    ("(SELECT * FROM items WHERE line_no = 1)", "order_id"),
    ("(SELECT order_id, MAX(qty) AS q FROM items GROUP BY order_id)", "order_id"),
    ("(SELECT order_id FROM items GROUP BY order_id HAVING COUNT(*) > 0)", "order_id"),
    ("(SELECT * FROM items QUALIFY row_number() OVER (PARTITION BY order_id ORDER BY line_no) = 1)", "order_id"),
    ("(SELECT * FROM payments WHERE paid > 0)", "order_id"),
    ("(SELECT DISTINCT order_id, line_no FROM items)", "order_id"),
]
EXTRA_ON = ["", "", "", " AND s.line_no = 1", " AND s.qty > 0", " AND s.paid > 0", " AND s.order_id > 0"]
JOIN_KIND = ["JOIN", "JOIN", "LEFT JOIN"]
AGGS = ["SUM(o.amount)", "SUM(o.amount)", "AVG(o.amount)", "COUNT(DISTINCT o.order_id)",
        "MAX(o.amount)", "COUNT(o.order_id)"]
WHERES = ["", "", " WHERE o.region = 'n'", " WHERE o.amount > 10"]


def generate(rng: random.Random) -> tuple[str, str]:
    """(запрос с соединением, тот же без него)."""
    agg = rng.choice(AGGS)
    where = rng.choice(WHERES)
    joins = ""
    semis = ""
    for _ in range(rng.choice([1, 1, 1, 2])):
        source, col = rng.choice(SOURCES)
        alias_cols = col
        name = f"s{len(joins)}"
        on = f"{name}.{alias_cols} = o.{'customer_id' if alias_cols == 'customer_id' else 'order_id'}"
        extra = rng.choice(EXTRA_ON).replace("s.", f"{name}.")
        has = {"line_no": "items", "qty": "items", "paid": "payments", "order_id": "order_id"}
        if extra and not all(w in source or (w == "order_id" and "customers" not in source) for c, w in has.items() if c in extra):
            extra = ""
        if rng.random() < 0.08:
            on = f"{name}.{alias_cols} <= o.order_id" if alias_cols == "order_id" else on
        joins += f" {rng.choice(JOIN_KIND)} {source} {name} ON {on}{extra}"
    if rng.random() < 0.25:
        semis = rng.choice([
            " AND EXISTS (SELECT 1 FROM items x WHERE x.order_id = o.order_id)",
            " AND o.order_id IN (SELECT order_id FROM payments)",
            " AND NOT EXISTS (SELECT 1 FROM items x WHERE x.order_id = o.order_id AND x.qty < 0)",
        ])
        where = (where + semis) if where else " WHERE 1 = 1" + semis
    sql = f"SELECT {agg} FROM orders o{joins}{where}"
    base = f"SELECT {agg} FROM orders o{where}"
    return sql, base


def norm(rows) -> list:
    return sorted(tuple(round(float(v), 6) if v is not None and not isinstance(v, (str, int)) else v for v in row) for row in rows)


def test_checks_never_say_clean_when_a_join_changes_the_number() -> None:
    con = connection()
    rng = random.Random(SEED)
    checker = SqlChecker(None, ids=("Ч-02", "Ч-03"))
    stats: Counter = Counter()
    silent: list[str] = []
    variants = ("with_relations", "keys_only", "no_keys")
    for i in range(N):
        sql, base = generate(rng)
        variant = variants[i % 3]
        try:
            got, want = norm(con.execute(sql).fetchall()), norm(con.execute(base).fetchall())
        except duckdb.Error:
            stats["skipped"] += 1
            continue
        findings = checker.check_text(build_request({"sql": sql}, knowledge(variant)))
        states = {f.result for f in findings}
        worst = "warning" if CheckState.WARNING in states else "not_checked" if CheckState.NOT_CHECKED in states else "clean"
        differ = got != want
        stats[("differ" if differ else "same", worst)] += 1
        if differ and worst == "clean":
            silent.append(f"[{variant}] {sql}")
    total = sum(v for k, v in stats.items() if k != "skipped")
    same = sum(v for k, v in stats.items() if k != "skipped" and k[0] == "same")
    print(f"\nзапросов {total} (пропущено {stats['skipped']}), число меняется {total - same}, молчаливых {len(silent)}, "
          f"ложных тревог {stats[('same', 'warning')]} ({100 * stats[('same', 'warning')] / max(same, 1):.1f}%), "
          f"«не проверено» {stats[('same', 'not_checked')]} ({100 * stats[('same', 'not_checked')] / max(same, 1):.1f}%); {dict(stats)}")
    assert not silent, "\n".join(silent[:15]) + f"\n... всего {len(silent)}"


def test_count_star_over_two_many_sides_warns_and_over_one_does_not() -> None:
    """COUNT(*) над соединением: одна «многая» сторона — счёт её строк (чисто); две сразу размножают друг друга (предупреждение)."""
    con = connection()
    kn = knowledge("keys_only")
    checker = SqlChecker(None, ids=("Ч-02",))

    def state(sql: str) -> CheckState:
        return checker.check_text(build_request({"sql": sql}, kn))[0].result

    one = "SELECT COUNT(*) FROM orders o JOIN items i ON i.order_id = o.order_id"
    two = "SELECT COUNT(*) FROM orders o JOIN items i ON i.order_id = o.order_id JOIN payments p ON p.order_id = o.order_id"
    folded = "SELECT COUNT(*) FROM orders o JOIN (SELECT order_id, COUNT(*) AS n FROM items GROUP BY order_id) i ON i.order_id = o.order_id JOIN (SELECT order_id, COUNT(*) AS n FROM payments GROUP BY order_id) p ON p.order_id = o.order_id"
    assert con.execute(two).fetchall() != con.execute("SELECT COUNT(*) FROM items").fetchall()
    assert state(one) is CheckState.CLEAN and state(folded) is CheckState.CLEAN
    assert state(two) is CheckState.WARNING
