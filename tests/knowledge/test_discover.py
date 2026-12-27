from __future__ import annotations

import json

import pytest

from analyst.contracts import (
    Author,
    CheckRequest,
    CheckState,
    FactKind,
    FactStatus,
    KnowledgeMode,
    Query,
)
from analyst.knowledge import DiscoverConfig, KnowledgeStore, learn_project, read_sql_dir

pytestmark = pytest.mark.anyio


@pytest.fixture
async def learned(executor, tmp_path):
    project = tmp_path / "proj"
    res = await learn_project(executor, "s", project)
    return project, res


def facts_of(store: KnowledgeStore, table: str, kind: FactKind):
    return [f for f in store.facts(table) if f.kind is kind]


async def test_files_and_modes(learned) -> None:
    project, res = learned
    assert (project / "knowledge" / "auto" / "public.t_orders.json").is_file()
    assert (project / "knowledge" / "questions.json").is_file() and (project / "knowledge" / "human.toml").is_file()
    none = KnowledgeStore(project, KnowledgeMode.NONE)
    assert none.facts() == ()
    t = {x.name: x for x in none.tables()}["public.t_orders"]
    assert [c.name for c in t.columns][:2] == ["order_no", "ref_no"] and t.columns[0].type == "integer"
    assert t.comment == "" and t.rows_estimate is None
    assert any(c.type == "numeric(14,2)" for c in t.columns)
    auto = KnowledgeStore(project, KnowledgeMode.AUTO)
    assert auto.facts() and {x.name for x in auto.tables()} == {x.name for x in none.tables()}


async def test_false_key_rejected_real_key_verified(learned) -> None:
    project, _ = learned
    st = KnowledgeStore(project)
    keys = facts_of(st, "public.t_orders", FactKind.KEY) + facts_of(st, "public.t_orders", FactKind.GRAIN)
    ref = [f for f in keys if f.data["columns"] == ["ref_no"]]
    assert len(ref) == 1 and ref[0].status is FactStatus.REJECTED and ref[0].data["unique"] is False
    assert ref[0].data["duplicate_rows"] == 5
    real = [f for f in keys if f.data["columns"] == ["order_no"]]
    assert real and real[0].status is FactStatus.VERIFIED and real[0].kind is FactKind.GRAIN
    assert real[0].evidence[0]["sample"] is False and real[0].evidence[0]["rows"] == 1000


async def test_composite_key_found(learned) -> None:
    st = KnowledgeStore(learned[0])
    g = facts_of(st, "public.t_lines", FactKind.GRAIN)
    assert len(g) == 1 and g[0].data["columns"] == ["order_no", "line_no"] and g[0].status is FactStatus.VERIFIED
    # 3-колонка и составной «на удачу» не появляются лишними
    assert not [f for f in facts_of(st, "public.t_lines", FactKind.KEY) if f.status is FactStatus.VERIFIED]


async def test_dangling_relation_with_share_and_question(learned) -> None:
    project, _ = learned
    st = KnowledgeStore(project)
    rel = [f for f in facts_of(st, "public.t_lines", FactKind.RELATION) if f.data["to"] == "public.t_orders"]
    assert len(rel) == 1
    r = rel[0]
    assert r.data["from"] == ["order_no"] and r.data["to_columns"] == ["order_no"] and r.data["type"] == "many_to_one"
    assert 0.95 < r.data["matched_share"] < 0.97 and r.data["dangling_rows"] == 120
    assert r.affects_numbers and r.status is FactStatus.VERIFIED
    assert any("120" in q.question.text and "t_lines" in q.question.text for q in st.questions())


async def test_coincidental_matches_not_relations(learned) -> None:
    st = KnowledgeStore(learned[0])
    qty = [f for f in facts_of(st, "public.t_lines", FactKind.RELATION) if f.data["from"] == ["qty"]]
    assert qty == []  # qty 1..8 лежит внутри cid 1..50, но это не ссылка
    sku = [f for f in facts_of(st, "public.t_lines", FactKind.RELATION) if f.data["from"] == ["sku"]]
    assert all(f.status is FactStatus.ASSUMED for f in sku)  # совпадение диапазонов без имени и .sql — только предположение
    report = json.loads((learned[0] / "knowledge" / "report.json").read_text(encoding="utf8"))
    assert any("qty" in r.get("relation", "") for r in report["false_candidates"])


async def test_two_dates_assumed_with_question(learned) -> None:
    st = KnowledgeStore(learned[0])
    dates = facts_of(st, "public.t_orders", FactKind.DATE)
    assert {d.data["column"] for d in dates} == {"created", "shipped"}
    main = [d for d in dates if d.data["role"] == "main"]
    assert len(main) == 1 and main[0].data["column"] == "created"
    assert all(d.status is FactStatus.ASSUMED for d in dates)  # из данных не доказано
    assert main[0].affects_numbers
    q = [q for q in st.questions() if q.kind == "main_date" and q.table == "public.t_orders"]
    assert q and "created" in q[0].why and q[0].question.options[0].startswith("created") and q[0].question.options[1].startswith("shipped") and q[0].option_ids == ("date:created", "date:shipped", "other")


async def test_currency_unit_and_question(learned) -> None:
    st = KnowledgeStore(learned[0])
    u = facts_of(st, "public.t_orders", FactKind.UNIT)
    assert len(u) == 1 and u[0].data["column"] == "amount" and u[0].data["unit_column"] == "cur"
    assert set(u[0].data["values"]) == {"USD", "EUR", "KZT"} and u[0].affects_numbers
    assert u[0].status is FactStatus.ASSUMED
    assert any("USD" in q.question.text for q in st.questions())
    qs = st.questions()
    assert qs[0].impact >= qs[-1].impact and len(qs) <= 10


async def test_stock_detected_as_assumed_not_verified(learned) -> None:
    st = KnowledgeStore(learned[0])
    m = facts_of(st, "public.t_stock", FactKind.MEASURE)
    assert len(m) == 1 and m[0].data["additive"] == "не по времени" and m[0].data["name"] == "onhand"
    assert m[0].status is FactStatus.ASSUMED and m[0].affects_numbers
    g = facts_of(st, "public.t_stock", FactKind.GRAIN)
    assert g[0].data["columns"] == ["dt", "wh", "sku"]
    # колонки ключа (wh, sku) — не меры
    assert not any(f.data["name"] in ("wh", "sku") for f in m)


async def test_meaningless_names_found_by_data(learned) -> None:
    st = KnowledgeStore(learned[0])
    assert facts_of(st, "public.x1", FactKind.GRAIN)[0].data["columns"] == ["a"]
    # связь x1.b -> x2.k есть в данных (100%), но без имени, внешнего ключа и .sql в знания не пишется: она в отчёте
    assert facts_of(st, "public.x1", FactKind.RELATION) == []
    import json as _json

    report = _json.loads((learned[0] / "knowledge" / "report.json").read_text(encoding="utf8"))
    assert any("x1" in r["relation"] and "x2" in r["relation"] for r in report["relations_without_basis"])
    # справочник кодов x3 (x1.c) находится, но значений k0…k4 в нём нет: расшифровки нет, значения названы «без расшифровки»
    code = [f for f in facts_of(st, "public.x1", FactKind.CODE) if f.data["column"] == "c"]
    assert code and code[0].data["dictionary"] == "public.x3" and code[0].data["values"] == {}
    assert code[0].status is FactStatus.ASSUMED and "без расшифровки" in code[0].text or "Нет в справочнике" in code[0].text


async def test_key_search_budget_is_reported(executor, tmp_path) -> None:
    cfg = DiscoverConfig(key_budget=1, tables=("public.t_lines",))
    res = await learn_project(executor, "s", tmp_path / "p", config=cfg)
    assert res.report["budget_cut"] or res.tables["public.t_lines"].facts


async def test_sample_key_is_never_verified(executor, tmp_path) -> None:
    cfg = DiscoverConfig(sample_threshold=100, sample_rows=500, tables=("public.t_orders",))
    res = await learn_project(executor, "s", tmp_path / "p", config=cfg)
    g = [f for f in res.tables["public.t_orders"].facts if f.kind is FactKind.GRAIN]
    assert g and g[0].status is FactStatus.ASSUMED and g[0].evidence[0]["sample"] is True
    assert all(f.status is not FactStatus.VERIFIED for f in res.tables["public.t_orders"].facts)


async def test_ids_stable_between_runs(executor, tmp_path) -> None:
    a = await learn_project(executor, "s", tmp_path / "a")
    b = await learn_project(executor, "s", tmp_path / "b")
    ids = lambda r: sorted(f.id for t in r.tables.values() for f in t.facts)  # noqa: E731
    assert ids(a) == ids(b) and len(set(ids(a))) == len(ids(a))


async def test_only_through_executor_with_check_author(executor, tmp_path) -> None:
    seen: list[Query] = []
    real = executor.run

    async def spy(query, limits):
        seen.append(query)
        return await real(query, limits)

    executor.run = spy  # type: ignore[method-assign]
    await learn_project(executor, "s", tmp_path / "p")
    assert seen and all(q.author is Author.CHECK for q in seen)


async def test_sql_folder_evidence_and_contradictions(executor, tmp_path) -> None:
    d = tmp_path / "sql"
    d.mkdir()
    (d / "a.sql").write_text("select o.cur, sum(o.amount) from t_orders o join t_lines l on l.order_no = o.order_no where o.cur <> 'GBP' group by 1", encoding="utf8")
    (d / "b.sql").write_text("select * from t_orders o join t_lines l on l.order_no = o.order_no where o.cur <> 'GBP'", encoding="utf8")
    (d / "wrong.sql").write_text("select * from t_lines l join t_orders o on l.qty = o.order_no and l.sku = o.cid", encoding="utf8")  # перепутано
    (d / "broken.sql").write_text("selec from from", encoding="utf8")
    (d / "bad.sql").write_bytes(b"\xff\xfe\x00\x00")
    res = await learn_project(executor, "s", tmp_path / "p", sql_dir=d)
    rep = res.report
    names = {n for n, _ in rep["sql_files"]["unreadable"]}
    assert {"broken.sql", "bad.sql"} <= names and rep["sql_files"]["total"] == 5 and rep["sql_files"]["read"] == 3
    st = KnowledgeStore(tmp_path / "p")
    rel = [f for f in facts_of(st, "public.t_lines", FactKind.RELATION) if f.data["to"] == "public.t_orders"][0]
    assert any(e["by"] == "sql_file" and e["files"] >= 2 for e in rel.evidence)
    # отбор есть в двух файлах из трёх, но в данных нет ни одной такой строки: вопрос, а не молчание
    rule = [f for f in facts_of(st, "public.t_orders", FactKind.RULE)]
    assert rule and "GBP" in rule[0].data["sql_condition"] and rule[0].status is FactStatus.ASSUMED
    assert any("GBP" in q.question.text for q in st.questions())
    assert rep["contradictions"]
    # данные не затёрты: связь по данным осталась как есть
    assert rel.status is FactStatus.VERIFIED


async def test_unreadable_never_breaks_learning(executor, tmp_path) -> None:
    d = tmp_path / "sql"
    d.mkdir()
    (d / "x.sql").write_text("not sql at all ;;; ((", encoding="utf8")
    res = await learn_project(executor, "s", tmp_path / "p", sql_dir=d)
    assert res.report["sql_files"]["read"] == 0 and res.report["sql_files"]["unreadable"]


async def test_knowledge_given_to_real_sqlchecker(learned) -> None:
    """Знания, записанные ядром, читает настоящий SqlChecker: с ними находится размножение строк, без них — нет."""
    from analyst.checks import SqlChecker
    from analyst.contracts import STAGE0_CHECKS
    from analyst.guard import SqlGuard

    project, _ = learned
    sql = (
        "select sum(o.amount) from public.t_orders o join public.t_lines l on l.order_no = o.order_no "
        "where o.created >= {{period.start}}"
    )
    q = Query(sql, "s", Author.AGENT)
    guard = SqlGuard()
    checker = SqlChecker(guard)
    by_mode = {}
    for mode in (KnowledgeMode.NONE, KnowledgeMode.AUTO):
        f = await checker.check(CheckRequest(q, KnowledgeStore(project, mode)))
        assert [x.id for x in f] == list(STAGE0_CHECKS)
        by_mode[mode] = {x.id: x for x in f}
    none, auto = by_mode[KnowledgeMode.NONE], by_mode[KnowledgeMode.AUTO]
    assert none["Ч-02"].result is CheckState.NOT_CHECKED
    assert auto["Ч-02"].result in (CheckState.WARNING, CheckState.BLOCKED), auto["Ч-02"].message
    # две даты с ASSUMED главной: Ч-07 это замечает
    q2 = Query("select count(*) from public.t_orders o where o.created >= {{period.start}}", "s", Author.AGENT)
    f2 = {x.id: x for x in await checker.check(CheckRequest(q2, KnowledgeStore(project, KnowledgeMode.AUTO)))}
    assert f2["Ч-07"].result is CheckState.NOT_CHECKED and f2["Ч-07"].evidence["question"]  # не «чисто», и назван вопрос, который это снимает
    # валюта: SUM(amount) без разбивки по валюте
    q3 = Query("select sum(o.amount) from public.t_orders o", "s", Author.AGENT)
    f3 = {x.id: x for x in await checker.check(CheckRequest(q3, KnowledgeStore(project, KnowledgeMode.AUTO)))}
    assert f3["Ч-08"].result in (CheckState.WARNING, CheckState.BLOCKED)
    # остатки: SUM по датам
    q4 = Query("select sum(s.onhand) from public.t_stock s", "s", Author.AGENT)
    f4 = {x.id: x for x in await checker.check(CheckRequest(q4, KnowledgeStore(project, KnowledgeMode.AUTO)))}
    assert f4["Ч-09"].result in (CheckState.WARNING, CheckState.BLOCKED)


async def test_read_sql_dir_is_database_free(tmp_path) -> None:
    (tmp_path / "q.sql").write_text("select 1", encoding="utf8")
    ev = read_sql_dir(tmp_path, {})
    assert ev.files_read == 1


async def test_learn_leaves_no_copy_of_data_on_disk(executor, tmp_path) -> None:
    await learn_project(executor, "s", tmp_path / "proj")
    left = [p for p in (tmp_path / "res").rglob("*.parquet")] + list((tmp_path / "proj").rglob("*.parquet"))
    assert left == []


async def test_sql_filters_are_not_presented_as_general_rules(executor, tmp_path) -> None:
    d = tmp_path / "sql"
    d.mkdir()
    (d / "a.sql").write_text("select * from t_orders where shipped is not null and cur = 'USD'", encoding="utf8")
    (d / "b.sql").write_text("select count(*) from t_orders where shipped is not null and cur = 'USD'", encoding="utf8")
    (d / "c.sql").write_text("select * from t_orders where cid = 5", encoding="utf8")
    res = await learn_project(executor, "s", tmp_path / "p", sql_dir=d)
    st = KnowledgeStore(tmp_path / "p")
    rules = {f.data["sql_condition"]: f for f in st.facts("public.t_orders") if f.kind is FactKind.RULE}
    assert set(rules) == {"shipped IS NOT NULL", "cur = 'USD'"}  # cid = 5 — один файл: не правило
    for f in rules.values():
        assert "обычно" not in f.text and "2 файлах из 3" in f.text and "тема запроса" in f.text
        assert f.status is FactStatus.ASSUMED and f.data["always"] is False
    assert any(x["condition"] == "cid = 5" and x["file"] == "c.sql" for x in res.report["sql_single_file_filters"])
    # вопрос только там, где отбор похож на служебный: отсекает меньшинство по колонке-признаку, ответ меняет числа
    qs = [q for q in st.questions() if "Исключать эти строки всегда" in q.question.text]
    assert len(qs) == 1 and "shipped" in qs[0].question.text and qs[0].facts == (rules["shipped IS NOT NULL"].id,)
    assert not [q for q in st.questions() if "cur = 'USD'" in q.question.text]  # тема запроса: оставляет треть строк


async def test_agent_description_of_table_has_its_own_id(learned) -> None:
    project, _ = learned
    st = KnowledgeStore(project)
    auto_ids = {f.id for f in st.facts()}
    new = st.add_assumed("public.t_orders", FactKind.TABLE, "Заказы клиентов", {"purpose": "продажи", "role": "события"})
    assert new.id not in auto_ids and new.data["purpose"] == "продажи" and new.status is FactStatus.ASSUMED
    assert new.id in {f.id for f in KnowledgeStore(project).facts("public.t_orders")}
    with pytest.raises(ValueError):  # найденное программой молча не возвращается
        st.add_assumed("public.t_orders", FactKind.GRAIN, "x", {"columns": ["order_no"]})
