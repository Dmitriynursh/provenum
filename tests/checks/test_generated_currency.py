"""Генератор запросов с валютой (Ч-08) и ответом человека `currency_policy`: верное число берётся из данных.

Данные: суммы в трёх валютах, итоги по валютам, общий сложенный итог и итог в тенге различны. Значение, которое вернул запрос, верно,
если это итог одной валюты или итог в одной валюте после перевода по курсу. Ответ `separate`: верны только итоги одной валюты;
`convert`: только итог после перевода; `as_is`: любое число по решению человека. Запрос с неверным числом при «чисто» — молчаливая ошибка,
их должно быть 0. `ANALYST_GEN_N` запросов, зерно `ANALYST_GEN_SEED`.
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
SEED = int(os.environ.get("ANALYST_GEN_SEED", "20260103"))

TABLES = (
    Table("payments", (Column("pay_id", "bigint"), Column("amount", "numeric(12,2)"), Column("currency", "text"))),
    Table("fx", (Column("currency", "text"), Column("rate", "numeric(12,4)"))),
)
ROWS = [(1, 100, "KZT"), (2, 200, "KZT"), (3, 30, "USD"), (4, 50, "USD"), (5, 70, "USD"), (6, 7, "EUR"), (7, 11, "EUR")]
RATES = {"KZT": 1, "USD": 470, "EUR": 510}


def knowledge(policy: str) -> CaseKnowledge:
    unit = {"column": "amount", "unit_column": "currency"}
    if policy:
        unit["currency_policy"] = policy
    return CaseKnowledge(
        TABLES,
        (
            Fact("k1", "payments", FactKind.KEY, "ключ", {"columns": ["pay_id"], "unique": True}, FactStatus.VERIFIED),
            Fact("k2", "fx", FactKind.KEY, "ключ", {"columns": ["currency"], "unique": True}, FactStatus.VERIFIED),
            Fact("u1", "payments", FactKind.UNIT, "валюта", unit, FactStatus.CONFIRMED if policy else FactStatus.ASSUMED, (), True),
        ),
    )


def connection() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("CREATE TABLE payments (pay_id BIGINT, amount DECIMAL(12,2), currency TEXT)")
    for r in ROWS:
        c.execute("INSERT INTO payments VALUES (?, ?, ?)", r)
    c.execute("CREATE TABLE fx (currency TEXT, rate DECIMAL(12,4))")
    for k, v in RATES.items():
        c.execute("INSERT INTO fx VALUES (?, ?)", (k, v))
    return c


def _subsets():
    names = list(RATES)
    for mask in range(1, 2 ** len(names)):
        yield [c for i, c in enumerate(names) if mask >> i & 1]


RAW_SINGLE = {float(sum(a for _i, a, cur in ROWS if cur == c)) for c in RATES}
CONV_SINGLE = {float(sum(a * RATES[cur] for _i, a, cur in ROWS if cur == c)) for c in RATES}
CONV_ANY = {float(sum(a * RATES[cur] for _i, a, cur in ROWS if cur in sub)) for sub in _subsets()}
SOURCES = [
    ("payments p", False), ("(SELECT * FROM payments) p", False),
    ("payments p JOIN fx f ON f.currency = p.currency", True), ("(SELECT p.*, f.rate FROM payments p JOIN fx f ON f.currency = p.currency) p", True),
]
WHERES = ["", "", "WHERE p.currency = 'KZT'", "WHERE p.currency = 'USD'", "WHERE p.currency IN ('KZT', 'USD')", "WHERE p.currency = 'KZT' OR p.currency = 'USD'",
          "WHERE p.currency <> 'EUR'", "WHERE p.currency IN ('EUR')"]
CASE = "SUM(CASE WHEN p.currency = 'KZT' THEN p.amount WHEN p.currency = 'USD' THEN p.amount * 470 ELSE p.amount * 510 END)"


def generate(rng: random.Random) -> str:
    source, rated = rng.choice(SOURCES)
    exprs = ["SUM(p.amount)", "SUM(p.amount)", "SUM(p.amount) FILTER (WHERE p.currency = 'KZT')", CASE]
    if rated:
        exprs += ["SUM(p.amount * f.rate)", "SUM(p.amount * f.rate)", "SUM(f.rate * p.amount)"]
    expr = rng.choice(exprs)
    where = rng.choice(WHERES)
    if rng.random() < 0.3:
        return f"SELECT p.currency, {expr} FROM {source} {where} GROUP BY p.currency"
    return f"SELECT {expr} FROM {source} {where}"


def values(rows) -> list[float]:
    return [float(r[-1]) for r in rows if r[-1] is not None]


def right(policy: str, vals: list[float]) -> bool:
    """as_is: любое число; separate: итог одной валюты (сырой или в переводе); convert: итог после перевода (по любому набору валют);
    без ответа: любой из этих."""
    if policy == "as_is":
        return True
    allowed = {"convert": CONV_ANY, "separate": RAW_SINGLE | CONV_SINGLE, "": RAW_SINGLE | CONV_ANY}[policy]
    return all(any(abs(v - x) < 1e-6 for x in allowed) for v in vals)


def test_currency_checks_never_say_clean_on_a_wrong_number() -> None:
    con = connection()
    rng = random.Random(SEED)
    checker = SqlChecker(None, ids=("Ч-08",))
    stats: Counter = Counter()
    silent: list[str] = []
    policies = ("", "separate", "convert", "as_is")
    for i in range(N):
        sql = generate(rng)
        policy = policies[i % 4]
        try:
            vals = values(con.execute(sql).fetchall())
        except duckdb.Error:
            stats["skipped"] += 1
            continue
        state = checker.check_text(build_request({"sql": sql}, knowledge(policy)))[0].result
        ok = right(policy, vals)
        stats[("right" if ok else "wrong", state.value)] += 1
        if not ok and state is CheckState.CLEAN:
            silent.append(f"[{policy or 'нет ответа'}] {sql}")
    total = sum(v for k, v in stats.items() if k != "skipped")
    good = sum(v for k, v in stats.items() if k != "skipped" and k[0] == "right")
    print(f"\nзапросов {total} (пропущено {stats['skipped']}), неверное число у {total - good}, молчаливых {len(silent)}, "
          f"ложных тревог {stats[('right', 'warning')]} ({100 * stats[('right', 'warning')] / max(good, 1):.1f}%), "
          f"«не проверено» {stats[('right', 'not_checked')]}; {dict(stats)}")
    assert not silent, "\n".join(silent[:15]) + f"\n... всего {len(silent)}"
    assert total > N * 0.8
