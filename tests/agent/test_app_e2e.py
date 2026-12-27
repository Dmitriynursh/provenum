"""Полный путь с настоящими частями: защита, выполнение, проверки, паспорт, агент и сервер 127.0.0.1:5540.

Ответы модели записаны (живой модели нет). Числа сверяются с прямым запросом к серверу, не с цифрой в тесте.
Нет сервера или баз — тесты пропускаются.
"""

from __future__ import annotations

from analyst.contracts import STAGE0_CHECKS

import asyncio
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from agent_stubs import RefGateway, ScriptedHuman, call, final, reply
from agent_support import SHARED, direct, server_info

from analyst.agent.journal import read_journal
from analyst.app import Application, Paths, default_paths
from analyst.contracts import Fact, FactKind, FactStatus, KnowledgeMode, SendLevel, TurnLimits, TurnStatus
from analyst.knowledge import learn_project
from analyst.knowledge.discover import DiscoverConfig
from analyst.models import RecordedGateway
from analyst.sources import PostgresConfig, PostgresExecutor
from analyst.report import Reporter, format_turn


def answer_json(text: str, **refs) -> str:
    return json.dumps(
        {"blocks": [{"text": text, "refs": refs}], "assumptions": [], "not_done": []}, ensure_ascii=False
    )


def ref(result: str, column: str, **key):
    return {"result": result, "column": column, "key": key}


@pytest.fixture(autouse=True)
def _use_projects(projects, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "PROJECTS", projects, raising=False)


PROJECTS: dict = {}


def turn(tmp_path, script, task="Тест", source="bench_clear", human=None, mode=KnowledgeMode.NONE, limits=None, lines=None):
    app = Application(
        gateway=RefGateway(script),
        paths=Paths(tmp_path, SHARED),
        project_for=lambda name: PROJECTS[name],
        today=lambda: date(2026, 1, 1),
        observer=Reporter((lines if lines is not None else []).append),
    )
    result = asyncio.run(
        app.run(task, source=source, knowledge=mode, level=SendLevel.AGGREGATES,
                human=human or ScriptedHuman(), limits=limits or TurnLimits())
    )
    return app, result


def test_correct_answer_matches_direct_query(tmp_path):
    expected = direct("bench_clear", "select count(*) from public.customers where city = 'Алматы'")
    sql = "SELECT count(*) AS n FROM public.customers WHERE city = 'Алматы'"
    lines: list[str] = []
    app, result = turn(
        tmp_path,
        [reply(call("query_run", sql=sql)), final(answer_json("Клиентов из Алматы: {{n1}}.", n1=ref("r-FIRST", "n")))],
        task="Сколько клиентов из Алматы?", lines=lines,
    )
    assert result.status is TurnStatus.ANSWERED, result.reason
    (value,) = result.answer.values
    assert value.value == expected
    assert value.passport.result == "r-0001" and value.passport.tables == ("public.customers",)
    assert len(value.passport.checks) == len(STAGE0_CHECKS)
    out = format_turn(result)
    assert f"Клиентов из Алматы: {expected} [1]" in out and "ПАСПОРТ ЧИСЕЛ" in out and "цена $" in out
    assert any("Запрос к базе" in line for line in lines) and any("Проверки:" in line for line in lines)
    # ход воспроизводится по журналу с настоящей схемой
    report = asyncio.run(app.replay(result.journal, "bench_clear"))
    assert report.identical, report.differences


def test_proven_error_is_blocked_and_the_agent_fixes_it(tmp_path):
    expected = direct("bench_clear", "select sum(total_amount) from public.orders")
    bad = "SELECT sum(o.total_amount) AS total FROM public.orders o JOIN public.order_items i ON i.order_id = o.order_id"
    good = "SELECT sum(total_amount) AS total FROM public.orders"
    script = [
        reply(call("query_run", sql=bad)),
        final(answer_json("Итого {{n1}}.", n1=ref("r-FIRST", "total"))),
        reply(call("query_run", sql=good)),
        final(answer_json("Итого {{n1}}.", n1=ref("r-LAST", "total"))),
    ]
    app, result = turn(tmp_path, script, mode=KnowledgeMode.AUTO)
    assert result.status is TurnStatus.ANSWERED, result.reason
    records = read_journal(result.journal)
    first = next(r for r in records if r["kind"] == "check")
    assert first["state"] == "blocked" and any(f["id"] == "Ч-02" and f["result"] == "blocked" for f in first["findings"])
    rejected = [r for r in records if r["kind"] == "answer.check" and r["outcome"] == "rejected"]
    assert rejected and "заблокирован" in rejected[0]["remark"]
    (value,) = result.answer.values
    assert value.passport.result != first['result'] and value.value == expected
    assert value.passport.state.value == "clean"


def test_clarifying_question_goes_to_the_human(tmp_path):
    sql = "SELECT count(*) AS n FROM public.orders WHERE ship_date >= {{period.start}} AND ship_date < {{period.end}}"
    expected = direct("bench_clear", "select count(*) from public.orders where ship_date >= date '2024-11-01' and ship_date < date '2024-12-01'")
    human = ScriptedHuman(["по дате отгрузки"])
    ask = reply(call("ask_user", question="Считать по дате заказа или по дате отгрузки?", options=["заказа", "отгрузки"], affects="период"))
    script = [
        ask,
        reply(call("query_run", sql=sql, params={"period": {"start": "2024-11-01", "end": "2024-12-01"}})),
        final(answer_json("В ноябре 2024 отгружено {{n1}}.", n1=ref("r-FIRST", "n"))),
    ]
    _, result = turn(tmp_path, script, task="Сколько заказов в ноябре 2024?", human=human)
    assert result.status is TurnStatus.ANSWERED, result.reason
    assert human.questions[0].affects == "период"
    (value,) = result.answer.values
    assert value.value == expected
    assert value.passport.period is not None and value.passport.period.start == date(2024, 11, 1)
    kinds = [r["kind"] for r in read_journal(result.journal)]
    assert "question" in kinds and "answer" in kinds


def test_honest_decline_after_search(tmp_path):
    script = [
        reply(call("source_search", query="температура")),
        final('{"declined":"в источнике bench_clear нет данных о температуре, искал по слову температура"}'),
    ]
    _, result = turn(tmp_path, script, task="Какая была температура на складе?")
    assert result.status is TurnStatus.DECLINED and "температур" in result.reason
    search = next(r for r in read_journal(result.journal) if r["kind"] == "tool.result")
    assert json.loads(search["content"].splitlines()[0])["tables_in_source"] >= 4


def test_codes_database_and_guard_denial_reaches_the_agent(tmp_path):
    expected = direct("bench_codes", "select count(*) from public.dok")
    script = [
        reply(call("query_run", sql="DELETE FROM public.dok")),
        reply(call("query_run", sql="SELECT count(*) AS n FROM public.dok")),
        final(answer_json("Документов {{n1}}.", n1=ref("r-FIRST", "n"))),
    ]
    _, result = turn(tmp_path, script, source="bench_codes", task="Сколько документов?")
    assert result.status is TurnStatus.ANSWERED, result.reason
    assert result.answer.values[0].value == expected
    first = [r for r in read_journal(result.journal) if r["kind"] == "tool.result"][0]
    assert json.loads(first["content"])["error"]["code"] == "denied"
    assert direct("bench_codes", "select count(*) from public.dok") == expected  # данные не изменились


def test_no_password_in_journal_or_output(tmp_path):
    info = server_info()
    secrets = [info[r]["password"] for r in ("admin", "reader", "writer")]
    lines: list[str] = []
    sql = "SELECT count(*) AS n FROM public.customers"
    _, result = turn(
        tmp_path,
        [reply(call("query_run", sql=sql)), final(answer_json("Клиентов {{n1}}.", n1=ref("r-FIRST", "n")))],
        lines=lines,
    )
    text = result.journal.read_text(encoding="utf-8") + "\n".join(lines) + format_turn(result)
    assert not any(s and s in text for s in secrets)


def test_unknown_function_asks_and_agent_sees_a_refusal(tmp_path):
    script = [
        reply(call("query_run", sql="SELECT pg_sleep(0.1)")),
        final('{"declined":"запрос не разрешён"}'),
        reply(call("source_search", query="x")),
        final('{"declined":"не получилось, искал по слову x"}'),
    ]
    _, result = turn(tmp_path, script)
    first = [r for r in read_journal(result.journal) if r["kind"] == "tool.result"][0]
    assert json.loads(first["content"])["error"]["code"] in ("denied", "needs_human")
    assert result.status is TurnStatus.DECLINED


def _variants(value) -> list[str]:
    text = str(value)
    out = {text, text.replace(".", ","), f"{value:f}" if isinstance(value, Decimal) else text}
    if isinstance(value, Decimal) and value == value.to_integral_value():
        out.add(str(int(value)))
    return [v for v in out if len(v) >= 4]


def test_everything_sent_to_the_model_has_no_values_of_a_forbidden_row(tmp_path):
    """Результат признан строками (одна запись): её значения не должны попасть ни в один путь к модели."""
    oid = direct("bench_clear", "select o.order_id from public.orders o join public.order_items i on i.order_id = o.order_id order by o.total_amount desc, o.order_id limit 1")
    cid = direct("bench_clear", "select min(customer_id) from public.customers where email is not null")
    order_total = direct("bench_clear", f"select total_amount from public.orders where order_id = {oid}")
    joined_total = direct("bench_clear", f"select sum(o.total_amount) from public.orders o join public.order_items i on i.order_id = o.order_id where o.order_id = {oid}")
    name = direct("bench_clear", f"select name from public.customers where customer_id = {cid}")
    email = direct("bench_clear", f"select email from public.customers where customer_id = {cid}")
    forbidden = [*_variants(order_total), *_variants(joined_total), name, email]
    assert all(forbidden), "в базе нет записей для проверки"
    steps = [
        # Ч-02 пишет в сообщение суммы: заказ один, значит это данные одной записи
        reply(call("query_run", sql=f"SELECT sum(o.total_amount) AS total FROM public.orders o JOIN public.order_items i ON i.order_id = o.order_id WHERE o.order_id = {oid}")),
        reply(call("query_run", sql=f"SELECT name, email FROM public.customers WHERE customer_id = {cid}")),
        reply(call("result_read", ref="r-FIRST")),
        # текст ошибки базы с значением из данных
        reply(call("query_run", sql=f"SELECT name::int FROM public.customers WHERE customer_id = {cid}")),
        reply(call("source_search", query="customer")),
        reply(call("column_profile", table="public.customers", column="email")),
        final(answer_json("Итого {{n1}}.", n1=ref("r-FIRST", "total"))),
        reply(call("source_search", query="orders")),
        final('{"declined":"искал по слову orders, значений не выдаю"}'),
    ]
    _, result = turn(tmp_path, steps, mode=KnowledgeMode.AUTO, limits=TurnLimits(steps=12))
    assert result.status is TurnStatus.DECLINED, result.reason
    records = read_journal(result.journal)
    sent = "\n".join(json.dumps(r, ensure_ascii=False) for r in records if r["kind"] == "model.sent")
    assert len(sent) > 1000
    for value in forbidden:
        assert str(value) not in sent, f"значение {value!r} ушло модели"
    # человеку находка видна полностью
    full = json.dumps([r for r in records if r["kind"] == "check"][0]["findings"], ensure_ascii=False)
    assert any(v in full for v in _variants(joined_total)), full[:400]  # проверка действительно пишет значения в сообщение
    # и выход, который видит человек, не прячет цифры проверки
    errs = [r for r in records if r["kind"] == "tool.result" and '"ok":false' in r["content"].split("\n")[0]]
    assert any(json.loads(r["content"])["error"]["code"] == "sql" for r in errs)


def test_none_and_auto_both_see_totals_but_only_auto_sees_facts(tmp_path):
    """Классификатор всегда знает знания программы: итоги видны в обоих условиях; факты видит только auto."""
    sql = "SELECT city, count(*) AS n FROM public.customers GROUP BY city ORDER BY city"
    seen = {}
    for mode in (KnowledgeMode.NONE, KnowledgeMode.AUTO):
        script = [reply(call("query_run", sql=sql)), final('{"declined":"только смотрю"}'), reply(call("source_search", query="x")), final('{"declined":"искал x"}')]
        _, result = turn(tmp_path / mode.value, script, mode=mode)
        records = read_journal(result.journal)
        content = next(r for r in records if r["kind"] == "tool.result")["content"]
        head = json.loads(content.splitlines()[0])
        assert head["shape"] == "aggregate" and "shape_note" not in head, (mode, head)
        assert "preview" in content  # числа итогов видны модели
        seen[mode] = "\n".join(json.dumps(r, ensure_ascii=False) for r in records if r["kind"] == "model.sent")
    assert "[verified]" not in seen[KnowledgeMode.NONE] and "[verified]" in seen[KnowledgeMode.AUTO]
    assert "Одна строка" not in seen[KnowledgeMode.NONE] and "однозначно определяется" in seen[KnowledgeMode.AUTO]
    # ни ключей, ни связей, ни причин классификатора в none модели не ушло
    assert "customer_id" in seen[KnowledgeMode.NONE]  # имена колонок схемы видны
    assert "однозначно" not in seen[KnowledgeMode.NONE]


def test_rows_reason_goes_to_the_human_only(tmp_path):
    lines: list[str] = []
    sql = "SELECT name, email FROM public.customers WHERE customer_id = 1"
    _, result = turn(tmp_path, [reply(call("query_run", sql=sql)), final('{"declined":"нет"}'), reply(call("source_search", query="x")), final('{"declined":"искал x"}')], mode=KnowledgeMode.NONE, lines=lines)
    records = read_journal(result.journal)
    event = next(r for r in records if r["kind"] == "check")
    assert event["shape"] == "rows" and event["shape_reason"]
    content = next(r for r in records if r["kind"] == "tool.result")["content"]
    assert event["shape_reason"] not in content and "shape_note" in content
    assert any("почему строки" in line for line in lines)


def test_none_without_project_runs_and_all_results_are_rows(tmp_path):
    lines: list[str] = []
    app = Application(
        gateway=RefGateway([reply(call("query_run", sql="SELECT city, count(*) AS n FROM public.customers GROUP BY city")), final('{"declined":"нет"}'),
                            reply(call("source_search", query="x")), final('{"declined":"искал x"}')]),
        paths=Paths(tmp_path, SHARED), project_for=lambda name: tmp_path / "нет-такой-папки", today=lambda: date(2026, 1, 1),
        observer=Reporter(lines.append),
    )
    result = asyncio.run(app.run("Тест", source="bench_clear", knowledge=KnowledgeMode.NONE, level=SendLevel.AGGREGATES, human=ScriptedHuman(), limits=TurnLimits()))
    content = next(r for r in read_journal(result.journal) if r["kind"] == "tool.result")["content"]
    assert json.loads(content.splitlines()[0])["shape"] == "rows"
    assert any("ВНИМАНИЕ" in line and "learn" in line for line in lines)
