"""Периоды действия, версии строк, несуммируемое, единицы, часовой пояс: на базе из других отраслей (SCHEMA3).

Каждый класс: «должно найти» и «должно промолчать». Решения идут по типам, ключам и данным; имя колонки только усиливает."""

from __future__ import annotations

import asyncio
import uuid

import asyncpg
import pytest

from analyst.contracts import FactKind, FactStatus
from analyst.knowledge import KnowledgeStore, learn_project
from analyst.sources import PostgresConfig, PostgresExecutor


@pytest.fixture(scope="module")
def k3(pg: dict, tmp_path_factory):
    """Один раз на модуль: база, изучение, знания (читаются синхронно)."""
    import importlib.util
    import pathlib

    # conftest.py с таким именем есть и в других папках тестов: берём файл именно этой папки
    spec = importlib.util.spec_from_file_location("knowledge_conftest", pathlib.Path(__file__).parent / "conftest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    SCHEMA3 = mod.SCHEMA3

    name = f"t_kn_{uuid.uuid4().hex[:12]}"
    root = tmp_path_factory.mktemp("k3")
    a, r = pg["admin"], pg["reader"]

    async def run():
        adm = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database="postgres")
        await adm.execute(f'create database "{name}"')
        await adm.close()
        c = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database=name)
        await c.execute(SCHEMA3)
        await c.execute("analyze")
        for q in (f'grant connect on database "{name}" to "{r["user"]}"', f'grant usage on schema public to "{r["user"]}"',
                  f'grant select on all tables in schema public to "{r["user"]}"'):
            await c.execute(q)
        await c.close()
        try:
            ex = PostgresExecutor(PostgresConfig(pg["host"], pg["port"], name, r["user"], r["password"], ssl="disable"), "s", root / "res")
            res = await learn_project(ex, "s", root / "proj")
            return res
        finally:
            adm = await asyncpg.connect(host=pg["host"], port=pg["port"], user=a["user"], password=a["password"], database="postgres")
            await adm.execute("select pg_terminate_backend(pid) from pg_stat_activity where datname = $1", name)
            await adm.execute(f'drop database if exists "{name}"')
            await adm.close()

    res = asyncio.run(run())
    return KnowledgeStore(root / "proj"), res


def of(st, table, kind):
    return [f for f in st.facts(f"public.{table}") if f.kind is kind]


def dates(st, table):
    return {f.data["column"]: f for f in of(st, table, FactKind.DATE)}


# --- 1. периоды действия ---------------------------------------------------------------------------------------------


def test_validity_pair_is_found_with_chain_open_end_and_inclusion(k3) -> None:
    st, _ = k3
    d = dates(st, "staff_post")
    assert d["since"].data["role"] == "valid_from" and d["since"].data["pair"] == "until"
    assert d["until"].data["role"] == "valid_to" and d["until"].data["pair"] == "since"
    assert d["until"].data["open_end"] is None and d["until"].data["end_inclusive"] is False  # конец не входит: следующий начинается в день конца
    t = [f for f in of(st, "staff_post", FactKind.TABLE) if "entity" in f.data]
    assert len(t) == 1 and t[0].data["role"] == "периоды" and t[0].data["entity"] == ["emp"] and t[0].data["overlap"] == 0.0
    assert all(f.status is FactStatus.ASSUMED for f in (*d.values(), *t))
    # конец входит: следующий период начинается на день позже
    r = dates(st, "room_rate")
    assert r["d2"].data["role"] == "valid_to" and r["d2"].data["end_inclusive"] is True and r["d1"].data["pair"] == "d2"


def test_validity_pair_with_placeholder_end(k3) -> None:
    st, _ = k3
    d = dates(st, "contract_pt")
    assert d["start_dt"].data["role"] == "valid_from" and d["end_dt"].data["open_end"] == "9999-12-31" and d["end_dt"].data["end_inclusive"] is None
    assert [f for f in of(st, "contract_pt", FactKind.TABLE) if "entity" in f.data][0].data["entity"] == []


def test_validity_pair_is_not_a_rival_of_the_main_date(k3) -> None:
    st, res = k3
    for table in ("staff_post", "room_rate", "contract_pt", "rate_card"):
        assert not [f for f in of(st, table, FactKind.DATE) if f.data["role"] in ("main", "other")], table
    assert not [q for q in st.questions() + () if "несколько дат" in q.question.text and ("staff_post" in q.question.text or "contract_pt" in q.question.text)]


def test_lifecycle_dates_are_not_a_validity_pair(k3) -> None:
    """Открыто/закрыто: у каждой строки своя пара, цепочки и заглушек нет — это две даты жизни заявки, а не период действия."""
    st, _ = k3
    d = dates(st, "ticket")
    assert {d["opened"].data["role"], d["closed"].data["role"]} == {"main", "other"}
    assert not [f for f in of(st, "ticket", FactKind.TABLE) if "entity" in f.data]


# --- 2. версии и попытки ---------------------------------------------------------------------------------------------


def test_version_and_attempt_counters_are_found(k3) -> None:
    st, _ = k3
    (v,) = [f for f in of(st, "doc_ver", FactKind.KEY) if f.data.get("version")]
    assert v.data["entity"] == ["doc"] and v.data["version"] == "ver" and set(v.data["columns"]) == {"doc", "ver"}
    assert 0.6 < v.data["multi_share"] < 0.75 and v.status is FactStatus.ASSUMED and v.affects_numbers
    (e,) = [f for f in of(st, "exam_try", FactKind.KEY) if f.data.get("version")]
    assert set(e.data["entity"]) == {"student", "exam"} and e.data["version"] == "attempt"
    # вопросов не больше десяти по важности: версия в них не обязана быть, но вопросы про версии и периоды задаются
    assert any("на разные даты" in q.question.text for q in st.questions())


def test_order_lines_are_not_versions(k3) -> None:
    """Номер строки 1…5 в расписании: описательные колонки меняются от строки к строке, имени «версия» нет."""
    st, _ = k3
    assert not [f for f in of(st, "lesson", FactKind.KEY) if f.data.get("version")]


# --- 3. числа, похожие на код -----------------------------------------------------------------------------------------


def test_numeric_code_needs_proof(k3) -> None:
    st, res = k3
    by_comment = [f for f in of(st, "stay", FactKind.CODE) if f.data["column"] == "status_code"]
    assert len(by_comment) == 1 and any(e["by"] == "comment" for e in by_comment[0].evidence)
    decoded = [f for f in of(st, "stay", FactKind.CODE) if f.data["column"] == "kind_c"]
    assert len(decoded) == 1 and decoded[0].status is FactStatus.VERIFIED and decoded[0].data["values"]["1"] == "плановая"
    # балл, численность, порядковый номер: числа с малым числом значений, доказательств справочника нет — не утверждаем
    shown = {f.data["column"] for f in of(st, "stay", FactKind.CODE)}
    assert not shown & {"score", "headcount", "seq", "ward"}
    assert {"public.stay.score", "public.stay.seq"} <= set(res.report["skipped_low_cardinality_int"])


# --- 4. поток против остатка ------------------------------------------------------------------------------------------


def test_stock_needs_persistence_not_only_a_grid(k3) -> None:
    st, _ = k3
    (s,) = [f for f in of(st, "bed_day", FactKind.MEASURE) if f.data["name"] == "occupied"]
    assert s.data["additive"] == "не по времени" and s.status is FactStatus.ASSUMED
    assert any(e.get("persistence") and e["persistence"]["corr"] > 0.7 for e in s.evidence)
    # длительность за день лежит на той же сетке «сущность × дата», но от даты к дате не связана: поток, а не остаток
    assert not [f for f in of(st, "sensor_day", FactKind.MEASURE) if f.data.get("additive") == "не по времени"]
    assert not [f for f in of(st, "sensor_day", FactKind.TABLE) if f.data.get("role") == "остатки"]


def test_likeness_of_values_is_an_open_question_and_a_surrogate_key_is_no_measure(k3) -> None:
    """Величина за месяц похожа на прошлый месяц не хуже остатка: по данным их не различить, решает человек. Номер строки справочника — не величина."""
    st, _ = k3
    got = {f.data["name"] for f in of(st, "mart_output_month", FactKind.MEASURE) if f.data.get("additive") == "не по времени"}
    assert "shop_sk" not in got and "stock_t" in got, got
    q = next(q for q in st.questions() if q.kind == "stock_or_flow" and q.table.endswith("mart_output_month"))
    assert "flow" in q.option_ids


# --- 5. несуммируемое --------------------------------------------------------------------------------------------------


def test_non_additive_by_data_and_by_name(k3) -> None:
    st, _ = k3
    m = {f.data["name"]: f for f in of(st, "lab", FactKind.MEASURE) if f.data.get("additive") == "нет"}
    assert {"pass_ratio", "unit_p", "a1", "temp_c", "quiz_score"} <= set(m)
    assert any(e["by"] == "data" for e in m["pass_ratio"].evidence)  # доля: все значения от 0 до 1
    # цена за единицу — по данным: цена × количество = сумма; имена a1, a2, a3 ничего не говорят
    assert any(e["by"] == "data" and e.get("product_of") == ["a2"] and e["equals"] == "a3" for e in m["a1"].evidence)
    # температура и оценка — только по имени: так и сказано, статус не выше assumed
    assert all(f.status is FactStatus.ASSUMED for f in m.values()) and "по имени" in m["temp_c"].text
    # количество, сумма, численность складывать можно: ничего не утверждаем
    assert not {"qty", "a2", "a3", "line_total", "headcount"} & set(m)


# --- 6. «код повторяется по периодам» только к периодам и снимкам -----------------------------------------------------


def test_versioned_relation_only_to_periods_and_snapshots(k3) -> None:
    st, _ = k3
    good = [f for f in of(st, "rate_use", FactKind.RELATION) if f.data["to"] == "public.rate_card"]
    assert len(good) == 1 and good[0].data["type"] == "many_to_many" and good[0].data["versioned_by"] == ["d1"]
    # события одного объекта (много строк на код, даты случайные) — не периоды и не снимки
    assert not [f for f in of(st, "evt_use", FactKind.RELATION) if f.data["to"] == "public.dim_event"]


# --- 7. неденежные единицы ---------------------------------------------------------------------------------------------


def test_non_money_units(k3) -> None:
    st, _ = k3
    u = {f.data["column"]: f for f in of(st, "work_log", FactKind.UNIT)}
    assert {k: u[k].data["unit"] for k in ("duration_hours", "wait_min", "humidity_pct", "distance_km")} == {
        "duration_hours": "час", "wait_min": "минута", "humidity_pct": "процент", "distance_km": "километр"
    }
    assert u["eff"].data["unit"] == "градус" and u["eff"].evidence[0]["by"] == "comment"  # единица названа в комментарии
    assert u["mass"].data["unit_column"] == "mass_unit"  # единица в соседней колонке
    lookup = [f for f in of(st, "meas", FactKind.UNIT) if f.data["column"] == "val"]
    assert len(lookup) == 1 and lookup[0].data["unit_lookup"]["table"] == "public.uom" and lookup[0].data["unit_column"] == "unit_id"
    # деньги без единицы, номера и коды единицами не называются
    assert "amount" not in u and "wid" not in u
    assert not of(st, "stay", FactKind.UNIT) and not of(st, "exam_try", FactKind.UNIT)


# --- 8. часовой пояс ----------------------------------------------------------------------------------------------------


def test_timezone_of_every_date(k3) -> None:
    st, _ = k3
    d = dates(st, "login_log")
    assert d["at_utc"].data["timezone"] == "utc_stored"
    assert d["at_local"].data["timezone"] == "unknown" and d["d"].data["timezone"] == "unknown"
    assert all("timezone" in f.data for f in st.facts() if f.kind is FactKind.DATE)


# --- уточнения: сущность без порога повторов, события, попытки с датой, длинный ключ, направление связи ---------------------


def test_periods_found_when_most_entities_have_one_row_and_key_lacks_the_start(k3) -> None:
    st, _ = k3
    d = dates(st, "transfer")
    assert d["since"].data["role"] == "valid_from" and d["until"].data["role"] == "valid_to"
    t = [f for f in of(st, "transfer", FactKind.TABLE) if "entity" in f.data]
    assert len(t) == 1 and t[0].data["entity"] == ["emp"] and t[0].data["overlap"] == 0.0


def test_start_and_end_of_one_event_is_a_duration_not_a_period(k3) -> None:
    st, _ = k3
    d = dates(st, "session_log")
    assert d["finished"].data["role"] == "other" and d["finished"].data["pair"] == "started"
    assert d["started"].data["role"] == "main" and "pair" not in d["started"].data  # начало может быть главной датой
    assert not [f for f in of(st, "session_log", FactKind.TABLE) if "entity" in f.data]
    assert not [f for f in d.values() if f.data["role"] in ("valid_from", "valid_to")]


def test_names_only_with_open_end_stays_a_period_with_assumed(k3) -> None:
    """Цепочки нет, конец часто пуст, имена «с — по»: событие или период — не различить, остаётся период, assumed."""
    st, _ = k3
    d = dates(st, "rule_cfg")
    assert d["eff_from"].data["role"] == "valid_from" and d["eff_to"].data["open_end"] is None
    assert all(f.status is FactStatus.ASSUMED for f in d.values())


def test_attempts_where_everything_changes_are_found_by_the_date(k3) -> None:
    st, _ = k3
    (v,) = [f for f in of(st, "quiz_round", FactKind.KEY) if f.data.get("version")]
    assert v.data["version"] == "round_no" and set(v.data["entity"]) == {"student", "quiz"}
    assert any(e.get("date_grows_with_number", {}).get("date_column") == "taken" for e in v.evidence)


def test_document_lines_with_a_common_date_are_not_versions(k3) -> None:
    st, _ = k3
    assert not [f for f in of(st, "doc_lines", FactKind.KEY) if f.data.get("version")]
    assert not [f for f in of(st, "lesson", FactKind.KEY) if f.data.get("version")]


def test_version_in_a_long_key_with_a_date_in_the_entity(k3) -> None:
    st, _ = k3
    (v,) = [f for f in of(st, "monthly_ver", FactKind.KEY) if f.data.get("version")]
    assert v.data["version"] == "ver" and set(v.data["entity"]) == {"entity", "month", "kind"}
    assert any(e.get("date_grows_with_number", {}).get("date_column") == "saved" for e in v.evidence)


def test_no_relation_from_a_dictionary_into_a_periods_table(k3) -> None:
    st, _ = k3
    assert not [f for f in of(st, "item_dict", FactKind.RELATION)]  # справочник: код уникален, направление обратное
    (r,) = [f for f in of(st, "item_price", FactKind.RELATION) if f.data["to"] == "public.item_dict"]
    assert r.data["type"] == "many_to_one" and r.data["from"] == ["icode"] and r.data["to_columns"] == ["icode"]
    assert not [f for f in of(st, "item_price", FactKind.RELATION) if f.data.get("only_with_date")]


def test_end_inclusive_true_false_null_only_by_data(k3) -> None:
    st, _ = k3

    def incl(t: str) -> object:
        d = dates(st, t)
        assert d["s_from"].data["role"] == "valid_from"
        return d["s_to"].data["end_inclusive"]

    assert incl("per_excl") is False  # конец = начало следующего
    assert incl("per_incl") is True  # конец + 1 день = начало следующего
    assert incl("per_mixed") is None  # смешанные стыки
    assert incl("per_small") is None  # мало пар


def test_decisions_on_every_question_of_the_semantics_schema(k3, tmp_path) -> None:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    from decisions_check import check_decisions

    st, _ = k3
    seen = check_decisions(st.root, tmp_path)
    assert seen, seen


def test_iso_currency_word_in_a_money_column_name_is_a_unit_by_name() -> None:
    from analyst.knowledge.semantics import iso_currency_in_name as iso

    assert iso("amount_kzt") == "KZT" and iso("sum_usd") == "USD" and iso("Цена RUB") == "RUB" and iso("total_amount_eur") == "EUR"
    assert iso("amount_TRY") == "TRY" and iso("price_all_items") is None and iso("amount_try") is None  # обычное слово без заглавных
    assert iso("top_speed") is None and iso("mad_count") is None and iso("cup_size") is None  # колонка не денежная
    assert iso("rate_to_kzt") is None and iso("amount") is None  # не денежная колонка и одно слово
