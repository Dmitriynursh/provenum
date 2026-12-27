"""Промахи, найденные на чужой базе: каждый пункт проверен на своей базе с другими именами (SCHEMA2 в conftest)."""

from __future__ import annotations

import pytest

from analyst.contracts import FactKind, FactStatus
from analyst.knowledge import DiscoverConfig, KnowledgeStore, learn_project

pytestmark = pytest.mark.anyio

SQL = {
    "a.sql": "select sum(amt_cent) / 100.0 as s from vis where d_visit >= {{period.start}} and d_visit < {{period.end}}",
    "b.sql": "select count(*) from vis v join pay p on p.vis = v.vid where v.d_visit >= '2025-01-01'",
    "c.sql": "select sum(amt_cent)/100 from ledger where dt <> ''; select * from vis where d_visit >= '2025-01-01'",
}


@pytest.fixture
async def learned2(executor2, tmp_path):
    d = tmp_path / "sql"
    d.mkdir()
    for n, t in SQL.items():
        (d / n).write_text(t, encoding="utf8")
    project = tmp_path / "proj2"
    base = ("humans", "vis", "pay", "pay2", "tariff", "vis_lines", "vis_arch", "ledger", "stf", "tmp_x")  # без таблиц второго набора
    cfg = DiscoverConfig(tables=tuple(f"public.{t}" for t in base))
    res = await learn_project(executor2, "s", project, sql_dir=d, config=cfg)
    return KnowledgeStore(project), res


def of(st, table, kind):
    return [f for f in st.facts(table) if f.kind is kind]


async def test_relation_by_column_equal_to_table_name(learned2) -> None:
    st, _ = learned2
    rel = [f for f in of(st, "public.pay", FactKind.RELATION) if f.data["to"] == "public.vis"]
    assert len(rel) == 1 and rel[0].data["from"] == ["vis"] and rel[0].data["matched_share"] == 1.0
    assert rel[0].data["type"] == "one_to_one"  # у платежа одна запись на приём
    assert any(e["by"] == "name" for e in rel[0].evidence)


async def test_unsupported_match_is_not_written_but_stays_in_the_report(learned2) -> None:
    st, res = learned2
    # pay2.x1 целиком лежит в номерах vis.vid (700001…), но ни имени, ни внешнего ключа, ни .sql: в знания не пишем
    assert not [f for f in of(st, "public.pay2", FactKind.RELATION)]
    rows = [r for r in res.report["relations_without_basis"] + res.report["false_candidates"] if "pay2" in r.get("relation", "")]
    assert rows and ("довода нет" in rows[0]["why"] or "ключ таблицы совпал" in rows[0]["why"])


async def test_coverage_alone_never_makes_a_relation(learned2) -> None:
    st, res = learned2
    assert not [f for f in of(st, "public.tmp_x", FactKind.RELATION)]  # покрытие 100%, но довода нет
    assert any("tmp_x" in r["relation"] for r in res.report["relations_without_basis"])


async def test_versioned_reference_needs_date(learned2) -> None:
    st, _ = learned2
    rel = [f for f in of(st, "public.vis_lines", FactKind.RELATION) if f.data["to"] == "public.tariff"]
    assert len(rel) == 1
    r = rel[0]
    assert r.data["type"] == "many_to_many" and r.data["only_with_date"] is True and r.data["versioned_by"] == ["d_from"]
    assert r.data["to_columns"] == ["tar_code"] and r.affects_numbers
    q = [q for q in st.questions() if "tariff" in q.question.text and "дат" in q.question.text]
    assert q and any("vis_lines" in x or "vis." in x or "d_visit" in x for x in q[0].question.options)
    # ключ справочника — «код + дата»; связь «много к одному» по одному коду не объявляется
    assert not [f for f in of(st, "public.vis_lines", FactKind.RELATION) if f.data["to"] == "public.tariff" and f.data["type"] == "many_to_one"]


async def test_price_is_not_stock_and_two_dates_are_not_snapshots(learned2) -> None:
    st, _ = learned2
    m = of(st, "public.tariff", FactKind.MEASURE)
    assert [f.data["name"] for f in m] == ["price"] and m[0].data["additive"] == "нет"
    assert not [f for f in st.facts() if f.kind is FactKind.MEASURE and f.data.get("additive") == "не по времени"]


async def test_sql_period_beats_data_signs_and_is_explained(learned2) -> None:
    st, _ = learned2
    dates = {d.data["column"]: d for d in of(st, "public.vis", FactKind.DATE)}
    assert dates["d_visit"].data["role"] == "main" and dates["d_reg"].data["role"] == "other"
    q = [q for q in st.questions() if q.kind == "main_date" and {"date:d_reg", "date:d_visit"} <= set(q.option_ids)][0]
    assert ".sql" in q.why and "d_visit" in q.why and "d_reg" in q.why  # сказано и про расхождение с признаками данных


async def test_date_constant_filter_is_not_a_rule(learned2) -> None:
    st, _ = learned2
    assert not [f for f in of(st, "public.vis", FactKind.RULE)]


async def test_reference_table_date_is_not_main(learned2) -> None:
    st, _ = learned2
    (born,) = of(st, "public.humans", FactKind.DATE)
    assert born.data["role"] == "other" and not born.affects_numbers
    assert not [q for q in st.questions() if "humans" in q.question.text and "дат" in q.question.text]


async def test_small_numbers_are_not_a_dictionary_without_proof(learned2) -> None:
    st, res = learned2
    # vq — количество 1…3: ни комментария, ни справочника, ни расшифровки: списком кодов не называем
    assert not [f for f in of(st, "public.vis", FactKind.CODE) if f.data["column"] == "vq"]
    assert "public.vis.vq" in res.report["skipped_low_cardinality_int"]


async def test_text_date_dd_mm_yyyy(learned2) -> None:
    st, _ = learned2
    (d,) = of(st, "public.ledger", FactKind.DATE)
    assert d.data["column"] == "dt" and d.data["format"] == "dmy_text" and d.status is FactStatus.ASSUMED
    assert d.data["min"] is None  # по буквам даты не сравнивают


async def test_scale_from_sql_goes_to_unit_knowledge(learned2) -> None:
    st, _ = learned2
    u = [f for f in st.facts() if f.kind is FactKind.UNIT and f.data.get("factor")]
    cols = {(f.table, f.data["column"]): f for f in u}
    assert ("public.vis", "amt_cent") in cols and ("public.ledger", "amt_cent") in cols
    f = cols[("public.vis", "amt_cent")]
    assert f.data["factor"] == 0.01 and f.status is FactStatus.ASSUMED and f.affects_numbers
    assert any("amt_cent" in q.question.text and "0,01" not in "" for q in st.questions())


async def test_old_copy_of_table_gets_a_question(learned2) -> None:
    st, _ = learned2
    copy = [f for f in of(st, "public.vis_arch", FactKind.TABLE) if f.data.get("copy_of")]
    assert len(copy) == 1 and copy[0].data["copy_of"] == "public.vis" and copy[0].data["key_share"] == 1.0
    assert copy[0].data["equal_share"] == 1.0 and copy[0].affects_numbers
    assert any("vis_arch" in q.question.text and "копи" in q.question.text for q in st.questions())
    assert not of(st, "public.vis", FactKind.TABLE)[0].data.get("role") == "копия"


async def test_near_unique_column_is_flagged(learned2) -> None:
    st, _ = learned2
    f = [f for f in of(st, "public.humans", FactKind.KEY) if f.data["columns"] == ["tax_no"]]
    assert len(f) == 1 and f[0].data["unique"] is False and f[0].data["near_unique"] is True and f[0].data["duplicate_rows"] == 20
    assert f[0].status is FactStatus.REJECTED
    assert any("tax_no" in q.question.text and "дважды" in q.question.text for q in st.questions())


async def test_timestamp_not_taken_as_extra_key(learned2) -> None:
    st, _ = learned2
    keys = [f for f in st.facts("public.vis") if f.kind in (FactKind.KEY, FactKind.GRAIN) and f.data.get("unique")]
    assert [f.data["columns"] for f in keys] == [["vid"]]
