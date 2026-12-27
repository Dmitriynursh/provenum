"""Знания для условий замера: подготовка, отпечатки, правки человека, полнота, расходы, предел денег."""

from __future__ import annotations

import asyncio
import json
import re
import tomllib
from dataclasses import replace
from decimal import Decimal

import pytest

from analyst.contracts import KnowledgeMode, TurnLimits
from bench import costplan, knowledge_score as ks
from bench.cli import main as cli_main
from bench.config import OPEN_SET, REPO, load_server_info
from bench.estimate import estimate_by_condition
from bench.prepare import fingerprints, knowledge_state, prepare
from bench.runner import RunConfig, RunMismatch, RunStore, run_bench
from bench.stub import StubAgent, cycle
from bench.taskset import load_taskset
from analyst.models.pricing import PriceTable

TS = load_taskset(OPEN_SET)
HUMAN = {p.stem: tomllib.loads(p.read_text(encoding="utf-8")) for p in (OPEN_SET / "human").glob("*.toml")}


# --- правки человека: границы ------------------------------------------------------------------------------

def test_human_files_exist_for_every_source_and_every_entry_explains_itself():
    assert set(HUMAN) == set(TS.sources())
    for src, doc in HUMAN.items():
        entries = [e for k in ("confirm", "reject", "edit", "add") for e in doc.get(k, ())]
        assert entries, src
        for e in entries:
            assert re.search(r"вопрос\w* (изучения )?№\d|без вопроса", e["note"]), (src, e)


def test_human_files_contain_only_facts_about_the_base():
    """Ни запросов-эталонов, ни номеров заданий, ни слов из формулировок вопросов набора, ни готовых значений."""
    text = {s: (OPEN_SET / "human" / f"{s}.toml").read_text(encoding="utf-8") for s in HUMAN}
    question_words = set()
    for t in TS.tasks:
        question_words |= {w for w in re.findall(r"[а-яё]{6,}", t.text.lower())}
    for src, body in text.items():
        low = body.lower()
        assert not re.search(r"\b(select|group by|order by|having)\b", low), src
        assert not re.search(r"\bq-\d\d\b", low), src
        for t in TS.tasks:
            assert t.text.lower() not in low
    # все ожидаемые значения эталонов — не в файлах человека
    for path in (OPEN_SET / "answers").glob("*.json"):
        a = json.loads(path.read_text(encoding="utf-8"))
        for it in (a["expected"] or {"items": []})["items"]:
            if len(it["value"]) >= 5 and it["type"] == "number":
                assert it["value"] not in "".join(text.values()), (a["id"], it["value"])


# --- отпечатки и подготовка (нужен учебный сервер) ------------------------------------------------------------

def _server():
    if load_server_info() is None:
        pytest.skip("нет .local/pg.json")


@pytest.fixture(scope="module")
def prepared(tmp_path_factory):
    _server()
    ts = replace(TS, projects=tmp_path_factory.mktemp("projects"))
    try:
        info = prepare(ts)
    except RuntimeError as exc:
        pytest.skip(f"изучение не запустилось: {exc}")
    return ts, info


def test_prepare_records_time_queries_and_fingerprints(prepared):
    ts, info = prepared
    assert set(info) == set(ts.sources())
    for i in info.values():
        assert i["queries"] > 0 and i["seconds"] is not None and i["human_toml"]
        assert i["auto_fingerprint"] != i["confirmed_fingerprint"]
    assert (ts.projects / "prepare.json").exists()
    assert set(knowledge_state(ts)) == set(ts.sources())


def test_fingerprints_do_not_move_on_relearn_but_follow_the_human_file(prepared):
    ts, info = prepared
    before = knowledge_state(ts)
    again = prepare(ts)
    assert knowledge_state(ts) == before  # отметки времени в отпечаток не входят
    src = ts.sources()[0]
    (ts.project_dir(src) / "knowledge" / "human.toml").write_text("format = 1\n", encoding="utf-8")
    now = fingerprints(ts.project_dir(src))
    assert now["auto"] == before[src]["auto"] and now["confirmed"] != before[src]["confirmed"]
    prepare(ts, sources=(src,))  # вернуть правки человека
    assert fingerprints(ts.project_dir(src)) == before[src]


def test_human_layer_applies_cleanly_and_closes_the_learning_questions(prepared):
    from analyst.knowledge.store import KnowledgeStore

    ts, _ = prepared
    for src in ts.sources():
        auto = KnowledgeStore(ts.project_dir(src), KnowledgeMode.AUTO)
        conf = KnowledgeStore(ts.project_dir(src), KnowledgeMode.CONFIRMED)
        facts = conf.facts()
        assert conf.orphans == [], src  # каждая запись человека попала в существующее знание
        assert not any(f.status.value == "stale" for f in facts)
        assert len(auto.questions()) >= 1 and len(conf.questions()) == 0  # все вопросы изучения человек ответил
        assert sum(1 for f in facts if f.status.value == "confirmed") >= 8


# Пороги по нынешним числам (24.12.2026, изучение 18f81dd): улучшение ядра тест не роняет, ухудшение роняет.
# found — «найдено не меньше», false/wrong/unclassified — «не больше».
OPEN_FLOOR = {  # пунктов, найдено не меньше, ложных не больше, неверно не больше
    "bench_clear": (26, 20, 0, 0), "bench_codes": (18, 12, 2, 1), "bench_stock": (20, 19, 0, 0)}
SPARE_FLOOR = {"bench_spare_fleet": (29, 20, 3, 0), "bench_spare_pharm": (27, 19, 2, 0)}


def _check_floor(scores, floor):
    for src, (n_items, found_min, false_max, wrong_max) in floor.items():
        sc = scores[src]
        found = sum(i.outcome == "found" for i in sc.items)
        assert len(sc.items) == n_items, src
        assert found >= found_min, f"{src}: найдено {found}, было не меньше {found_min}"
        assert len(sc.false_claims) <= false_max, f"{src}: ложных {len(sc.false_claims)}, было не больше {false_max}"
        assert sum(i.outcome == "wrong" for i in sc.items) <= wrong_max, src
        assert sc.unclassified == [], f"{src}: неразобранные утверждения: {sc.unclassified}"
        assert {i.outcome for i in sc.items} <= {"found", "wrong", "asked", "partial", "missed"}


# bench_codes: 12, а не 13 — код «2 — кг» есть всего в 4 строках и по правилу «не меньше 5 строк» модели не показывается
def test_knowledge_score_thresholds_on_the_open_bases(prepared):
    ts, _ = prepared
    info = load_server_info()
    scores = {s: ks.score_source(ts.project_dir(s), ks.load_truth(ts.root, s), dsn=info.dsn("reader", s)) for s in ts.sources()}
    _check_floor(scores, OPEN_FLOOR)
    # главная дата в bench_codes выбрана не та; если её исправят, это улучшение, а пока по ней обязан быть вопрос
    codes = scores["bench_codes"]
    if any("dt1" in f["text"] for f in codes.false_claims):
        assert any(i.outcome == "asked" and "dt2" in i.what for i in codes.items)
    conf = {s: ks.score_source(ts.project_dir(s), ks.load_truth(ts.root, s), mode=KnowledgeMode.CONFIRMED) for s in ts.sources()}
    for s in ts.sources():  # слой человека не делает хуже
        assert sum(i.outcome == "found" for i in conf[s].items) >= sum(i.outcome == "found" for i in scores[s].items)
        assert conf[s].unclassified == [] and not conf[s].false_claims


def test_reference_table_date_rule_counts_any_role(tmp_path):
    """Справочник: достаточно, что дата найдена как дата; таблица событий: нужна именно главная."""
    from analyst.contracts import Fact, FactKind, FactStatus

    def f(role, col):
        return Fact("k-1", "public.t", FactKind.DATE, "x", {"column": col, "role": role}, FactStatus.ASSUMED)

    spec_ref = {"t": "date_any", "table": "public.t", "column": "d"}
    assert ks.fact_matches(spec_ref, f("other", "d")) and ks.fact_matches(spec_ref, f("main", "d"))
    spec_event = {"t": "date_main", "table": "public.t", "column": "d"}
    assert ks.fact_matches(spec_event, f("main", "d")) and not ks.fact_matches(spec_event, f("other", "d"))
    for src in TS.sources():  # правило записано рядом со списком
        truth = ks.load_truth(OPEN_SET, src)
        assert any("Справочник" in r for r in truth["scoring_rules"])
    refs = [i for src in TS.sources() for i in ks.load_truth(OPEN_SET, src)["items"] if i["match"].get("reference")]
    assert {i["match"]["column"] for i in refs} == {"created_at", "rate_date"}


def test_truth_lists_are_complete_json_with_unique_ids():
    for src in TS.sources():
        d = ks.load_truth(OPEN_SET, src)
        ids = [i["id"] for i in d["items"]]
        assert len(ids) == len(set(ids)) and d["source"] == src
        for i in d["items"]:
            ks_match = i["match"]["t"]
            assert ks_match in {"key", "relation", "relation_from", "date_main", "date_other", "code", "unit", "nonadditive", "rejected_key"}


# --- знания не меняются посреди прогона --------------------------------------------------------------------

def _fake_projects(root):
    for src in TS.sources():
        d = root / src / "knowledge"
        (d / "auto").mkdir(parents=True)
        (d / "auto" / "public.t.json").write_text(json.dumps({"facts": [], "checked_at": "2026-01-01"}), encoding="utf-8")
        (d / "questions.json").write_text("[]", encoding="utf-8")


def test_changed_knowledge_stops_a_resume_and_a_running_run(tmp_path):
    _fake_projects(tmp_path / "pr")
    ts = replace(TS, projects=tmp_path / "pr")
    store = RunStore(tmp_path / "run")
    cfg = RunConfig(run_id="k", agent_label="stub")
    asyncio.run(run_bench(ts, StubAgent(TS, cycle), store, cfg, stop_after=5))
    assert json.loads(store.manifest_path.read_text(encoding="utf-8"))["knowledge"] is not None
    # отметка времени не считается изменением
    f = tmp_path / "pr" / "bench_clear" / "knowledge" / "auto" / "public.t.json"
    f.write_text(json.dumps({"facts": [], "checked_at": "2027-05-05"}), encoding="utf-8")
    asyncio.run(run_bench(ts, StubAgent(TS, cycle), store, cfg, stop_after=1))
    # содержимое — считается
    f.write_text(json.dumps({"facts": [{"id": "k-1"}]}), encoding="utf-8")
    with pytest.raises(RunMismatch):
        asyncio.run(run_bench(ts, StubAgent(TS, cycle), store, cfg, stop_after=1))


def test_knowledge_changed_during_the_run_stops_before_the_next_attempt(tmp_path):
    _fake_projects(tmp_path / "pr")
    ts = replace(TS, projects=tmp_path / "pr")
    f = tmp_path / "pr" / "bench_stock" / "knowledge" / "auto" / "public.t.json"

    class Meddler(StubAgent):
        n = 0

        async def run(self, *a, **k):
            Meddler.n += 1
            if Meddler.n == 4:
                f.write_text(json.dumps({"facts": [{"id": "changed"}]}), encoding="utf-8")
            return await super().run(*a, **k)

    store = RunStore(tmp_path / "run2")
    with pytest.raises(RunMismatch):
        asyncio.run(run_bench(ts, Meddler(TS, cycle), store, RunConfig(run_id="k2", agent_label="stub")))
    assert len(store.load_attempts()) == 4  # записанное остаётся


def test_only_none_condition_does_not_need_knowledge(tmp_path):
    ts = replace(TS, projects=tmp_path / "nothing")
    store = RunStore(tmp_path / "run3")
    asyncio.run(run_bench(ts, StubAgent(TS, cycle), store, RunConfig(run_id="n", agent_label="stub", conditions=(KnowledgeMode.NONE,),
                                                                    attempts=1), stop_after=2))
    assert json.loads(store.manifest_path.read_text(encoding="utf-8"))["knowledge"] is None


# --- предел денег ----------------------------------------------------------------------------------------------

def test_budget_stops_the_run_by_itself_and_it_resumes_with_a_larger_one(tmp_path):
    store = RunStore(tmp_path / "b")
    cfg = RunConfig(run_id="b", agent_label="stub", budget=Decimal("1.0"))  # попытка стоит 0.02, предел хода 0.5
    s1 = asyncio.run(run_bench(TS, StubAgent(TS, cycle), store, cfg))
    assert s1["stopped"] == "budget" and 0 < s1["ran_now"] < 180
    assert store.spent() <= Decimal("1.0")
    assert store.spent() + TurnLimits().money > Decimal("1.0")  # следующая могла бы выйти за предел
    agent2 = StubAgent(TS, cycle).resume_from(store.load_attempts())
    cfg2 = RunConfig(run_id="b", agent_label="stub", budget=Decimal("100"))
    s2 = asyncio.run(run_bench(TS, agent2, store, cfg2))
    assert s2["stopped"] is None and s2["left"] == 0 and len(store.load_attempts()) == 180
    assert json.loads(store.manifest_path.read_text(encoding="utf-8"))["budget"] == "100"


def test_budget_holds_with_parallel_attempts(tmp_path):
    store = RunStore(tmp_path / "bp")
    cfg = RunConfig(run_id="bp", agent_label="stub", budget=Decimal("1.0"), parallel=8)
    s = asyncio.run(run_bench(TS, StubAgent(TS, cycle), store, cfg))
    assert s["stopped"] == "budget" and store.spent() <= Decimal("1.0")


def test_real_agent_cannot_start_without_a_budget():
    assert cli_main(["run", "--agent", "analyst.app:make"]) == 2


# --- расходы -----------------------------------------------------------------------------------------------------

def test_run_cost_arithmetic():
    price = PriceTable.load().price_for("anthropic", "claude-sonnet-5-5")
    a = costplan.Assumptions(result=600, out=100, out_final=200, think=300)  # прирост за шаг: 600 + 100 + 300 = 1000
    assert a.growth == 1000
    # один шаг, без кеша: P по цене входа + (выход + размышления)
    c, inp, rd = costplan.run_cost(10_000, 1, price, False, a)
    assert c == price.cost(uncached=10_000, cache_read=0, cache_write=0, output=200 + 300) and (inp, rd) == (10_000, 0)
    # три шага с кешем: запись P, затем чтение P и запись прироста (с размышлениями), затем чтение P+g и запись g
    c, inp, rd = costplan.run_cost(10_000, 3, price, True, a)
    want = (price.cost(uncached=0, cache_read=0, cache_write=10_000, output=400)
            + price.cost(uncached=0, cache_read=10_000, cache_write=1000, output=400)
            + price.cost(uncached=0, cache_read=11_000, cache_write=1000, output=500))
    assert c == want and rd == 21_000 and inp == 10_000 + 11_000 + 12_000
    assert costplan.run_cost(10_000, 8, price, True, a)[0] < costplan.run_cost(10_000, 8, price, False, a)[0]
    # размышления дороже: растут и выход, и вход следующих шагов
    more = costplan.Assumptions(result=600, out=100, out_final=200, think=4000)
    assert costplan.run_cost(10_000, 6, price, True, more)[0] > 2 * costplan.run_cost(10_000, 6, price, True, a)[0]


def test_scenarios_table_has_cheap_probable_expensive_for_two_prices():
    t = PriceTable.load()
    prices = {"2/10": t.price_for("anthropic", "claude-sonnet-5-5"), "4/20": t.price_for("anthropic", "claude-opus-5-5")}
    assert (prices["2/10"].input, prices["2/10"].output, prices["4/20"].input, prices["4/20"].output) == (2, 10, 4, 20)
    first = {c: {"chars": 7000.0, "schema_chars": 800.0, "knowledge_chars": k} for c, k in (("none", 0.0), ("auto", 4000.0), ("confirmed", 4800.0))}
    text, out = costplan.render_scenarios(first, prices, costplan.Assumptions(), 20, 60)
    for p in prices:
        v = [out[f"{p}/{n}"] for n in ("дёшево", "вероятно", "дорого")]
        assert v[0]["открытый"] < v[1]["открытый"] < v[2]["открытый"]
        for r in v:  # пробный = 15 прогонов, открытый = 180, закрытый = 540: цена пропорциональна числу прогонов
            assert r["открытый"] == pytest.approx(r["per_run"] * 180) and r["пробный"] == pytest.approx(r["per_run"] * 15)
            assert r["закрытый"] == pytest.approx(r["per_run"] * 540)
        assert out[f"{p}/limits"]["открытый"] >= v[2]["открытый"]  # предел не меньше самого дорогого сценария
    assert out["4/20/дорого"]["per_run"] == pytest.approx(2 * out["2/10/дорого"]["per_run"], rel=0.05)  # цены вдвое выше
    assert "ПРЕВЫШАЕТ" in text  # дорогой прогон не укладывается в предел хода 0,5


def test_first_step_tokens_come_from_the_measured_chars_only():
    first = {"none": {"chars": 6000, "schema_chars": 1000, "knowledge_chars": 0},
             "auto": {"chars": 8500, "schema_chars": 1000, "knowledge_chars": 2500}}
    assert costplan.first_tokens(first, 2.5) == {"none": 2400, "auto": 3400}  # схема и знания уже внутри измеренного
    assert costplan.first_tokens(first, 1.8)["auto"] > costplan.first_tokens(first, 2.5)["auto"]


def test_first_step_measurement_runs_without_a_model(prepared):
    ts, _ = prepared
    first = asyncio.run(costplan.measure_first_step(ts, (KnowledgeMode.NONE, KnowledgeMode.AUTO, KnowledgeMode.CONFIRMED)))
    assert set(first) == {"none", "auto", "confirmed"}
    assert all(f["chars"] > 3000 and f["tasks"] == 20 and f["schema_chars"] > 300 for f in first.values())
    assert first["auto"]["chars"] > first["none"]["chars"]  # знания входят в начало хода
    assert first["none"]["knowledge_chars"] == 0 and first["confirmed"]["knowledge_chars"] > first["auto"]["knowledge_chars"] > 0


def test_pilot_estimate_replaces_the_guess_per_condition():
    def rec(cond, money, steps, inp, cached):
        return {"condition": cond, "usage": {"money": str(money), "steps": steps, "input_tokens": inp, "cached_tokens": cached}}

    pilot = [rec("none", "0.10", 6, 1000, 500), rec("none", "0.20", 8, 1000, 700), rec("auto", "0.30", 8, 1000, 600)]
    e = estimate_by_condition(20, pilot, attempts_per_task=3, limits=TurnLimits(money=Decimal("0.5")))
    assert e["by_condition"]["none"]["mean"] == Decimal("0.15") and e["by_condition"]["auto"]["mean"] == Decimal("0.30")
    assert e["expected"] == Decimal("0.15") * 60 + Decimal("0.30") * 60
    assert e["hard_cap"] == Decimal("0.5") * 120 and e["runs"] == 120
    assert e["by_condition"]["none"]["cache_share"] == pytest.approx(0.6)


def test_pilot_set_is_a_real_subset_with_its_own_digest():
    from bench.costplan import PILOT_TASKS

    sub = TS.subset(PILOT_TASKS)
    assert [t.id for t in sub.tasks] == sorted(PILOT_TASKS) and len(sub.tasks) == 5 and sub.digest != TS.digest
    assert {t.kind.value for t in sub.tasks} == {"clear", "ambiguous", "impossible"}


def test_no_shown_value_occurs_in_fewer_than_five_rows_open(prepared):
    ts, _ = prepared
    info = load_server_info()
    for s in ts.sources():
        bad = ks.rare_shown_values(ts.project_dir(s), info.dsn("reader", s))
        assert bad == [], f"{s}: {bad[:5]}"


def test_rare_value_check_counts_correctly(tmp_path):
    """Проверка сама: значения из `counts` знания и редкие значения находятся; частые нет."""
    import json as _json

    d = tmp_path / "p" / "knowledge" / "auto"
    d.mkdir(parents=True)
    fact = lambda i, col, vals, counts: {"id": i, "table": "public.t", "kind": "code", "text": "x", "status": "assumed",  # noqa: E731
                                         "data": {"column": col, "values": vals, "counts": counts}, "evidence": [], "affects_numbers": False}
    (d / "public.t.json").write_text(_json.dumps({"format": 1, "table": "public.t", "kind": "table", "comment": "", "rows_estimate": 10,
                                                  "fingerprint": "f", "checked_at": "x", "columns": [{"name": "a", "type": "text"}],
                                                  "facts": [fact("k-1", "a", {"x": "", "y": "", "NULL": ""}, {"x": 9, "y": 4, "NULL": 1})]}),
                                    encoding="utf-8")
    bad = ks.rare_shown_values(tmp_path / "p")
    assert bad == [{"table": "public.t", "column": "a", "value": "y", "rows": 4}]


def test_new_knowledge_kinds_are_scored_fraction_units_table_copies_and_leaks():
    from analyst.contracts import Fact, FactKind, FactStatus

    def fact(kind, data, table="public.t"):
        return Fact("k-1", table, kind, "x", data, FactStatus.ASSUMED)

    unit = {"t": "unit", "table": "public.t", "column": "fare", "factor": 0.01}
    assert ks.fact_matches(unit, fact(FactKind.UNIT, {"column": "fare", "unit": "сотая доля", "factor": 0.01}))
    assert not ks.fact_matches(unit, fact(FactKind.UNIT, {"column": "fare", "unit": "тысячная", "factor": 0.001}))
    copy = {"t": "table_copy", "table": "public.t", "of": "public.rides"}
    assert ks.fact_matches(copy, fact(FactKind.TABLE, {"role": "копия", "copy_of": "public.rides"}))
    assert not ks.fact_matches(copy, fact(FactKind.TABLE, {"role": "копия", "copy_of": "public.other"}))
    # номера кузова и месяцы срока годности названы ложными «кодами» в списке запасных баз
    for src in ("bench_spare_fleet", "bench_spare_pharm"):
        truth = ks.load_truth(REPO / "bench" / "spare", src)
        cols = {s["column"] for s in truth["false"] if s["t"] == "code"}
        assert cols == ({"vin"} if src.endswith("fleet") else {"exp_dt"})


def test_period_edges_and_hinted_units_are_scored_as_correct():
    """Новый формат знаний: роли valid_from/valid_to (с парой) и единица по имени колонки."""
    from analyst.contracts import Fact, FactKind, FactStatus

    def date_fact(col, role, pair, table="public.t"):
        return Fact(f"k-{col}", table, FactKind.DATE, "x", {"column": col, "role": role, "pair": pair}, FactStatus.ASSUMED)

    a, b = date_fact("d1", "valid_from", "d2"), date_fact("d2", "valid_to", "d1")
    claims = [a, b]
    assert ks.period_edge(a, claims) == "start" and ks.period_edge(b, claims) == "end"
    assert ks.period_edge(a, [a]) is None  # парной колонки нет: край периода не подтверждён
    assert ks.period_edge(date_fact("d1", "valid_from", "d2"), [a, date_fact("d2", "valid_to", "other")]) is None  # пара не взаимна
    assert ks.period_edge(Fact("k-x", "public.t", FactKind.DATE, "x", {"column": "d", "role": "main"}, FactStatus.ASSUMED), claims) is None

    def unit(col, name):
        return Fact("k-u", "public.t", FactKind.UNIT, "x", {"column": col, "unit": name}, FactStatus.ASSUMED)

    assert ks.unit_is_hinted(unit("disc_pct", "процент")) and ks.unit_is_hinted(unit("km", "километр"))
    assert ks.unit_is_hinted(unit("lat_ms", "миллисекунда")) and ks.unit_is_hinted(unit("flaeche_ha", "гектар"))
    assert not ks.unit_is_hinted(unit("disc_pct", "тонна"))  # единица не соответствует подсказке
    assert not ks.unit_is_hinted(unit("amount", "процент"))  # подсказки в имени нет


def test_versioned_relation_to_a_period_table_is_not_left_unclassified(learned_open=None):
    """Правило 11: связь «код повторяется по периодам» к таблице с краями периода — верная; формулируется на синтетическом знании."""
    from analyst.contracts import Fact, FactKind, FactStatus

    rel = Fact("k-r", "public.a", FactKind.RELATION, "x", {"from": ["e"], "to": "public.p", "to_columns": ["e"], "versioned_by": ["vf"]}, FactStatus.ASSUMED)
    d1 = Fact("k-1", "public.p", FactKind.DATE, "x", {"column": "vf", "role": "valid_from", "pair": "vt"}, FactStatus.ASSUMED)
    d2 = Fact("k-2", "public.p", FactKind.DATE, "x", {"column": "vt", "role": "valid_to", "pair": "vf"}, FactStatus.ASSUMED)
    claims = [rel, d1, d2]
    assert any(g.kind is FactKind.DATE and g.table == str(rel.data["to"]) and ks.period_edge(g, claims) for g in claims)
    assert not any(g.kind is FactKind.DATE and g.table == "public.other" and ks.period_edge(g, claims) for g in claims)
