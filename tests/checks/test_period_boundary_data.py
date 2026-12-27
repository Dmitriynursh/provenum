"""Периоды встык на данных: проверка права, только если молчит ровно на тех формах сравнения, где после соединения
строк столько же, сколько фактов (не больше — удвоение на стыке, и не меньше — потерянный последний день).

Таблицы в DuckDB, три варианта знания `end_inclusive` (false, true, не выяснено). Те же формы идут в проверки текстом.
"""

from __future__ import annotations

import duckdb
import pytest

from analyst.checks import SqlChecker
from analyst.checks.evaluate import DEFAULT_CASES, build_request, load_knowledge
from analyst.contracts import CheckState

KN = load_knowledge(DEFAULT_CASES)["full"]
IDS = ("Ч-02", "Ч-03", "Ч-14", "Ч-15")

# Периоды встык. «Не включительный» конец: конец одного = начало следующего; «включительный»: следующий — на день позже.
# Два набора: с закрытыми периодами (формы, которые не знают про открытый конец) и с открытым последним периодом.
def _readings(days: list[str]) -> list[tuple[int, str, int]]:
    return [(1, d, 1) for d in days]


STITCHED = {
    False: {  # закрытые
        "tariff": [(1, 10, "2026-01-01", "2026-02-01"), (1, 20, "2026-02-01", "2026-03-01"), (1, 30, "2026-03-01", "2026-04-01")],
        "reading": _readings(["2026-01-01", "2026-01-15", "2026-02-01", "2026-02-20", "2026-03-01", "2026-03-15"]),
    },
    True: {  # последний открыт
        "tariff": [(1, 10, "2026-01-01", "2026-02-01"), (1, 20, "2026-02-01", "2026-03-01"), (1, 30, "2026-03-01", None)],
        "reading": _readings(["2026-01-01", "2026-01-15", "2026-02-01", "2026-02-20", "2026-03-01", "2026-03-15"]),
    },
}
INCLUSIVE = {
    False: {
        "tariff": [(1, 10, "2026-01-01", "2026-01-31"), (1, 20, "2026-02-01", "2026-02-28"), (1, 30, "2026-03-01", "2026-03-31")],
        "reading": _readings(["2026-01-15", "2026-01-31", "2026-02-10", "2026-02-28", "2026-03-01", "2026-03-31"]),
    },
    True: {
        "tariff": [(1, 10, "2026-01-01", "2026-01-31"), (1, 20, "2026-02-01", "2026-02-28"), (1, 30, "2026-03-01", None)],
        "reading": _readings(["2026-01-15", "2026-01-31", "2026-02-10", "2026-02-28", "2026-03-01", "2026-03-31"]),
    },
}
VARIANTS = {  # знание end_inclusive -> (таблица фактов, таблица периодов, наборы данных)
    "false": ("reading", "tariff", STITCHED),
    "true": ("reading_day", "tariff_day", INCLUSIVE),
    "unknown": ("reading_unk", "tariff_unk", STITCHED),
}
X = "r.read_on"
FORMS = {
    "between": f" AND {X} BETWEEN t.valid_from AND t.valid_to",
    "le_end": f" AND t.valid_from <= {X} AND {X} <= t.valid_to",
    "lt_end": f" AND t.valid_from <= {X} AND {X} < t.valid_to",
    "coalesce_lt": f" AND t.valid_from <= {X} AND {X} < COALESCE(t.valid_to, DATE '9999-12-31')",
    "coalesce_le": f" AND t.valid_from <= {X} AND {X} <= COALESCE(t.valid_to, DATE '9999-12-31')",
    "or_null_gt": f" AND t.valid_from <= {X} AND (t.valid_to IS NULL OR t.valid_to > {X})",
    "or_null_ge": f" AND t.valid_from <= {X} AND (t.valid_to IS NULL OR t.valid_to >= {X})",
    "current": " WHERE t.valid_to IS NULL",
    "only_start": f" AND t.valid_from <= {X}",
    "only_end": f" AND {X} < t.valid_to",
}


STRICT_FORMS = {"lt_end", "coalesce_lt", "or_null_gt"}  # строгое сравнение с концом
OPEN_FORMS = {"coalesce_lt", "coalesce_le", "or_null_gt", "or_null_ge", "current"}  # знают про открытый конец


def build_db(facts: str, periods: str, data: dict) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("CREATE SCHEMA util")
    con.execute(f"CREATE TABLE util.{periods} (service_id INTEGER, rate DOUBLE, valid_from DATE, valid_to DATE)")
    con.execute(f"CREATE TABLE util.{facts} (service_id INTEGER, read_on DATE, volume DOUBLE)")
    for row in data["tariff"]:
        con.execute(f"INSERT INTO util.{periods} VALUES (?, ?, ?, ?)", row)
    for row in data["reading"]:
        con.execute(f"INSERT INTO util.{facts} VALUES (?, ?, ?)", row)
    return con


def sql(select: str, facts: str, periods: str, cond: str) -> str:
    return f"SELECT {select} FROM util.{facts} r JOIN util.{periods} t ON t.service_id = r.service_id{cond}"


def silent(query: str) -> bool:
    request = build_request({"sql": query}, KN)
    found = SqlChecker(None, ids=IDS).check_text(request)
    return all(f.result is CheckState.CLEAN for f in found)


@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("form", FORMS)
def test_silent_exactly_when_rows_equal_facts(variant: str, form: str) -> None:
    facts, periods, sets = VARIANTS[variant]
    data = sets[form in OPEN_FORMS]
    con = build_db(facts, periods, data)
    n_facts = len(data["reading"])
    rows = con.execute(sql("COUNT(*)", facts, periods, FORMS[form])).fetchone()[0]
    quiet = silent(sql("SUM(r.volume * t.rate)", facts, periods, FORMS[form]))
    equal = rows == n_facts
    if variant == "unknown" and form in STRICT_FORMS:
        # дублей нет, но конец может оказаться включительным и последний день потеряется: честно «не проверено»
        assert equal and not quiet, f"unknown/{form}: строк {rows}, фактов {n_facts}, проверки молчат: {quiet}"
        return
    assert quiet == equal, f"{variant}/{form}: строк {rows}, фактов {n_facts}, проверки молчат: {quiet}"


def test_the_data_really_distinguish_the_forms() -> None:
    """Страховка теста: на стыке есть формы, где строк больше, столько же и меньше, чем фактов."""
    counts = {}
    for variant in ("false", "true"):
        facts, periods, sets = VARIANTS[variant]
        for form in FORMS:
            data = sets[form in OPEN_FORMS]
            con = build_db(facts, periods, data)
            counts[(variant, form)] = con.execute(sql("COUNT(*)", facts, periods, FORMS[form])).fetchone()[0] - len(data["reading"])
    assert counts[("false", "between")] > 0 and counts[("false", "lt_end")] == 0
    assert counts[("true", "between")] == 0 and counts[("true", "lt_end")] < 0
