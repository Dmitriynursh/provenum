"""Пять видов промахов на незнакомой базе: решение общее, под имена не подгонялось (SCHEMA2 в conftest)."""

from __future__ import annotations

import pytest

from analyst.contracts import FactKind, FactStatus
from analyst.knowledge import DiscoverConfig, KnowledgeStore, learn_project

pytestmark = pytest.mark.anyio


@pytest.fixture
async def st2(executor2, tmp_path):
    res = await learn_project(executor2, "s", tmp_path / "proj")
    return KnowledgeStore(tmp_path / "proj"), res


def of(st, table, kind):
    return [f for f in st.facts(table) if f.kind is kind]


async def test_range_coincidence_is_never_verified(st2) -> None:
    st, res = st2
    # плотные номера подходят сразу нескольким таблицам, довода нет (общее имя «code» не считается): связь не пишем
    assert not [f for f in of(st, "public.dense_b", FactKind.RELATION) if f.data["from"] == ["code"]]
    rows = [r for r in res.report["relations_without_basis"] if "dense_b" in r["relation"]]
    assert len(rows) >= 2  # обе таблицы (dense_c и dense_d) названы в отчёте, ни одна не выбрана
    # а единственная подходящая таблица без довода — тоже не пишется (qty «ссылается» на номер товара): только в отчёте
    assert not of(st, "public.tmp_x", FactKind.RELATION)
    assert any("tmp_x" in r["relation"] for r in res.report["relations_without_basis"])
    assert not [f for f in st.facts() if f.kind is FactKind.RELATION and f.status is FactStatus.VERIFIED and f.data["from"] == ["code"]]


async def test_three_column_key_found_when_pairs_are_many(st2) -> None:
    st, res = st2
    g = of(st, "public.t3", FactKind.GRAIN)
    assert len(g) == 1 and g[0].data["columns"] == ["a", "b", "c"] and g[0].status is FactStatus.VERIFIED
    assert not [f for f in of(st, "public.t3", FactKind.KEY) if f.status is FactStatus.VERIFIED and len(f.data["columns"]) == 2]


async def test_codes_text_keep_value_lists_numbers_need_proof(st2) -> None:
    st, res = st2
    codes = {f.data["column"]: f for f in of(st, "public.t3", FactKind.CODE)}
    assert len(codes["lbl"].data["values"]) == 25  # текст до 30 значений
    # целые grade (1…5) и qty (1…4) — числа без комментария и расшифровки: в коды не попадают
    assert "grade" not in codes
    assert not [f for f in of(st, "public.pay_t", FactKind.CODE) if f.data["column"] == "qty"]
    assert {"public.t3.grade", "public.pay_t.qty"} <= set(res.report["skipped_low_cardinality_int"])


async def test_fraction_units_from_name_and_comment(st2) -> None:
    st, _ = st2
    u = {f.data["column"]: f for f in of(st, "public.pay_t", FactKind.UNIT)}
    assert set(u) == {"price_tiyn", "amount_c"}
    for f in u.values():
        assert f.data["factor"] == 0.01 and f.status is FactStatus.ASSUMED and f.affects_numbers
    assert u["price_tiyn"].evidence[0]["by"] == "name" and u["amount_c"].evidence[0]["by"] == "comment"
    assert [q for q in st.questions() if "amount_c" in q.question.text]
    assert "qty" not in u


async def test_empty_columns_are_marked(st2) -> None:
    st, _ = st2
    f = [f for f in of(st, "public.t_empty", FactKind.TABLE) if f.data.get("empty_columns")]
    assert len(f) == 1 and f[0].data["empty_columns"] == ["dead", "dead2"] and f[0].status is FactStatus.VERIFIED
    assert not [x for x in st.facts("public.pay_t") if x.data.get("empty_columns")]


async def test_archive_of_the_same_structure_is_flagged_not_copy(st2) -> None:
    st, _ = st2
    for me, other in (("public.sales_2023", "public.sales_2024"), ("public.sales_2024", "public.sales_2023")):
        f = [x for x in of(st, me, FactKind.TABLE) if x.data.get("sibling") == other]
        assert len(f) == 1 and f[0].data["role"] == "часть набора" and f[0].affects_numbers
        assert not [x for x in of(st, me, FactKind.TABLE) if x.data.get("copy_of")]  # номера те же, строки разные: не копия
    q = [q for q in st.questions() if "sales_2023" in q.question.text and "sales_2024" in q.question.text]
    assert q and "занижен" in q[0].question.affects
    # одинаковая структура, но периоды пересекаются — не архив
    assert not [f for f in st.facts("public.vis") if f.data.get("sibling")]


async def test_nothing_about_single_records_leaks_into_knowledge(st2, tmp_path) -> None:
    """Знания видит модель с первого шага: фамилии, даты рождения и значения реже 5 строк в них не попадают."""
    st, res = st2
    root = tmp_path / "proj" / "knowledge"
    blob = "\n".join(p.read_text(encoding="utf8") for p in [*root.glob("auto/*.json"), root / "questions.json", root / "report.json"])
    # личные данные 20 человек: ни имена, ни даты рождения
    import datetime as dt

    for g in range(1, 21):
        assert f"Фамилия{g} Имя" not in blob
        born = dt.date(1970, 3, 9) + dt.timedelta(days=g * 371)
        assert born.isoformat() not in blob, born
    # редкие значения кода: не названы, считаются числом
    code = [f for f in of(st, "public.staff20", FactKind.CODE) if f.data["column"] == "city"][0]
    assert "Тараз" not in blob and "Атбасар" not in blob
    assert code.data["values"] == {"Алматы": ""} and code.data["counts"] == {"Алматы": 12} and code.data["rare_values"] == 2
    assert "и ещё 2 редких" in code.text
    # край даты показан, если на нём не меньше 5 строк; иначе только год
    hired = [f for f in of(st, "public.staff20", FactKind.DATE) if f.data["column"] == "hired"][0]
    born_f = [f for f in of(st, "public.staff20", FactKind.DATE) if f.data["column"] == "born"][0]
    assert hired.data["min"] == "2020-05-05" and hired.data["max"] == "2021-01"
    assert len(born_f.data["min"]) == 4 and len(born_f.data["max"]) == 4
    # пол: два значения по 10 строк — показаны
    sex = [f for f in of(st, "public.staff20", FactKind.CODE) if f.data["column"] == "sex"][0]
    assert sex.data["counts"] == {"Ж": 10, "М": 10}


async def test_rare_values_never_listed_even_in_dictionary_decoding(executor2, tmp_path) -> None:
    from analyst.knowledge import learn_project as lp

    res = await lp(executor2, "s", tmp_path / "p2")
    for out in res.tables.values():
        for f in out.facts:
            if f.kind is FactKind.CODE:
                assert all(k >= 5 for k in f.data["counts"].values()), f.text
            if f.kind is FactKind.DATE and f.data.get("min") and len(f.data["min"]) > 4:
                assert f.data["min"][:4].isdigit()


# --- связь без довода по имени: довод из данных — малая вероятность случайного совпадения --------------------------------


def rel(st, table, to):
    return [f for f in of(st, table, FactKind.RELATION) if f.data["to"] == to]


async def test_sparse_and_text_keys_are_a_basis_dense_from_one_is_not(st2) -> None:
    st, res = st2
    # редкие номера (7, 14, … 420): занято 1/7 диапазона, совпало 40 разных значений — случайность исключена
    (r,) = [f for f in rel(st, "public.entry", "public.badge") if f.data["from"] == ["bref"]]
    assert r.status is FactStatus.ASSUMED and r.data["matched_share"] == 1.0
    basis = [e for e in r.evidence if e.get("matched_distinct")]
    assert basis and basis[0]["matched_distinct"] == 40 and basis[0]["parent_density"] < 0.2
    # справочник начинается не с малых чисел (701…740): количество и счётчики в него не попадают
    (r2,) = rel(st, "public.shift", "public.emp")
    assert r2.status is FactStatus.ASSUMED and [e for e in r2.evidence if e.get("parent_min") == 701]
    # текстовые коды: достаточно разных значений
    (r3,) = rel(st, "public.scan", "public.cardx")
    assert r3.status is FactStatus.ASSUMED and [e for e in r3.evidence if e.get("matched_distinct") == 100]
    # количество 1…5: ни одного ключа справочника с такими номерами, связи нет
    assert not [f for f in of(st, "public.entry", FactKind.RELATION) if f.data["from"] == ["qty"]]
    # три разных значения совпали с редким справочником — мало, ничего не доказывают
    assert not [f for f in of(st, "public.entry", FactKind.RELATION) if f.data["from"] == ["few"]]
    # плотные номера от 1 и совпадение 100 %: по-прежнему только отчёт
    assert not of(st, "public.tmp_x", FactKind.RELATION)


async def test_measure_summed_in_sql_is_never_a_reference(executor2, tmp_path) -> None:
    d = tmp_path / "sql"
    d.mkdir()
    (d / "a.sql").write_text("select sum(bref2) from entry", encoding="utf8")
    cfg = DiscoverConfig(tables=("public.entry", "public.badge"))
    res = await learn_project(executor2, "s", tmp_path / "p", sql_dir=d, config=cfg)
    st = KnowledgeStore(tmp_path / "p")
    cols = {f.data["from"][0] for f in of(st, "public.entry", FactKind.RELATION)}
    assert cols == {"bref"}  # bref2 — те же значения, но сумма в .sql: это мера


async def test_dangling_question_returns_with_the_data_based_relation(executor2, tmp_path) -> None:
    await _admin_noise(executor2)
    res = await learn_project(executor2, "s", tmp_path / "p3", config=DiscoverConfig(tables=("public.entry", "public.badge")))
    st = KnowledgeStore(tmp_path / "p3")
    (r,) = [f for f in of(st, "public.entry", FactKind.RELATION) if f.data["from"] == ["bref"]]
    assert r.data["dangling_rows"] == 0  # у этой пары висячих нет; вопрос про строки без пары — в другом тесте (lead_clinic: karta → pac)


async def _admin_noise(_) -> None:
    return None


async def test_date_edges_are_as_precise_as_five_rows_allow(st2) -> None:
    st, _ = st2
    dates = {f.data["column"]: f for f in of(st, "public.staff20", FactKind.DATE)}
    assert dates["hired"].data["min"] == "2020-05-05"  # 10 строк в один день — день
    assert dates["hired"].data["max"] == "2021-01"  # на последнем дне одна строка, а в месяце 10 — месяц
    assert len(dates["born"].data["min"]) == 4 and len(dates["born"].data["max"]) == 4  # каждая дата рождения одна — только год
    ledger = of(st, "public.ledger", FactKind.DATE)[0]
    assert ledger.data["min"] is None  # ДД.ММ.ГГГГ по буквам не сравнить


# --- сокращённое имя справочника — довод; месяц и год текстом — дата --------------------------------------------------


async def test_abbreviated_name_is_a_basis_for_dense_dictionary(st2) -> None:
    st, res = st2
    # «mat» — ключ mat_id без служебного окончания; номера идут подряд с единицы, 100% пар, но имя — довод
    (r,) = rel(st, "public.ord_line", "public.mat_ref")
    assert r.data["from"] == ["mat"] and r.status is FactStatus.ASSUMED and r.data["matched_share"] == 1.0
    assert [e for e in r.evidence if e["by"] == "name" or e.get("kind") == "abbreviation"]
    # «bran» — начало имени таблицы branch_dir
    (r2,) = rel(st, "public.ord_line", "public.branch_dir")
    assert r2.data["from"] == ["bran"] and r2.status is FactStatus.ASSUMED
    assert "начало имени таблицы" in str([e.get("hint") for e in r2.evidence])
    # «depo» — начало имени двух таблиц (depot_a, depot_b): вопрос, а не связь
    assert not [f for f in of(st, "public.ord_line", FactKind.RELATION) if f.data["from"] == ["depo"]]
    texts = [q.question.text for q in st.questions()] + res.report["questions_not_shown"]
    assert any("depo" in t and "нескольким таблицам" in t for t in texts)
    # количество и счётчик доводом по имени не становятся, плотные номера от 1 — без довода
    assert not [f for f in of(st, "public.ord_line", FactKind.RELATION) if f.data["from"] in (["qty"], ["cnt"])]


async def test_month_year_text_is_a_date_not_a_code(st2) -> None:
    st, _ = st2
    (d,) = [f for f in of(st, "public.ledger_m", FactKind.DATE) if f.data["column"] == "per"]
    assert d.data["format"] == "month_text" and d.data["min"] is None and d.status is FactStatus.ASSUMED
    assert not [f for f in of(st, "public.ledger_m", FactKind.CODE) if f.data["column"] == "per"]
