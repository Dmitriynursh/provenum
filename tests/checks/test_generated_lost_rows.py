"""Генератор запросов с потерянными строками (Ч-04, Ч-05): верное число — то же по главной таблице до соединений.

Данные: продажи с кодом клиента, которого нет в справочнике, и с пустым кодом; клиенты со ссылкой на регион (часть ссылок битая).
Запрос собирается из частей: главная таблица, соединения INNER, LEFT, RIGHT, FULL, цепочка из двух справочников, отбор по главной
таблице, отбор по справочнику, который верен для всех найденных строк (число меняется только из-за потерянных), агрегат. Число изменилось,
а Ч-02, Ч-03, Ч-04 и Ч-05 говорят «чисто» — молчаливая ошибка, их должно быть 0. Заодно построенный запрос подсчёта потерь выполняется в DuckDB
и сверяется с прямым подсчётом. `ANALYST_GEN_N`, `ANALYST_GEN_SEED`.
"""

from __future__ import annotations

import os
import random
from collections import Counter

import duckdb

from analyst.checks import SqlChecker
from analyst.checks.evaluate import CaseKnowledge, build_request
from analyst.checks.lost_rows import candidates, lost_sql
from analyst.checks.model import Model, parse_sql
from analyst.checks.know import KnowledgeIndex
from analyst.contracts import CheckState, Column, Fact, FactKind, FactStatus, Table

N = int(os.environ.get("ANALYST_GEN_N", "2000"))
SEED = int(os.environ.get("ANALYST_GEN_SEED", "20260104"))

TABLES = (
    Table("sales", (Column("sale_id", "bigint", nullable=False), Column("client_id", "bigint"), Column("region_id", "bigint"), Column("amount", "numeric(10,2)", nullable=False))),
    Table("clients", (Column("client_id", "bigint", nullable=False), Column("name", "text"), Column("region_id", "bigint"))),
    Table("regions", (Column("region_id", "bigint", nullable=False), Column("title", "text"))),
)
# (sale_id, client_id, region_id, amount): клиент 99 и 98 не найдены, у части клиент пуст; регион 7 не найден
SALES = [(1, 1, 1, 10), (2, 1, 1, 10), (3, 2, 2, 30), (4, None, 1, 30), (5, 99, 2, 50), (6, 3, 7, 50), (7, None, None, 10), (8, 98, 1, 30), (9, 2, 2, 10), (10, 3, 1, 50)]
CLIENTS = [(1, "a", 1), (2, "b", 2), (3, "c", 9)]  # у клиента 3 регион 9 не найден
REGIONS = [(1, "n"), (2, "s")]


def knowledge(variant: str) -> CaseKnowledge:
    keys = [Fact(f"k{i}", t, FactKind.KEY, "ключ", {"columns": [c], "unique": True}, FactStatus.VERIFIED)
            for i, (t, c) in enumerate([("sales", "sale_id"), ("clients", "client_id"), ("regions", "region_id")])]
    rels = []
    if variant == "relations":
        rels = [
            Fact("r1", "sales", FactKind.RELATION, "продажа — клиенту", {"from": ["client_id"], "to": "clients", "to_columns": ["client_id"], "type": "many_to_one", "dangling_rows": 2}, FactStatus.VERIFIED, (), True),
            Fact("r2", "sales", FactKind.RELATION, "продажа — региону", {"from": ["region_id"], "to": "regions", "to_columns": ["region_id"], "type": "many_to_one", "dangling_rows": 1}, FactStatus.VERIFIED, (), True),
            Fact("r3", "clients", FactKind.RELATION, "клиент — региону", {"from": ["region_id"], "to": "regions", "to_columns": ["region_id"], "type": "many_to_one", "dangling_rows": 1}, FactStatus.VERIFIED, (), True),
        ]
    return CaseKnowledge(TABLES, tuple(keys + rels))


def connection() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE sales (sale_id BIGINT, client_id BIGINT, region_id BIGINT, amount DECIMAL(10,2))")
    c.execute("CREATE TABLE clients (client_id BIGINT, name TEXT, region_id BIGINT)")
    c.execute("CREATE TABLE regions (region_id BIGINT, title TEXT)")
    for r in SALES:
        c.execute("INSERT INTO sales VALUES (?, ?, ?, ?)", r)
    for r in CLIENTS:
        c.execute("INSERT INTO clients VALUES (?, ?, ?)", r)
    for r in REGIONS:
        c.execute("INSERT INTO regions VALUES (?, ?)", r)
    return c


KINDS = ["JOIN", "JOIN", "INNER JOIN", "LEFT JOIN", "RIGHT JOIN", "FULL JOIN"]
AGGS = ["SUM(s.amount)", "SUM(s.amount)", "COUNT(*)", "COUNT(s.sale_id)", "AVG(s.amount)", "MAX(s.amount)"]
MAIN_FILTERS = ["", "", " AND s.amount > 10", " AND s.amount >= 10"]
PARENT_FILTERS = ["", "", "", " AND c.client_id > 0", " AND c.name IS NOT NULL", " AND c.name <> 'zz'"]


def generate(rng: random.Random) -> tuple[str, str]:
    agg = rng.choice(AGGS)
    kind = rng.choice(KINDS)
    chain = rng.random() < 0.35
    direct_region = rng.random() < 0.25
    joins = f" {kind} clients c ON c.client_id = s.client_id"
    if chain:
        joins += f" {rng.choice(KINDS)} regions r ON r.region_id = c.region_id"
    if direct_region:
        joins += f" {rng.choice(KINDS)} regions g ON g.region_id = s.region_id"
    main = rng.choice(MAIN_FILTERS)
    parent = rng.choice(PARENT_FILTERS)
    where = " WHERE 1 = 1" + main + parent if (main or parent) else ""
    sql = f"SELECT {agg} FROM sales s{joins}{where}"
    base = f"SELECT {agg} FROM sales s" + (" WHERE 1 = 1" + main if main else "")
    if "c.client_id > 0" in parent:  # положительный отбор по справочнику: строки без клиента запрос исключает сам, это верный расчёт
        base += (" AND" if main else " WHERE") + " EXISTS (SELECT 1 FROM clients c2 WHERE c2.client_id = s.client_id)"
    return sql, base


def norm(rows) -> list:
    return sorted(tuple(round(float(v), 6) if v is not None and not isinstance(v, (str, int)) else v for v in row) for row in rows)


def test_checks_never_say_clean_when_a_join_loses_rows() -> None:
    con = connection()
    rng = random.Random(SEED)
    checker = SqlChecker(None, ids=("Ч-02", "Ч-03", "Ч-04", "Ч-05"))
    stats: Counter = Counter()
    silent: list[str] = []
    sql_mismatch: list[str] = []
    variants = ("relations", "none")
    for i in range(N):
        sql, base = generate(rng)
        variant = variants[i % 2]
        try:
            got, want = norm(con.execute(sql).fetchall()), norm(con.execute(base).fetchall())
        except duckdb.Error:
            stats["skipped"] += 1
            continue
        kn = knowledge(variant)
        findings = checker.check_text(build_request({"sql": sql}, kn))
        states = {f.result for f in findings}
        worst = "warning" if CheckState.WARNING in states else "not_checked" if CheckState.NOT_CHECKED in states else "clean"
        differ = got != want
        stats[("differ" if differ else "same", worst)] += 1
        if differ and worst == "clean":
            silent.append(f"[{variant}] {sql}")
        # запрос подсчёта потерь: строки главной таблицы без пары, считая пустой ключ, равны прямому подсчёту
        m = Model(parse_sql(sql), KnowledgeIndex(kn))
        for c in candidates(m):
            if c["table"] != "sales" or len(c["hops"]) != 1 or c["measure"] is not None and "amount" not in c["measure"].sql():
                continue
            probe_sql = lost_sql(m, c)
            if probe_sql is None:
                continue
            row = con.execute(probe_sql).fetchall()[0]
            parent_table, key = c["other"], c["cols"][0]
            tail = probe_sql.split(f" FROM {c['table']} {c['alias']}", 1)[1]
            direct = con.execute(
                f"SELECT COUNT(*) FROM sales s{tail}{' AND' if tail else ' WHERE'} NOT EXISTS (SELECT 1 FROM {parent_table} p WHERE p.{c['other_cols'][0]} = s.{key})"
            ).fetchall()[0][0]
            if row[1] != direct:
                sql_mismatch.append(f"{sql} -> {probe_sql}: {row[1]} != {direct}")
    total = sum(v for k, v in stats.items() if k != "skipped")
    same = sum(v for k, v in stats.items() if k != "skipped" and k[0] == "same")
    print(f"\nзапросов {total} (пропущено {stats['skipped']}), число меняется {total - same}, молчаливых {len(silent)}, "
          f"ложных тревог {stats[('same', 'warning')]} ({100 * stats[('same', 'warning')] / max(same, 1):.1f}%), "
          f"«не проверено» {stats[('same', 'not_checked')]} ({100 * stats[('same', 'not_checked')] / max(same, 1):.1f}%); {dict(stats)}")
    assert not silent, "\n".join(silent[:12]) + f"\n... всего {len(silent)}"
    assert not sql_mismatch, "\n".join(sql_mismatch[:5])
