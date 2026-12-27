"""Генератор запросов с повторами строк: верный ответ на любой запрос — он же на таблице без повторов.

Запросы собираются из частей (источник, подзапрос, DISTINCT, GROUP BY, окно с отбором, QUALIFY, DISTINCT ON, UNION, соединение, агрегат),
выполняются в DuckDB на таблице с полными повторами и на очищенной. Числа разошлись, а Ч-02 говорит «чисто»: молчаливая ошибка, их
должно быть 0. Ложные тревоги (числа равны, а проверка предупреждает) и «не проверено» только считаются и печатаются.

Данные: суммы и даты одинаковые у разных поездок, иначе «случайно верное» число прячет ошибку. Зерно постоянное; число запросов
`ANALYST_GEN_N` (по умолчанию 2000, разово у себя можно 50000).
"""

from __future__ import annotations

import os
import random
from collections import Counter

import duckdb
import pytest

from analyst.checks import SqlChecker
from analyst.checks.evaluate import CaseKnowledge, build_request
from analyst.contracts import CheckState, Column, Fact, FactKind, FactStatus, Table

RIDES = [(1, "2026-01-05", 10), (2, "2026-01-05", 10), (3, "2026-01-07", 30), (4, "2026-02-01", 30), (5, "2026-02-01", 50)]
ROWS = RIDES + RIDES[:2]
N = int(os.environ.get("ANALYST_GEN_N", "2000"))
SEED = int(os.environ.get("ANALYST_GEN_SEED", "20260101"))

TABLE = Table("rentals", (Column("rental_id", "bigint"), Column("ride_date", "date"), Column("amount", "numeric(10,2)")))
STATIONS = Table("stations", (Column("id", "bigint"), Column("region", "text")))
STATION_KEY = Fact("k-1", "stations", FactKind.KEY, "ключ", {"columns": ["id"], "unique": True}, FactStatus.VERIFIED)

ALL = ("rental_id", "ride_date", "amount")
ORD = "ride_date, rental_id, amount"  # полный порядок: выбор среди равных не зависит от физического порядка строк
PARTS = ["rental_id", "rental_id, ride_date, amount", "ride_date", "amount", "ride_date, amount", "rental_id, amount"]
FILTERS = ["rn = 1", "rn <= 1", "rn < 2", "rn <= 2", "rn = 2", "rn = 1 OR amount > 100", "rn + 0 = 1", "rn >= 1"]
RNFUNC = ["row_number", "row_number", "rank", "dense_rank"]


def knowledge(variant: str) -> CaseKnowledge:
    data: dict = {"duplicate_rows": 2, "rows": 7, "distinct_rows": 5}
    if variant in ("verified", "assumed"):
        data["key_after_dedup"] = [["rental_id"]]
        data["key_after_dedup_status"] = variant
    fact = Fact("d-1", "rentals", FactKind.TABLE, "повторы", data, FactStatus.ASSUMED, (), True)
    return CaseKnowledge((TABLE, STATIONS), (fact, STATION_KEY))


def connection() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE rentals (rental_id BIGINT, ride_date DATE, amount DECIMAL(10,2))")
    for row in ROWS:
        c.execute("INSERT INTO rentals VALUES (?, ?, ?)", row)
    c.execute("CREATE TABLE rentals_clean AS SELECT DISTINCT * FROM rentals")
    c.execute("CREATE TABLE stations (id BIGINT, region TEXT)")
    for i in range(1, 6):
        c.execute("INSERT INTO stations VALUES (?, ?)", (i, f"r{i}"))
    return c


# --- части запроса ---------------------------------------------------------------------------------------------


def wrap(rng: random.Random, x: str, cols: tuple[str, ...], rn: bool) -> tuple[str, tuple[str, ...], bool]:
    """Один подзапрос поверх источника `x` (текст запроса); возвращает (запрос, колонки, есть ли rn)."""
    full = all(c in cols for c in ALL)
    kinds = ["filter", "project"]
    if full:
        kinds += [
            "distinct_star", "distinct_all", "distinct_star", "distinct_extra", "group_all", "window", "window", "qualify",
            "distinct_on", "slices", "join", "rank_expose", "limit",
        ]
    if "amount" in cols:
        kinds += ["distinct_subset", "group_subset"]
    kind = rng.choice(kinds)
    cl = ", ".join(c for c in ALL if c in cols)
    if kind == "filter":
        cond = rng.choice(["amount > 10", "ride_date >= DATE '2026-01-01'", "amount <= 50"] if "ride_date" in cols else ["amount > 10", "amount <= 50"])
        return f"SELECT {cl} FROM ({x}) WHERE {cond}", cols, False
    if kind == "project":
        return f"SELECT {cl} FROM ({x})", cols, False
    if kind == "distinct_star":
        return f"SELECT DISTINCT * FROM ({x})", cols, rn
    if kind == "distinct_all":
        return f"SELECT DISTINCT {cl} FROM ({x})", cols, False
    if kind == "distinct_extra":
        extra = rng.choice(["random()", "row_number() OVER ()", "amount * 1", "1", "rank() OVER (ORDER BY ride_date)", "gen_random_uuid()", "nextval('seq')"])
        return f"SELECT DISTINCT *, {extra} AS n FROM ({x})", cols + ("n",), False
    if kind == "group_all":
        return f"SELECT {cl} FROM ({x}) GROUP BY {', '.join(str(i + 1) for i in range(len(cols)))}", cols, False
    if kind == "window":
        part, fn, filt = rng.choice(PARTS), rng.choice(RNFUNC), rng.choice(FILTERS)
        return f"SELECT {cl} FROM (SELECT *, {fn}() OVER (PARTITION BY {part} ORDER BY {ORD}) AS rn FROM ({x})) WHERE {filt}", cols, False
    if kind == "qualify":
        part, fn, cmp = rng.choice(PARTS), rng.choice(RNFUNC), rng.choice(["= 1", "<= 1", "< 2", "<= 2"])
        return f"SELECT {cl} FROM ({x}) QUALIFY {fn}() OVER (PARTITION BY {part} ORDER BY {ORD}) {cmp}", cols, False
    if kind == "distinct_on":
        part = rng.choice(PARTS)
        return f"SELECT DISTINCT ON ({part}) {cl} FROM ({x}) ORDER BY {part}, {ORD}", cols, False
    if kind == "slices":
        op = rng.choice(["UNION ALL", "UNION ALL", "UNION"])
        d1, d2 = rng.choice([("2026-02-01", "2026-02-01"), ("2026-01-07", "2026-02-01"), ("2026-02-01", "2026-01-06")])
        return f"SELECT {cl} FROM ({x}) WHERE ride_date < DATE '{d1}' {op} SELECT {cl} FROM ({x}) WHERE ride_date >= DATE '{d2}'", cols, False
    if kind == "join":
        return f"SELECT r.rental_id, r.ride_date, r.amount FROM ({x}) r JOIN stations s ON s.id = r.rental_id", cols, False
    if kind == "rank_expose":
        fn, part = rng.choice(RNFUNC), rng.choice(PARTS)
        return f"SELECT *, {fn}() OVER (PARTITION BY {part} ORDER BY {ORD}) AS rn FROM ({x})", cols, True
    if kind == "limit":
        return f"SELECT {cl} FROM ({x}) LIMIT 100", cols, False
    if kind == "distinct_subset":
        sub = rng.choice([("amount",), ("ride_date", "amount"), ("rental_id", "amount")])
        sub = tuple(c for c in sub if c in cols) or ("amount",)
        return f"SELECT DISTINCT {', '.join(sub)} FROM ({x})", sub, False
    sub = rng.choice([("amount",), ("ride_date", "amount")])
    sub = tuple(c for c in sub if c in cols) or ("amount",)
    return f"SELECT {', '.join(sub)} FROM ({x}) GROUP BY {', '.join(str(i + 1) for i in range(len(sub)))}", sub, False


def aggregate(rng: random.Random, cols: tuple[str, ...]) -> tuple[str, str]:
    """(выражение агрегата, пояснение «нужен LIMIT 1»)."""
    options = ["COUNT(*)", "COUNT(*)"]
    if "amount" in cols:
        options += ["SUM(amount)", "SUM(amount)", "AVG(amount)", "MEDIAN(amount)", "MIN(amount)", "MAX(amount)", "SUM(DISTINCT amount)",
                    "array_agg(amount ORDER BY amount)", "SUM(amount) OVER ()", "AVG(amount) OVER ()", "percentile_cont(0.5) WITHIN GROUP (ORDER BY amount)"]
    if "rental_id" in cols:
        options += ["COUNT(rental_id)", "COUNT(DISTINCT rental_id)", "string_agg(CAST(rental_id AS VARCHAR), ',' ORDER BY rental_id)"]
    agg = rng.choice(options)
    return agg, "LIMIT 1" if "OVER ()" in agg else ""


def generate(rng: random.Random) -> str:
    cols, rn = ALL, False
    x = "SELECT * FROM {T}"
    for _ in range(rng.choice([0, 1, 1, 2, 2, 3])):
        x, cols, rn = wrap(rng, x, cols, rn)
    agg, tail = aggregate(rng, cols)
    where = f" WHERE {rng.choice(FILTERS)}" if rn and rng.random() < 0.8 else ""
    return f"SELECT {agg} FROM ({x}){where} {tail}".strip()


def norm(rows) -> list:
    def one(v):
        if isinstance(v, float):
            return round(v, 6)
        if hasattr(v, "as_tuple") or isinstance(v, __import__("decimal").Decimal):
            return round(float(v), 6)
        if isinstance(v, list):
            return tuple(one(i) for i in v)
        return v
    return sorted(tuple(one(v) for v in row) for row in rows)


def test_checks_never_say_clean_when_the_number_changes_without_repeats() -> None:
    con = connection()
    con.execute("CREATE SEQUENCE seq")
    rng = random.Random(SEED)
    checker = SqlChecker(None, ids=("Ч-02",))
    stats: Counter = Counter()
    silent: list[str] = []
    for i in range(N):
        sql = generate(rng)
        variant = ("none", "verified", "assumed")[i % 3]
        try:
            dirty = norm(con.execute(sql.replace("{T}", "rentals")).fetchall())
            clean = norm(con.execute(sql.replace("{T}", "rentals_clean")).fetchall())
        except duckdb.Error:
            stats["skipped"] += 1
            continue
        request = build_request({"sql": sql.replace("{T}", "rentals")}, knowledge(variant))
        state = checker.check_text(request)[0].result
        differ = dirty != clean
        stats[("differ" if differ else "same", state.value)] += 1
        if differ and state is CheckState.CLEAN:
            silent.append(f"[{variant}] {sql.replace('{T}', 'rentals')}")
    total = sum(v for k, v in stats.items() if k != "skipped")
    same = sum(v for k, v in stats.items() if k != "skipped" and k[0] == "same")
    false_alarm = stats[("same", "warning")]
    unchecked = stats[("same", "not_checked")]
    print(f"\nзапросов {total} (пропущено {stats['skipped']}), число меняется {total - same}, молчаливых {len(silent)}, "
          f"ложных тревог {false_alarm} ({100 * false_alarm / max(same, 1):.1f}% от верных), «не проверено» {unchecked} "
          f"({100 * unchecked / max(same, 1):.1f}%); {dict(stats)}")
    assert not silent, "\n".join(silent[:15]) + f"\n... всего {len(silent)}"
    assert total > N * 0.7
