"""Хранилище знаний без базы: режимы, слой человека, слой агента, устаревание, поиск, формат."""

from __future__ import annotations

import json

import pytest

from analyst.contracts import Fact, FactKind, FactStatus, KnowledgeMode, Question
from analyst.knowledge import KnowledgeStore, OpenQuestion, write_learned
from analyst.knowledge.discover import Learned, TableOut
from analyst.knowledge.model import fact_id
from analyst.knowledge.schema import ColumnSchema, TableSchema
from analyst.knowledge.store import validate_data


def _schema(name: str, cols: list[tuple[str, str]], comment: str = "") -> TableSchema:
    return TableSchema(name, "r", comment, 100, [ColumnSchema(n, t, True, "", i + 1) for i, (n, t) in enumerate(cols)])


def _fact(table: str, kind: FactKind, key: list, text: str, data: dict, status=FactStatus.ASSUMED, affects=False) -> Fact:
    return Fact(fact_id(table, kind, key), table, kind, text, data, status, ({"by": "data"},), affects)


@pytest.fixture
def project(tmp_path):
    po = _schema("dwh.fact_po", [("po_id", "bigint"), ("ordered_at", "date"), ("delivered_at", "date"), ("amount", "numeric(18,2)"), ("cur", "character(3)")], "Заказы")
    sup = _schema("dwh.dim_supplier", [("supplier_id", "bigint"), ("name", "text")])
    f_grain = _fact("dwh.fact_po", FactKind.GRAIN, ["po_id"], "Строка — заказ", {"columns": ["po_id"], "unique": True}, FactStatus.VERIFIED)
    f_main = _fact("dwh.fact_po", FactKind.DATE, ["ordered_at"], "Главная дата — ordered_at", {"column": "ordered_at", "role": "main"}, affects=True)
    f_other = _fact("dwh.fact_po", FactKind.DATE, ["delivered_at"], "Другая дата — delivered_at", {"column": "delivered_at", "role": "other"})
    f_unit = _fact("dwh.fact_po", FactKind.UNIT, ["amount"], "Сумма в валюте", {"column": "amount", "unit": "KZT"})
    out = {
        "dwh.fact_po": TableOut(po, [f_grain, f_main, f_other, f_unit], "2026-12-25T10:00:00+05:00"),
        "dwh.dim_supplier": TableOut(sup, [], "2026-12-25T10:00:00+05:00"),
    }
    q = OpenQuestion("q-1", Question("По какой дате считать?", ("ordered_at", "delivered_at"), "период"), "две даты", 95, (f_main.id,), "dwh.fact_po")
    q2 = OpenQuestion("q-2", Question("Валюта?", ("KZT",), "итоги"), "один код", 50, (f_unit.id,), "dwh.fact_po")
    write_learned(tmp_path, Learned(out, [q2, q], {"queries": 1}))
    return tmp_path, {"grain": f_grain, "main": f_main, "other": f_other, "unit": f_unit}


def test_none_mode_gives_schema_only(project) -> None:
    root, _ = project
    st = KnowledgeStore(root, KnowledgeMode.NONE)
    assert st.facts() == () and st.facts("dwh.fact_po") == ()
    t = {x.name: x for x in st.tables()}["dwh.fact_po"]
    assert t.comment == "" and t.rows_estimate is None and all(c.unit is None for c in t.columns)
    assert [(c.name, c.type) for c in t.columns][3] == ("amount", "numeric(18,2)") and t.fingerprint.startswith("sha256:")
    assert st.search("заказы") == () or all(not hasattr(x, "text") for x in st.search("заказы"))


def test_auto_shows_found_and_comments_and_units(project) -> None:
    root, f = project
    st = KnowledgeStore(root, KnowledgeMode.AUTO)
    t = {x.name: x for x in st.tables()}["dwh.fact_po"]
    assert t.comment == "Заказы" and t.rows_estimate == 100
    assert {c.name: c.unit for c in t.columns}["amount"] == "KZT"
    assert {x.id for x in st.facts("dwh.fact_po")} == {x.id for x in f.values()}
    assert st.facts("DWH.FACT_PO")  # без учёта регистра
    # автослой не знает о правках человека
    assert all(x.status is not FactStatus.CONFIRMED for x in st.facts())


def test_human_layer_confirmed_mode_only(project) -> None:
    root, f = project
    st = KnowledgeStore(root, KnowledgeMode.AUTO)
    st.human_decide("confirm", f["other"].id, "да, по поставке")
    st.human_decide("reject", f["unit"].id)
    auto = KnowledgeStore(root, KnowledgeMode.AUTO)
    assert {x.id: x.status for x in auto.facts()}[f["other"].id] is FactStatus.ASSUMED  # в AUTO человека нет
    conf = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    byid = {x.id: x for x in conf.facts()}
    assert byid[f["other"].id].status is FactStatus.CONFIRMED and byid[f["other"].id].evidence[-1]["by"] == "user"
    assert byid[f["unit"].id].status is FactStatus.REJECTED
    assert byid[f["grain"].id].status is FactStatus.VERIFIED  # остальное не тронуто, VERIFIED ставит только проверка


def test_human_text_file_edit_add(project) -> None:
    root, f = project
    (root / "knowledge" / "human.toml").write_text(
        f'''format = 1
[[confirm]]
fact = "{f['other'].id}"

[[edit]]
fact = "{f['unit'].id}"
text = "Суммы в тенге"
data = {{ column = "amount", unit = "KZT" }}

[[add]]
table = "dwh.fact_po"
kind = "rule"
text = "Без отменённых"
data = {{ sql_condition = "status <> 'cancelled'", applies_to = "dwh.fact_po", always = true }}
affects_numbers = true
''',
        encoding="utf8",
    )
    conf = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    byid = {x.id: x for x in conf.facts()}
    assert byid[f["unit"].id].text == "Суммы в тенге" and byid[f["unit"].id].status is FactStatus.CONFIRMED
    rule = [x for x in conf.facts() if x.kind is FactKind.RULE]
    assert len(rule) == 1 and rule[0].status is FactStatus.CONFIRMED and rule[0].affects_numbers
    # главная дата одна: человек подтвердил delivered_at главной -> прежняя «главная» от программы становится «другой»
    (root / "knowledge" / "human.toml").write_text(
        f'format = 1\n[[edit]]\nfact = "{f["other"].id}"\ndata = {{ column = "delivered_at", role = "main" }}\n', encoding="utf8"
    )
    byid = {x.id: x for x in KnowledgeStore(root, KnowledgeMode.CONFIRMED).facts()}
    assert byid[f["other"].id].data["role"] == "main" and byid[f["main"].id].data["role"] == "other"
    assert byid[f["main"].id].status is FactStatus.ASSUMED  # статус не подделан


def test_questions_dropped_after_human_decision(project) -> None:
    root, f = project
    st = KnowledgeStore(root, KnowledgeMode.AUTO)
    assert [q.id for q in st.questions()] == ["q-1", "q-2"]  # по убыванию влияния
    st.human_decide("confirm", f["main"].id)
    assert [q.id for q in KnowledgeStore(root, KnowledgeMode.CONFIRMED).questions()] == ["q-2"]
    assert len(KnowledgeStore(root, KnowledgeMode.AUTO).questions()) == 2


def test_stale_when_table_changed_and_orphans(project) -> None:
    root, f = project
    st = KnowledgeStore(root, KnowledgeMode.AUTO)
    st.human_decide("confirm", f["main"].id)
    p = root / "knowledge" / "auto" / "dwh.fact_po.json"
    d = json.loads(p.read_text(encoding="utf8"))
    d["fingerprint"] = "sha256:other"  # таблица изменилась
    d["facts"] = [x for x in d["facts"] if x["id"] != f["unit"]["id"]] if False else d["facts"]
    p.write_text(json.dumps(d), encoding="utf8")
    conf = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    assert {x.id: x.status for x in conf.facts()}[f["main"].id] is FactStatus.STALE
    # знание, которого больше нет, не пропадает молча
    (root / "knowledge" / "human.toml").write_text('format = 1\n[[confirm]]\nfact = "k-deadbeef"\n', encoding="utf8")
    conf = KnowledgeStore(root, KnowledgeMode.CONFIRMED)
    conf.facts()
    assert conf.orphans == ["k-deadbeef"]


def test_agent_adds_only_assumed(project) -> None:
    root, f = project
    st = KnowledgeStore(root, KnowledgeMode.AUTO)
    new = st.add_assumed("dwh.fact_po", FactKind.TABLE, "Заказы на закупку", {"role": "события", "purpose": "закупки"})
    assert new.status is FactStatus.ASSUMED and new.evidence[0]["by"] == "ai"
    again = KnowledgeStore(root, KnowledgeMode.AUTO)
    assert new.id in {x.id for x in again.facts()}
    assert new.id not in {x.id for x in KnowledgeStore(root, KnowledgeMode.NONE).facts()}
    # уже найденное программой не затирается и не понижается
    with pytest.raises(ValueError, match=f["grain"].id):  # не молчаливый возврат чужого знания, а понятный отказ
        st.add_assumed("dwh.fact_po", FactKind.GRAIN, "Строка — это заказ", {"columns": ["po_id"]})
    again2 = st.add_assumed("dwh.fact_po", FactKind.TABLE, "Заказы на закупку, переписано", {"role": "события", "purpose": "закупки v2"})
    assert again2.id == new.id and again2.text.endswith("переписано")  # своё прежнее описание агент переписывает
    assert [x.text for x in KnowledgeStore(root, KnowledgeMode.AUTO).facts("dwh.fact_po") if x.id == new.id] == ["Заказы на закупку, переписано"]
    with pytest.raises(ValueError):
        st.add_assumed("dwh.fact_po", FactKind.DATE, "x", {"column": "нет_такой", "role": "main"})
    with pytest.raises(ValueError):
        st.add_assumed("dwh.нет", FactKind.TABLE, "x", {})
    with pytest.raises(ValueError):
        st.add_assumed("dwh.fact_po", FactKind.TABLE, "  ", {})


def test_agent_fact_does_not_override_human_or_auto_in_checks_view(project) -> None:
    root, f = project
    st = KnowledgeStore(root, KnowledgeMode.AUTO)
    with pytest.raises(ValueError):  # знание о дате уже найдено: агент его не заменяет
        st.add_assumed("dwh.fact_po", FactKind.DATE, "Дата поставки главная", {"column": "delivered_at", "role": "main"})
    facts = KnowledgeStore(root, KnowledgeMode.AUTO).facts("dwh.fact_po")
    # у каждого вида знаний свой номер, а не затёртый старый
    assert {x.id for x in facts} >= {f["main"].id, f["other"].id}


def test_search_finds_tables_and_facts(project) -> None:
    root, f = project
    res = KnowledgeStore(root, KnowledgeMode.AUTO).search("дата ordered")
    assert any(getattr(x, "id", "") == f["main"].id for x in res)
    res = KnowledgeStore(root, KnowledgeMode.AUTO).search("fact_po")
    assert getattr(res[0], "name", "") == "dwh.fact_po"
    assert KnowledgeStore(root, KnowledgeMode.AUTO).search("   ") == ()
    assert len(KnowledgeStore(root, KnowledgeMode.AUTO).search("dwh", limit=1)) == 1


def test_validate_data_by_kind() -> None:
    cols = {"po_id", "amount", "cur"}
    validate_data(FactKind.KEY, {"columns": ["po_id"]}, cols)
    validate_data(FactKind.UNIT, {"column": "amount", "unit_column": "cur"}, cols)
    validate_data(FactKind.MEASURE, {"name": "amount", "additive": "да"}, cols)
    for kind, data in [
        (FactKind.KEY, {"columns": []}),
        (FactKind.KEY, {"columns": ["x"]}),
        (FactKind.DATE, {"column": "po_id", "role": "главная"}),
        (FactKind.UNIT, {"column": "amount"}),
        (FactKind.MEASURE, {"name": "a"}),
        (FactKind.RELATION, {"from": ["po_id"], "to_columns": ["a"], "type": "x"}),
        (FactKind.RULE, {}),
    ]:
        with pytest.raises(ValueError):
            validate_data(kind, data, cols, {})


def test_ids_are_stable_and_case_insensitive() -> None:
    assert fact_id("A.b", FactKind.KEY, ["X", "y"]) == fact_id("a.B", FactKind.KEY, ["x", "Y"])
    assert fact_id("a.b", FactKind.KEY, ["x"]) != fact_id("a.b", FactKind.GRAIN, ["x"])


def test_unknown_fields_survive(project) -> None:
    """ТЗ 4: приложение не портит неизвестные поля. Знание с лишним полем читается и не ломает загрузку."""
    root, f = project
    p = root / "knowledge" / "auto" / "dwh.fact_po.json"
    d = json.loads(p.read_text(encoding="utf8"))
    d["facts"][0]["data"]["future_field"] = {"a": 1}
    d["something_new"] = True
    p.write_text(json.dumps(d), encoding="utf8")
    fact = {x.id: x for x in KnowledgeStore(root).facts()}[f["grain"].id]
    assert fact.data["future_field"] == {"a": 1}
