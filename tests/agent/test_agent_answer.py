"""Проверка ответа: числа только по ссылкам, BLOCKED, обрезанные результаты, предупреждения."""

from __future__ import annotations

from analyst.contracts import STAGE0_CHECKS

import json
from decimal import Decimal

import pytest
from agent_stubs import GROUPED, PLAIN, StubChecker, StubExecutor, call, final, reply

from analyst.agent.answer import AllowedNumbers, find_foreign_numbers, parse_final
from analyst.agent.policy import SendLevel
from analyst.agent.journal import read_journal
from analyst.contracts import CheckState, TurnLimits, TurnStatus


def ans(text: str, refs: dict | None = None, **extra) -> str:
    refs = refs if refs is not None else {}
    return json.dumps({"blocks": [{"text": text, "refs": refs}], **extra}, ensure_ascii=False)


TOTAL = {"n1": {"result": "r-0001", "column": "total", "key": {"supplier": "Альфа"}}}


def remarks(result) -> list[str]:
    return [x["remark"] for x in read_journal(result.journal) if x["kind"] == "answer.check" and x["outcome"] == "rejected"]


def run_with(rig, text: str, **kw):
    r = rig([reply(call("query_run", sql=GROUPED)), final(text), final(ans("Готово {{n1}}.", TOTAL))], **kw)
    result = r.ask(limits=TurnLimits(steps=3))
    return r, result


@pytest.mark.parametrize(
    "text",
    [
        "Выросли на 15 процентов",
        "Выросли на 15%",
        "Выручка 1200,50 тенге",
        "Закупки выросли вдвое",
        "Это треть всех закупок",
        "Всего два поставщика",
        "Три тысячи штук",
        "около сотни заказов",
        "полтора миллиона",
        "в 2,5 раза",
        "один поставщик",
        "Рост на 45.10.20",
        "Закупили 2000 тонн",
        "Выручка 1950 млн ₸",
        "Закупки упали до 2050",
        "Выросли на 500-м уровне",
        "Рост стопроцентный",
        "Закупки выросли в разы",
        "Выросли на порядок",
        "Рост двукратный и пятипроцентный",
        "Sales grew by two times",
        "Purchases doubled, about a hundred",
        "Выросли на 31.02.2026",
        "десятки поставщиков",
        "ноябрь 1950 млн",
        "Сумма за 2 квартал 2000 млн",
        "В ноябре 2000 тонн",
        "Q3 1999 тыс. единиц",
        "Доля половинная",
        "Рост двойной, потом тройной",
        "Объём удвоился",
        "Выросли в один раз",
        "Остался один поставщик",
        "Только одна таблица",
        "Одним поставщиком меньше",
        "С 35 по 40 ноября 2026",
        "2026 документов найдено",
        "в ноябре 1987 документов",
        "в 2026 документов найдено",
        "в ноябре 2026 заказов",
        "за 2050 поставщик дал",
        "Выросли дважды",
        "Выросли дважды в ноябре",
        "Закупки возросли трижды.",
        "Таких поставщиков ни одного из пяти",
    ],
)
def test_numbers_outside_references_are_rejected(text):
    assert find_foreign_numbers(text, AllowedNumbers.from_question("Сколько закупили?")), text


@pytest.mark.parametrize(
    "text",
    [
        "Закупки у {{e1}} выросли до {{n1}}.",
        "За ноябрь 2026 года",
        "С 2026-11-01 по 2026-12-01",
        "на 25.12.2026",
        "15 января 2026",
        "в 3-м квартале",
        "за 1-й квартал и Q3",
        "первый, второй и третий поставщики",
        "пятница, сотрудник, второстепенный",
        "дата 2026 года",
        "В 2026 году закупки выросли на {{n1}}",
        "За ноябрь 2026 — {{n1}}",
        "За 2025 г. закупки составили {{n1}}",
        "С 2025 по 2026 годы",
        "За 3 квартал 2026 года — {{n1}}",
        "Q4 2026: {{n1}}",
        "На 15 января поставщик {{e1}} закупил {{n1}}",
        "С 01.11.2026 по 30.11.2026",
        "В 15-й день месяца и 2-е место по объёму",
        "Стоимость закупки в этом месяце — {{n1}}",
        "Первый квартал, второе место, третий поставщик",
        "Purchases from {{e1}} reached {{n1}} in first quarter",
        "Топ поставщиков по стоимости и сотрудничеству",
        "Одна из причин — {{s}}: {{n1}}",
        "Ни один поставщик не превысил {{n1}}",
        "С 1 по 30 ноября 2026 закуплено {{n1}}",
        "С 1 по 30 ноября закуплено {{n1}}",
        "В период 15–20 ноября 2026 — {{n1}}",
        "Один из поставщиков, {{e1}}, дал {{n1}}",
        "Одно и то же значение в обоих периодах",
        "Ни одной ошибки не найдено, ни одного пропуска",
        "С 1 января по 31 марта 2026 года — {{n1}}",
        "В ноябре 2026 закупки составили {{n1}}",
        "Закупки за март 2026 г. равны {{n1}}",
        "Одним из лидеров стал {{e1}}",
        "С одной стороны, рост; с другой — спад: {{n1}}",
        "дважды загруженные платежи: {{n1}}",
        "трижды учтённые заказы: {{n1}}",
        "за 2026 поставщик {{e1}} дал {{n1}}",
        "в 2024 заказы шли ровно: {{n1}}",
        "в ноябре 2026 закуплено {{n1}}",
        "в 2026 разработка шла: {{n1}}",
        "Одним словом, рост {{n1}}",
    ],
)
def test_allowed_text(text):
    assert find_foreign_numbers(text, AllowedNumbers.from_question("Сколько закупили?")) == [], text


def test_year_from_question_or_params_is_allowed():
    allowed = AllowedNumbers.from_question("Что было с закупками в 2031?")
    assert find_foreign_numbers("Данные за 2031", allowed) == []
    assert find_foreign_numbers("Данные до 2050", allowed) == ["2050"]


def test_answer_without_reference_is_returned(rig):
    r, result = run_with(rig, ans("Закупки заметно выросли.", {}))
    assert "ни одной ссылки" in remarks(result)[0]
    assert result.status is TurnStatus.ANSWERED
    _, result = run_with(rig, ans("Закупки заметно выросли.", TOTAL))  # ссылка есть, но не использована
    assert "ни одной ссылки" in remarks(result)[0]


def test_year_in_query_params_is_allowed_in_answer(rig):
    ref = {"n1": {"result": "r-0001", "column": "total", "key": {"supplier": "Альфа"}}}
    params = {"period": {"start": "2031-01-01", "end": "2032-01-01"}}
    r = rig(
        [
            reply(call("query_run", sql=GROUPED, params=params)),
            final(ans("Данные за 2031: {{n1}}.", ref)),
        ]
    )
    assert r.ask().status is TurnStatus.ANSWERED


def test_numbers_from_the_question_are_allowed():
    allowed = AllowedNumbers.from_question("Топ 5 поставщиков за 3 месяца, и два лучших")
    assert find_foreign_numbers("пять лучших", allowed) == ["пять"]
    assert find_foreign_numbers("топ 5 за 3 месяца, два лучших", allowed) == []
    assert find_foreign_numbers("топ 6", allowed) == ["6"]


def test_parse_final_shapes():
    assert parse_final("мусор").__class__.__name__ == "ParseFailure"
    assert parse_final("[1]").__class__.__name__ == "ParseFailure"
    assert parse_final('{"declined":"нет данных"}').__class__.__name__ == "ParsedDecline"
    assert parse_final("```json\n" + ans("x") + "\n```").__class__.__name__ == "ParsedAnswer"
    assert parse_final(ans("x", extra_field=1)).__class__.__name__ == "ParseFailure"
    assert parse_final('{"blocks":[]}').__class__.__name__ == "ParseFailure"
    assert parse_final(ans("x", {"a": {"result": 1, "column": "c"}})).__class__.__name__ == "ParseFailure"


def test_answer_with_number_returns_to_agent(rig):
    r, result = run_with(rig, ans("Закупки выросли на 15 процентов {{n1}}.", TOTAL))
    assert result.status is TurnStatus.ANSWERED
    assert "число вне ссылки" in remarks(result)[0] and "15" in remarks(result)[0]
    assert result.answer.values[0].value == Decimal("1200.50")


def test_number_in_assumptions_is_also_checked(rig):
    r, result = run_with(rig, ans("Итого {{n1}}.", TOTAL, assumptions=["Взяли 30 дней"]))
    assert "допущения" in remarks(result)[0]


def test_unknown_placeholder_and_result(rig):
    _, result = run_with(rig, ans("Итого {{n9}}.", TOTAL))
    assert "нет описания ссылки для n9" in remarks(result)[0]
    bad = {"n1": {"result": "r-0042", "column": "total"}}
    _, result = run_with(rig, ans("Итого {{n1}}.", bad))
    assert "r-0042" in remarks(result)[0] and "не было" in remarks(result)[0]
    bad = {"n1": {"result": "r-0001", "column": "ghost", "key": {"supplier": "Альфа"}}}
    _, result = run_with(rig, ans("Итого {{n1}}.", bad))
    assert "нет колонки ghost" in remarks(result)[0]


def test_key_must_pick_exactly_one_row(rig):
    rows = [{"supplier": "Альфа", "total": 1}, {"supplier": "Альфа", "total": 2}, {"supplier": "Бета", "total": 3}]
    ex = StubExecutor({GROUPED: (["supplier", "total"], rows)})
    for key, expect in [({}, "укажи key"), ({"supplier": "Альфа"}, "несколько"), ({"supplier": "Гамма"}, "не найдена")]:
        ref = {"n1": {"result": "r-0001", "column": "total", "key": key}}
        r = rig([reply(call("query_run", sql=GROUPED)), final(ans("Итого {{n1}}.", ref)), final("мусор")], executor=ex)
        result = r.ask(limits=TurnLimits(steps=3))
        assert expect in remarks(result)[0], (key, remarks(result))
        ex = StubExecutor({GROUPED: (["supplier", "total"], rows)})


def test_single_row_result_needs_no_key(rig):
    ex = StubExecutor({GROUPED: (["total"], [{"total": Decimal("7")}])})
    r = rig(
        [reply(call("query_run", sql=GROUPED)), final(ans("Итого {{n1}}.", {"n1": {"result": "r-0001", "column": "total"}}))],
        executor=ex,
    )
    result = r.ask()
    assert result.status is TurnStatus.ANSWERED and result.answer.values[0].value == Decimal("7")


def test_blocked_number_cannot_be_given(rig):
    checker = StubChecker({GROUPED: {"Ч-02": (CheckState.BLOCKED, "соединение удваивает строки")}})
    r = rig(
        [
            reply(call("query_run", sql=GROUPED)),
            final(ans("Итого {{n1}}.", TOTAL)),
            reply(call("source_search", query="закуп")),
            final('{"declined":"число не удалось получить без ошибки"}'),
        ],
        checker=checker,
    )
    result = r.ask()
    assert "заблокирован" in remarks(result)[0] and "удваивает" in remarks(result)[0]
    assert result.status is TurnStatus.DECLINED
    assert result.answer is None


def test_blocked_other_result_does_not_block_a_clean_one(rig):
    checker = StubChecker({PLAIN: {"Ч-02": (CheckState.BLOCKED, "плохо")}})
    ex = StubExecutor(
        {
            PLAIN: (["total"], [{"total": 1}]),
            GROUPED: (["supplier", "total"], [{"supplier": "Альфа", "total": Decimal("1200.50")}]),
        }
    )
    ref = {"n1": {"result": "r-0002", "column": "total", "key": {"supplier": "Альфа"}}}
    r = rig(
        [reply(call("query_run", sql=PLAIN)), reply(call("query_run", sql=GROUPED)), final(ans("Итого {{n1}}.", ref))],
        checker=checker,
        executor=ex,
    )
    assert r.ask().status is TurnStatus.ANSWERED


def test_truncated_result_cannot_be_a_total(rig):
    ex = StubExecutor({GROUPED: (["supplier", "total"], [{"supplier": "Альфа", "total": 1}])}, truncated={GROUPED})
    r = rig([reply(call("query_run", sql=GROUPED)), final(ans("Итого {{n1}}.", TOTAL)), final("мусор")], executor=ex)
    result = r.ask(limits=TurnLimits(steps=3))
    assert "обрезан" in remarks(result)[0]
    sent = [x for x in read_journal(result.journal) if x["kind"] == "tool.result"][0]["content"]
    assert '"shape":"rows"' in sent and "Альфа" not in sent  # обрезанное не считается итогами


def test_a_warning_is_added_by_the_program_and_returns_the_answer_only_without_assumptions(rig):
    checker = StubChecker({GROUPED: {"Ч-07": (CheckState.WARNING, "главная дата — предположение")}})
    named, silent = ans("Итого {{n1}}.", TOTAL, assumptions=["дата заказа"]), ans("Итого {{n1}}.", TOTAL)
    r = rig([reply(call("query_run", sql=GROUPED)), final(named), final(named)], checker=checker)
    result = r.ask()
    assert result.status is TurnStatus.ANSWERED and remarks(result) == []  # возврата нет, а предупреждение человек видит
    assert result.answer.assumptions == ("дата заказа", "Ч-07: главная дата — предположение")
    r = rig([reply(call("query_run", sql=GROUPED)), final(silent), final(silent), final(silent)], checker=checker)
    result = r.ask()
    assert result.status is TurnStatus.ANSWERED
    assert len(remarks(result)) == 1 and "Ч-07" in remarks(result)[0]
    assert result.answer.assumptions == ("Ч-07: главная дата — предположение",)
    assert result.answer.values[0].passport.state is CheckState.WARNING  # предупреждение остаётся в паспорте


def test_decline_requires_source_search(rig):
    r = rig([final('{"declined":"данных нет"}'), reply(call("source_search", query="закуп")), final('{"declined":"данных нет, искал по закуп"}')])
    result = r.ask()
    assert result.status is TurnStatus.DECLINED
    assert "source_search" in remarks(result)[0]
    assert result.reason == "данных нет, искал по закуп"


def test_decline_with_number_is_rejected(rig):
    r = rig([reply(call("source_search", query="x")), final('{"declined":"нашёл 12 таблиц"}'), final('{"declined":"не нашёл"}')])
    result = r.ask()
    assert result.status is TurnStatus.DECLINED and "12" in remarks(result)[0]


def test_values_carry_passports_with_findings(rig):
    r = rig([reply(call("query_run", sql=GROUPED)), final(ans("Итого {{n1}}.", TOTAL))])
    result = r.ask()
    passport = result.answer.values[0].passport
    assert len(passport.checks) == len(STAGE0_CHECKS) and passport.result == "r-0001" and passport.column == "total"


def test_agent_never_gets_a_number_through_result_text(rig):
    # число, которое модель «знает» из результата, но не оформила ссылкой, не проходит
    r = rig([reply(call("query_run", sql=GROUPED)), final(ans("Итого 1200.50", {})), final(ans("Итого {{n1}}.", TOTAL))])
    result = r.ask()
    assert "1200.50" in remarks(result)[0]


@pytest.mark.parametrize("text", ["Предупреждение Ч-09 снял запросом.", "Warning C-09 is about the balance.", "Дашборд собран за два шага.", "Данные на трёх плитках.", "Built in three steps."])
def test_the_make_up_of_an_answer_is_not_a_number_about_data(text):
    assert not find_foreign_numbers(text, AllowedNumbers())


@pytest.mark.parametrize("text", ["Три линии простаивали.", "В таблице 25 колонок.", "Пять запросов клиентов.", "Рост 9% за два года.", "Ч-095 тонн."])
def test_a_number_about_data_is_still_caught(text):
    assert find_foreign_numbers(text, AllowedNumbers()), text


def test_words_that_point_back_and_the_percent_factor_are_not_numbers_about_data():
    empty = AllowedNumbers()
    for text in ("оно совпадает с этими двумя числами", "равно этим двум", "сумма факта / сумма плана × 100", "делённая на план и умноженная на сто",
                 "it equals these two values", "fact divided by plan, multiplied by 100"):
        assert find_foreign_numbers(text, empty) == [], text
    for text in ("два цеха стояли", "выросло в два раза", "план выполнен на 100 %", "умноженная на 1000", "просрочен один платёж", "продано 100 штук"):
        assert find_foreign_numbers(text, empty), text


def test_covering_leaves_the_words_and_the_references():
    from analyst.agent.answer import cover_numbers

    text, n = cover_numbers("Сошлось: {{a1}} т за 30 дней, в одну группу попали все.", AllowedNumbers(), "[?]")
    assert text == "Сошлось: {{a1}} т за [?] дней, в [?] группу попали все." and n == 2
    assert cover_numbers("Итог {{a1}} т", AllowedNumbers(), "[?]") == ("Итог {{a1}} т", 0)


def test_a_phrase_before_the_answer_is_dropped_and_the_answer_is_still_checked():
    body = '{"blocks":[{"text":"Итог {{n}}","refs":{"n":{"result":"r-0001","column":"c"}}}],"assumptions":[],"not_done":[]}'
    for text in ("Даю итоговый ответ.\n\n" + body, "Готово:\n```json\n" + body + "\n```"):
        got = parse_final(text)
        assert got == parse_final(body), text
    for text in (body + " и ещё 25", body + body, "Ответ {не json}", 'Смотри {"blocks": [оборвано'):
        assert type(parse_final(text)).__name__ == "ParseFailure", text


def test_a_result_number_is_a_name():
    assert find_foreign_numbers("Предупреждение у r-0170 и r-0173.", AllowedNumbers()) == []
    assert find_foreign_numbers("потеря r-0170 и ещё 173", AllowedNumbers()) == ["173"]


def test_a_warning_added_by_the_program_is_masked_for_the_model_and_full_for_the_person(rig):
    checker = StubChecker({GROUPED: {"Ч-07": (CheckState.WARNING, "90 из 2490 строк записаны дважды")}})
    r = rig([reply(call("query_run", sql=GROUPED)), final(ans("Итого {{n1}}.", TOTAL, assumptions=["дата заказа"]))], checker=checker)
    result = r.ask(level=SendLevel.SCHEMA)
    sent = next(x["content"] for x in read_journal(result.journal) if x["kind"] == "tool.result")
    assert "2490" not in sent
    assert result.answer.assumptions[-1] == "Ч-07: 90 из 2490 строк записаны дважды"
