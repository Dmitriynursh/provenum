"""0.3.0, разделы 1 и 2: имена и единицы с цифрой, права, форма «состав данных», предел токенов, спасение ответа, граница выбранных таблиц."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal

import pytest
from agent_stubs import GROUPED, PURCHASES, SUPPLIERS, ScriptedHuman, StubKnowledge, call, final, reply, table
from agent_support import run

from analyst.agent import words
from analyst.agent.answer import AllowedNumbers, find_foreign_numbers
from analyst.agent.journal import read_journal
from analyst.agent.scope import TableScope
from analyst.contracts import KnowledgeMode, Question, SendLevel, TurnLimits, TurnStatus, Usage
from analyst.service import agent_source as src

# --- 1.5: имена и единицы с цифрой -------------------------------------------------------------------------------------

NAMES = ["dwh.gas_m3_prod", "dwh.t2024", "gas_m3", "Q1_plan", "2024", "oil_co2"]


def foreign(text: str, **kw) -> list[str]:
    return find_foreign_numbers(text, AllowedNumbers().with_names(NAMES), **kw)


def test_names_of_the_source_and_units_with_a_digit_are_not_numbers():
    assert foreign("Колонка gas_m3 в таблице dwh.gas_m3_prod хранит добычу в м3, площадь в км2, выбросы CO2, объём в m3 и км²") == []
    assert foreign("Колонка Q1_plan (план первого квартала) и oil_co2") == []
    assert foreign("dwh.t2024.gas_m3") == []


@pytest.mark.parametrize("text", ["3 месторождения", "выросло в 3 раза", "рост_25", "вырос на25", "gas_m3_total", "100м3", "gas_m4"])
def test_real_numbers_and_unknown_names_with_a_digit_stay_numbers(text):
    assert foreign(text), text


def test_a_name_made_of_digits_is_not_a_loophole():
    assert foreign("Таблица 2024") == ["2024"]  # «2024» есть среди имён источника, но одни цифры именем не считаются
    assert foreign("Есть таблица t2024 и 2024 строк") == ["2024"]


def test_without_the_catalog_the_old_behaviour_stays():
    assert find_foreign_numbers("gas_m3", AllowedNumbers()) == ["3"]  # имя берётся из каталога источника, а не «любое слово с цифрой»


# --- помощники ------------------------------------------------------------------------------------------------------------

GAS = replace(table("dwh.production", [("well", "text"), ("gas_m3", "numeric")], "Добыча газа по скважинам, м3"), readable=False)
OIL = replace(table("dwh.oil", [("well", "text"), ("oil_t", "numeric")], "Добыча нефти"), readable=False)

CATALOG_ANSWER = json.dumps(
    {"catalog_only": True, "blocks": [{"text": "По добыче есть таблица dwh.production (колонка gas_m3, добыча газа в м3) и таблица dwh.oil."}],
     "assumptions": [], "not_done": ["Данные таблиц прочитать нельзя: у роли нет права SELECT."]},
    ensure_ascii=False,
)


def options_for(knowledge, scope_names=(), human=None, dialect="postgres"):
    def make():
        out = {"sql_tables": src.sql_tables(knowledge, dialect)}
        if scope_names:
            async def ask(name):
                q = Question(f"Разрешить {name}?", ("allow", "all", "only"), "scope")
                answer = await human.answer(q)
                return answer, q, answer

            out["scope"] = TableScope(scope_names, ask)
        return out

    return make


def tool_results(path) -> list[dict]:
    return [r for r in read_journal(path) if r["kind"] == "tool.result"]


def error_code(record) -> str:
    return json.loads(record["content"].split("\n", 1)[0]).get("error", {}).get("code", "")


# --- повтор случая владельца ---------------------------------------------------------------------------------------------------


def test_owner_case_role_without_rights_gets_an_answer_about_the_data_in_three_model_calls(rig):
    kn = StubKnowledge([GAS, OIL])
    script = [reply(call("source_search", "c1", query="добыч")), reply(call("table_describe", "c2", table="dwh.production")), final(CATALOG_ANSWER)]
    r = rig(script, knowledge=kn, runtime_options=options_for(kn))
    result = r.ask("Какие данные есть по добыче?")
    assert result.status is TurnStatus.ANSWERED, result.reason
    assert result.answer is not None and result.answer.catalog_only and result.answer.values == ()
    assert r.gateway.calls == 3  # раньше: отклонённый «м3» и gas_m3, затем отказы в правах по каждой таблице, ход сгорал
    assert r.executor.queries == []  # базе ничего не отправлено
    search = json.loads(tool_results(result.journal)[0]["content"].split("\n", 1)[0])
    assert search["ok"]


def test_search_and_description_show_access_false(rig):
    kn = StubKnowledge([GAS, PURCHASES])
    r = rig([reply(call("source_search", "c1", query="d")), reply(call("table_describe", "c2", table="dwh.production")), final(CATALOG_ANSWER)], knowledge=kn)
    result = r.ask("Какие данные есть?")
    res = tool_results(result.journal)
    assert '"access":false' in res[0]["content"].replace(" ", "") and res[0]["content"].count('"access":false'.replace(":", ": ")) + res[0]["content"].count('"access":false') == 1
    assert '"access":false' in res[1]["content"].replace(" ", "")
    assert '"readable_matches":' in res[0]["content"].replace(" ", "")


def test_query_and_profile_of_an_unreadable_table_fail_at_once_without_the_database(rig):
    kn = StubKnowledge([GAS, PURCHASES])
    script = [
        reply(call("query_run", "c1", sql="SELECT well, sum(gas_m3) FROM dwh.production GROUP BY well")),
        reply(call("column_profile", "c2", table="dwh.production", column="gas_m3")),
        reply(call("query_run", "c3", sql="SELECT * FROM dwh.purchases p JOIN dwh.production g ON g.well = p.supplier")),
        final(CATALOG_ANSWER),
    ]
    r = rig(script, knowledge=kn, runtime_options=options_for(kn))
    result = r.ask("Сколько добыли?")
    res = tool_results(result.journal)
    assert [error_code(x) for x in res[:3]] == ["no_access"] * 3
    assert "dwh.production" in res[0]["content"] and "SELECT" in res[0]["content"]  # название таблицы и готовое действие
    assert r.executor.queries == []


def test_fake_model_writing_m3_and_gas_m3_in_a_normal_answer_is_accepted(rig):
    kn = StubKnowledge([replace(PURCHASES, columns=PURCHASES.columns + (table("x", [("gas_m3", "numeric")]).columns[0],))])
    answer = json.dumps(
        {"blocks": [{"text": "Колонка gas_m3 хранит объём в м3; закупки у {{e1}}.", "refs": {"e1": {"result": "r-0001", "column": "supplier", "key": {}}}}],
         "assumptions": [], "not_done": []},
        ensure_ascii=False,
    )
    r = rig([reply(call("source_search", "c1", query="закуп")), reply(call("query_run", "c2", sql=GROUPED)), final(answer)], knowledge=kn)
    result = r.ask("Сколько закупили?")
    assert result.status is TurnStatus.ANSWERED, result.reason
    assert r.gateway.calls == 3


# --- форма «состав данных» --------------------------------------------------------------------------------------------------


def catalog(text: str, **extra) -> str:
    return json.dumps({"catalog_only": True, "blocks": [{"text": text}], "assumptions": [], "not_done": [], **extra}, ensure_ascii=False)


@pytest.mark.parametrize("text", ["Есть 3 таблицы по добыче.", "Три таблицы по добыче.", "Данные с 2019 года.", "Таблица dwh.production, 12.5 тысяч строк."])
def test_catalog_form_forbids_any_number(rig, text):
    kn = StubKnowledge([GAS])
    r = rig([reply(call("source_search", "c1", query="d")), final(catalog(text)), final(CATALOG_ANSWER)], knowledge=kn)
    result = r.ask("Какие данные есть?")
    checks = [x for x in read_journal(result.journal) if x["kind"] == "answer.check"]
    assert checks[0]["outcome"] == "rejected" and checks[1]["outcome"] == "accepted"
    assert result.answer is not None and result.answer.catalog_only


def test_catalog_form_needs_a_search_first_and_has_no_references(rig):
    kn = StubKnowledge([GAS])
    r = rig([final(catalog("Есть таблица dwh.production.")), reply(call("source_search", "c1", query="d")), final(catalog("Есть {{n1}}.")), final(CATALOG_ANSWER)], knowledge=kn)
    result = r.ask("Какие данные есть?")
    checks = [x for x in read_journal(result.journal) if x["kind"] == "answer.check"]
    assert [c["outcome"] for c in checks] == ["rejected", "rejected", "accepted"]
    assert "source_search" in checks[0]["remark"]


def test_catalog_flag_must_be_true(rig):
    kn = StubKnowledge([GAS])
    bad = json.dumps({"catalog_only": "да", "blocks": [{"text": "Есть таблица."}]}, ensure_ascii=False)
    r = rig([reply(call("source_search", "c1", query="d")), final(bad), final(CATALOG_ANSWER)], knowledge=kn)
    result = r.ask("Какие данные есть?")
    assert [c["outcome"] for c in read_journal(result.journal) if c["kind"] == "answer.check"] == ["rejected", "accepted"]


def test_instructions_describe_the_form_and_say_when_not_to_use_it():
    from analyst.agent.context import load_instructions

    for lang in ("ru", "en"):
        text = load_instructions(lang)
        assert "catalog_only" in text and "access: false" in text and "out_of_scope" in text
    assert "эта форма не годится" in load_instructions("ru") and "does not fit" in load_instructions("en")


# --- 1.6: предел токенов ---------------------------------------------------------------------------------------------------------


def cached(item):
    return replace(item, usage=Usage(input_tokens=60_000, cached_tokens=55_000, output_tokens=100, money=Decimal("0.01")))


def cached_script():
    from test_agent_loop import ANSWER

    return [cached(reply(call("source_search", "c1", query="закуп"))), cached(reply(call("query_run", "c2", sql=GROUPED))), cached(final(ANSWER))]


def test_token_limit_counts_only_new_tokens(rig):
    result = rig(cached_script()).ask(limits=TurnLimits(tokens=50_000))
    assert result.status is TurnStatus.ANSWERED, result.reason  # вход 180 тысяч, но из кэша 165 тысяч


def test_old_rule_stays_for_old_records_and_their_replay(rig):
    r = rig(cached_script(), rules=1)
    result = r.ask(limits=TurnLimits(tokens=50_000))
    assert result.status is TurnStatus.LIMIT and result.reason.endswith("токены")
    records = read_journal(result.journal)
    assert next(x for x in records if x["kind"] == "versions")["rules"] == 1
    old = [{k: v for k, v in x.items() if k != "rules"} if x["kind"] == "versions" else x for x in records]  # запись до 0.3.0: поля нет
    report = run(r.agent.replay(old))
    assert report.identical, report.differences and report.status == "limit"
    new_run = rig(cached_script()).ask(limits=TurnLimits(tokens=50_000))
    assert next(x for x in read_journal(new_run.journal) if x["kind"] == "versions")["rules"] == 3


# --- 1.7: два отклонённых ответа подряд ------------------------------------------------------------------------------------------

GOOD = {"text": "Закупки у {{e1}} составили {{n1}}.", "refs": {"e1": {"result": "r-0001", "column": "supplier", "key": {}}, "n1": {"result": "r-0001", "column": "total", "key": {}}}}
BAD = {"text": "Это на 25 процентов выше прошлого года.", "refs": {}}
BAD_REF = {"text": "Выросло на {{x}}.", "refs": {"x": {"result": "r-0099", "column": "total", "key": {}}}}


def answer_of(*blocks, **extra) -> str:
    return json.dumps({"blocks": list(blocks), "assumptions": [], "not_done": [], **extra}, ensure_ascii=False)


def with_refs(rig, script, **kw):
    from agent_stubs import RefGateway

    r = rig([], **kw)
    r.gateway = RefGateway(script)
    r.agent._gateway = r.gateway  # noqa: SLF001
    return r


def test_second_rejected_final_gives_only_the_checked_part_with_an_honest_note(rig):
    script = [reply(call("source_search", "c1", query="закуп")), reply(call("query_run", "c2", sql=GROUPED)),
              final(answer_of(GOOD, BAD).replace("r-0001", "r-FIRST")), final(answer_of(GOOD, BAD).replace("r-0001", "r-FIRST")), final("не понадобится")]
    r = with_refs(rig, script)
    result = r.ask("Сколько закупили?")
    assert result.status is TurnStatus.ANSWERED, result.reason
    assert r.gateway.calls == 4  # дальше ход не тянется
    a = result.answer
    assert a is not None and [b.text for b in a.blocks] == [GOOD["text"]] and a.values and not a.catalog_only
    assert a.not_done[0] == words.RU["fb_1"] and "25" not in json.dumps([b.text for b in a.blocks] + list(a.not_done) + list(a.assumptions), ensure_ascii=False)
    kinds = [x["kind"] for x in read_journal(result.journal)]
    assert kinds.count("answer.check") == 2 and kinds.count("answer.salvage") == 1
    assert run(r.agent.replay(result.journal)).identical


def test_a_stray_number_is_covered_and_the_proved_conclusion_around_it_stays(rig):
    """Живой случай: из-за «за 30 дней» пропадал весь абзац вместе с доказанным ответом «сходится»."""
    stray = {**GOOD, "text": "Сходится: закупки у {{e1}} составили {{n1}} за 30 дней."}
    script = [reply(call("source_search", "c1", query="закуп")), reply(call("query_run", "c2", sql=GROUPED)),
              final(answer_of(stray).replace("r-0001", "r-FIRST")), final(answer_of(stray).replace("r-0001", "r-FIRST")), final("не понадобится")]
    r = with_refs(rig, script)
    result = r.ask("Сколько закупили?")
    assert result.status is TurnStatus.ANSWERED and result.answer is not None
    assert [b.text for b in result.answer.blocks] == ["Сходится: закупки у {{e1}} составили {{n1}} за [число без источника] дней."]
    assert result.answer.not_done[:2] == (words.RU["fb_1"], words.RU["fb_7"].format(e0=1))
    assert run(r.agent.replay(result.journal)).identical


def test_when_nothing_checked_is_left_it_is_an_honest_refusal_without_the_failed_numbers(rig):
    script = [reply(call("source_search", "c1", query="закуп")), reply(call("query_run", "c2", sql=GROUPED)), final(answer_of(BAD)), final(answer_of(BAD, BAD_REF)), final("нет")]
    result = rig(script).ask("Сколько закупили?")
    assert result.status is TurnStatus.DECLINED
    assert "25" not in result.reason and "r-0001" in result.reason and "не показан" in result.reason


def test_new_work_between_rejections_does_not_count_and_one_rejection_is_not_enough(rig):
    from test_agent_loop import ANSWER

    script = [reply(call("source_search", "c1", query="закуп")), reply(call("query_run", "c2", sql=GROUPED)), final(answer_of(BAD)),
              reply(call("source_search", "c3", query="другое")), final(answer_of(BAD)), final(ANSWER)]
    result = rig(script).ask("Сколько закупили?")
    assert result.status is TurnStatus.ANSWERED and result.answer is not None and len(result.answer.values) == 2
    assert not any(x["kind"] == "answer.salvage" for x in read_journal(result.journal))


def test_garbage_finals_do_not_burn_the_turn_under_new_rules(rig):
    r = rig([final("мусор")] * 5)
    result = r.ask()
    assert result.status is TurnStatus.DECLINED and r.gateway.calls == 2


# --- раздел 2: граница выбранных таблиц -----------------------------------------------------------------------------------------

KN = StubKnowledge([PURCHASES, SUPPLIERS])
SELECTED = ["dwh.purchases"]
BYPASS = {
    "alias": "SELECT s.name FROM dwh.purchases p JOIN dwh.suppliers s ON s.id = p.amount",
    "cte": "WITH x AS (SELECT name FROM dwh.suppliers) SELECT name FROM x",
    "subquery": "SELECT supplier FROM dwh.purchases WHERE supplier IN (SELECT name FROM dwh.suppliers)",
    "quotes_and_case": 'SELECT "NAME" FROM "DWH"."Suppliers"',
    "bare_name": "SELECT name FROM suppliers",
    "cte_named_like_selected": "WITH purchases AS (SELECT name FROM dwh.suppliers) SELECT * FROM purchases",
    "union": "SELECT supplier FROM dwh.purchases UNION ALL SELECT name FROM dwh.suppliers",
    "lateral": "SELECT * FROM dwh.purchases p, LATERAL (SELECT name FROM dwh.suppliers LIMIT 1) s",
    "unparsable": "SELECT FROM WHERE (((",
}


def scoped(rig, script, human):
    return rig(script, knowledge=KN, human=human, runtime_options=options_for(KN, SELECTED, human))


@pytest.mark.parametrize("sql", list(BYPASS.values()), ids=list(BYPASS))
def test_every_way_around_the_selection_asks_first_and_a_refusal_is_out_of_scope(rig, sql):
    human = ScriptedHuman(["only"])
    r = scoped(rig, [reply(call("query_run", "c1", sql=sql)), reply(call("query_run", "c2", sql=sql + " ")), final(json.dumps({"declined": "нет доступа"}, ensure_ascii=False))], human)
    result = r.ask("Покажи поставщиков")
    res = tool_results(result.journal)
    assert error_code(res[0]) == "out_of_scope" and error_code(res[1]) == "out_of_scope"
    assert r.executor.queries == []  # до базы не дошло
    assert len(human.questions) <= 1  # «только выбранные» помнится: о той же таблице второй раз не спрашиваем
    if sql != BYPASS["unparsable"]:
        assert len(human.questions) == 1 and "dwh.suppliers" in human.questions[0].text


def test_query_inside_the_selection_does_not_ask(rig):
    human = ScriptedHuman([])
    r = scoped(rig, [reply(call("query_run", "c1", sql=GROUPED)), final(json.dumps({"declined": "x"}))], human)
    result = r.ask("Закупки")
    assert error_code(tool_results(result.journal)[0]) == "" and human.questions == []


def test_allow_is_for_one_table_and_remembered(rig):
    from agent_stubs import StubExecutor

    sql = "SELECT name FROM dwh.suppliers"
    ex = StubExecutor({sql: (["name"], [{"name": "Альфа"}])})
    human = ScriptedHuman(["allow"])
    r = rig([reply(call("query_run", "c1", sql=sql)), reply(call("query_run", "c2", sql=sql + " LIMIT 5")), final(json.dumps({"declined": "x"}))], knowledge=KN, human=human,
            executor=ex, runtime_options=options_for(KN, SELECTED, human))
    ex.scripts[sql + " LIMIT 5"] = (["name"], [{"name": "Бета"}])
    result = r.ask("Поставщики")
    assert len(human.questions) == 1 and len(ex.queries) == 2
    assert [x["kind"] for x in read_journal(result.journal)].count("question") == 1  # вопрос виден в журнале хода


def test_allow_all_stops_questions_and_only_selected_refuses_everything_else(rig):
    from agent_stubs import StubExecutor

    ex = StubExecutor({"SELECT 1 FROM dwh.suppliers": (["x"], [{"x": 1}]), "SELECT 2 FROM dwh.purchases": (["x"], [{"x": 2}])})
    human = ScriptedHuman(["all"])
    r = rig([reply(call("table_describe", "c1", table="dwh.suppliers")), reply(call("query_run", "c2", sql="SELECT 1 FROM dwh.suppliers")), final(json.dumps({"declined": "x"}))],
            knowledge=KN, human=human, executor=ex, runtime_options=options_for(KN, SELECTED, human))
    r.ask("Поставщики")
    assert len(human.questions) == 1 and len(ex.queries) == 1


def test_describe_and_profile_of_an_unselected_table_ask_too(rig):
    human = ScriptedHuman(["only"])
    r = scoped(rig, [reply(call("table_describe", "c1", table="dwh.suppliers")), reply(call("column_profile", "c2", table="dwh.suppliers", column="name")), final(json.dumps({"declined": "x"}))], human)
    result = r.ask("Поставщики")
    assert [error_code(x) for x in tool_results(result.journal)[:2]] == ["out_of_scope", "out_of_scope"]
    assert len(human.questions) == 1 and r.executor.queries == []


def test_search_shows_the_rest_as_not_selected(rig):
    human = ScriptedHuman([])
    r = scoped(rig, [reply(call("source_search", "c1", query="dwh")), final(json.dumps({"declined": "x"}))], human)
    result = r.ask("Закупки")
    items = json.loads(tool_results(result.journal)[0]["content"].split("\n", 1)[1].split("<<<")[0] or "[]") if False else tool_results(result.journal)[0]["content"]
    assert '"selected":false' in items.replace(" ", "") and '"selected":true' in items.replace(" ", "")
    assert human.questions == []


def test_selected_tables_are_described_in_the_task_by_the_same_code_as_table_describe(rig):
    from analyst.service.agent_svc import _selected_task

    human = ScriptedHuman([])
    r = rig([reply(call("source_search", "c1", query="закуп")), final(json.dumps({"declined": "x"}))], knowledge=KN, human=human,
            runtime_options=options_for(KN, SELECTED, human), task_extra=lambda rt: _selected_task(rt, SELECTED))
    result = r.ask("Закупки")
    first = next(x for x in read_journal(result.journal) if x["kind"] == "model.sent")["messages"][0]["content"]
    assert "[выбранные таблицы]" in first and "dwh.purchases" in first and "ordered_at" in first and "Закупки по поставщикам" in first
    assert "dwh.suppliers" not in first.split("Вопрос человека:")[1].split("[условия хода]")[0].replace("dwh.purchases", "")
    start = next(x for x in read_journal(result.journal) if x["kind"] == "turn.start")
    assert "Закупки по поставщикам" in start["task"]  # журнал хранит то, что ушло модели
    assert run(r.agent.replay(result.journal)).identical


def test_level_one_hides_comments_in_the_selected_tables_description_too(rig):
    from analyst.service.agent_svc import _selected_task

    human = ScriptedHuman([])
    r = rig([final(json.dumps({"declined": "x"}))] * 2, knowledge=KN, human=human, runtime_options=options_for(KN, SELECTED, human),
            task_extra=lambda rt: _selected_task(rt, SELECTED))
    result = r.ask("Закупки", level=SendLevel.SCHEMA, knowledge=KnowledgeMode.NONE)
    first = next(x for x in read_journal(result.journal) if x["kind"] == "model.sent")["messages"][0]["content"]
    assert "ordered_at" in first and "Закупки по поставщикам" not in first


def test_hidden_columns_are_not_profiled_through_the_new_paths(rig):
    human = ScriptedHuman([])
    r = rig([reply(call("column_profile", "c1", table="dwh.purchases", column="amount")), final(json.dumps({"declined": "x"}))], knowledge=KN, human=human,
            runtime_options=lambda: {**options_for(KN, SELECTED, human)(), "hidden_columns": ["dwh.purchases.amount"]})
    result = r.ask("Закупки")
    assert error_code(tool_results(result.journal)[0]) == "denied" and r.executor.queries == []


def test_a_twice_rejected_refusal_keeps_the_useful_sentences(rig):
    text = "Прочитать таблицы нельзя, прав нет. По описаниям есть витрина закупок по месяцам. В ней 25 колонок. Попросите право на чтение."
    body = json.dumps({"declined": text}, ensure_ascii=False)
    result = rig([reply(call("source_search", "c1", query="закуп")), final(body), final(body), final("не понадобится")]).ask("Какие данные есть?")
    assert result.status is TurnStatus.DECLINED
    assert result.reason == "Прочитать таблицы нельзя, прав нет. По описаниям есть витрина закупок по месяцам. Попросите право на чтение."


def test_a_twice_rejected_description_loses_only_the_sentence_with_a_number(rig):
    body = json.dumps({"catalog_only": True, "blocks": [{"text": "Есть витрина закупок. В ней 25 колонок."}]}, ensure_ascii=False)
    result = rig([reply(call("source_search", "c1", query="закуп")), final(body), final(body), final("не понадобится")]).ask("Какие данные есть?")
    assert result.status is TurnStatus.ANSWERED and result.answer is not None and result.answer.catalog_only
    assert [b.text for b in result.answer.blocks] == ["Есть витрина закупок."] and result.answer.not_done


def test_a_table_newer_than_the_catalog_is_not_lost_from_the_query():
    from types import SimpleNamespace

    from analyst.service import agent_source as src

    names = src.sql_tables(SimpleNamespace(tables=lambda: [SimpleNamespace(name="dm.a")]), "postgres")
    assert names("select * from dm.a join dm.fresh using (id)") == {"dm.a", "dm.fresh"}


def test_a_long_turn_reminds_the_model_to_answer_and_replays(rig):
    calls = [reply(call("source_search", f"c{i}", query=f"слово{i}")) for i in range(9)]
    r = rig([*calls, final('{"declined":"не нашёл"}')])
    result = r.ask()
    note = words.RU["loo_31"].split(":")[0]
    asked = [str(x) for x in r.gateway.requests] if hasattr(r.gateway, "requests") else None
    if asked is not None:
        assert note not in asked[7] and note in asked[8]
    assert result.status is TurnStatus.DECLINED and run(r.agent.replay(result.journal)).identical


def test_a_query_without_a_table_is_not_run(rig):
    r = rig([reply(call("query_run", "c1", sql="select 1 as x")), reply(call("source_search", "c2", query="закуп")), final('{"declined":"не нашёл"}')])
    result = r.ask()
    got = next(x["content"] for x in read_journal(result.journal) if x["kind"] == "tool.result")
    assert "no_table" in got and not r.executor.queries
