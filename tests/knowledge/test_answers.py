"""Ответы на вопросы программы: каждый вариант меняет знание, ответ переживает повторное изучение, проверки это видят."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from analyst.contracts import Author, CheckRequest, CheckState, FactStatus, KnowledgeMode, Query
from analyst.knowledge import KnowledgeStore, learn_project

import sys  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from decisions_check import check_decisions  # noqa: E402

pytestmark = pytest.mark.anyio


@pytest.fixture
async def project(executor, tmp_path):
    p = tmp_path / "proj"
    await learn_project(executor, "s", p)
    return p


def snapshot(project, lang="ru"):
    st = KnowledgeStore(project, KnowledgeMode.CONFIRMED, lang=lang)
    return {f.id: (f.status.value, json.dumps(f.data, sort_keys=True, default=str), f.text) for f in st.facts()}


def by_kind(st, kind):
    return [q for q in st.questions() if q.kind == kind]


async def test_question_ids_come_from_kind_and_subject_not_from_text(project) -> None:
    ru = KnowledgeStore(project, KnowledgeMode.CONFIRMED, lang="ru").questions()
    en = KnowledgeStore(project, KnowledgeMode.CONFIRMED, lang="en").questions()
    assert [q.id for q in ru] == [q.id for q in en] and all(q.kind and q.subject for q in ru)
    assert ru[0].question.text != en[0].question.text
    for q in ru:
        assert len(q.option_ids) == len(q.question.options) == len(set(q.option_ids)) and q.option_ids[-1] == "other"


async def test_every_option_changes_knowledge_and_other_does_not(project, tmp_path) -> None:
    st = KnowledgeStore(project, KnowledgeMode.CONFIRMED)
    base = snapshot(project)
    qs = st.questions()
    assert qs
    for q in qs:
        for oid in q.option_ids:
            work = tmp_path / f"w_{q.id}_{oid.replace(':', '_')}"
            shutil.copytree(project, work)
            s2 = KnowledgeStore(work, KnowledgeMode.CONFIRMED)
            if oid == "other":
                s2.answer(q.id, "other", "для агента: смотри лист «итого»")
                assert snapshot(work) == base  # на знания не влияет
                assert s2.notes() and s2.notes()[0]["text"].startswith("для агента")
                assert "на проверки не влияет" in q.question.options[-1]
                continue
            s2.answer(q.id, oid)
            assert snapshot(work) != base, (q.kind, oid)


async def test_other_needs_text_and_unknown_option_is_refused(project) -> None:
    st = KnowledgeStore(project, KnowledgeMode.CONFIRMED)
    q = st.questions()[0]
    with pytest.raises(ValueError):
        st.answer(q.id, "other", "  ")
    with pytest.raises(ValueError):
        st.answer(q.id, "no-such-option")
    with pytest.raises(ValueError):
        st.answer("q-00000000", "other", "x")


async def test_answer_replaced_cancelled_and_survives_relearning(project, executor) -> None:
    st = KnowledgeStore(project, KnowledgeMode.CONFIRMED)
    (q,) = by_kind(st, "main_date")
    cols = [o for o in q.option_ids if o.startswith("date:")]
    assert len(cols) >= 2
    first, second = cols[0], cols[1]

    def main_dates():
        s = KnowledgeStore(project, KnowledgeMode.CONFIRMED)
        return {
            str(f.data["column"]): f.status
            for f in s.facts(q.table)
            if f.kind.value == "date" and f.data.get("role") == "main"
        }

    st.answer(q.id, first)
    assert main_dates() == {first.split(":", 1)[1]: FactStatus.CONFIRMED}
    st.answer(q.id, second)  # повторный ответ заменяет прежний
    assert main_dates() == {second.split(":", 1)[1]: FactStatus.CONFIRMED}
    assert not by_kind(KnowledgeStore(project, KnowledgeMode.CONFIRMED), "main_date")  # отвеченный вопрос не повторяется
    await learn_project(executor, "s", project)  # повторное изучение
    assert main_dates() == {second.split(":", 1)[1]: FactStatus.CONFIRMED}
    assert KnowledgeStore(project, KnowledgeMode.CONFIRMED).unanswer(q.id)
    assert by_kind(KnowledgeStore(project, KnowledgeMode.CONFIRMED), "main_date")
    assert main_dates().get(second.split(":", 1)[1]) is not FactStatus.CONFIRMED


async def test_answer_goes_stale_and_the_question_comes_back_with_the_previous_answer(project) -> None:
    st = KnowledgeStore(project, KnowledgeMode.CONFIRMED)
    (q,) = by_kind(st, "main_date")
    st.answer(q.id, next(o for o in q.option_ids if o.startswith("date:")))
    # таблица изменилась: отпечаток записан в ответе, поэтому подставим другой отпечаток прямо в файле знаний
    auto = project / "knowledge" / "auto" / f"{q.table}.json"
    d = json.loads(auto.read_text(encoding="utf8"))
    d["fingerprint"] = "sha256:changed"
    auto.write_text(json.dumps(d, ensure_ascii=False), encoding="utf8")
    again = by_kind(KnowledgeStore(project, KnowledgeMode.CONFIRMED), "main_date")
    assert again and again[0].why.startswith("В прошлый раз вы ответили")
    assert "Last time you answered" in by_kind(KnowledgeStore(project, KnowledgeMode.CONFIRMED, lang="en"), "main_date")[0].why
    stale = [f for f in KnowledgeStore(project, KnowledgeMode.CONFIRMED).facts(q.table) if f.status is FactStatus.STALE]
    assert stale


async def test_checks_see_the_answer_main_date_and_stock(project) -> None:
    from analyst.checks import SqlChecker
    from analyst.guard import SqlGuard

    checker = SqlChecker(SqlGuard())

    async def finding(sql, check):
        f = await checker.check(CheckRequest(Query(sql, "s", Author.AGENT), KnowledgeStore(project, KnowledgeMode.CONFIRMED)))
        return {x.id: x.result for x in f}[check]

    sql = "select count(*) from public.t_orders o where o.created >= {{period.start}}"
    st = KnowledgeStore(project, KnowledgeMode.CONFIRMED)
    (q,) = by_kind(st, "main_date")
    assert await finding(sql, "Ч-07") is CheckState.NOT_CHECKED  # до ответа: главная дата — предположение, не «чисто»
    st.answer(q.id, "date:created")
    assert await finding(sql, "Ч-07") is CheckState.CLEAN  # человек подтвердил эту дату
    st.answer(q.id, next(o for o in q.option_ids if o.startswith("date:") and o != "date:created"))
    assert await finding(sql, "Ч-07") is CheckState.WARNING  # назвал другую: запрос идёт по неглавной

    sql2 = "select sum(s.onhand) from public.t_stock s"
    qs = [x for x in KnowledgeStore(project, KnowledgeMode.CONFIRMED).questions() if x.kind == "stock_or_flow"]
    assert qs
    before = await finding(sql2, "Ч-09")
    st.answer(qs[0].id, "flow")
    assert await finding(sql2, "Ч-09") is CheckState.CLEAN and before is not CheckState.CLEAN  # «обороты»: складывать можно
    st.answer(qs[0].id, "stock")
    assert await finding(sql2, "Ч-09") in (CheckState.BLOCKED, CheckState.WARNING)  # «остаток»: по датам складывать нельзя


async def test_every_answer_names_the_decision_in_ru_and_en_and_cancel_restores(project, tmp_path) -> None:
    seen = check_decisions(project, tmp_path)
    assert {"main_date", "stock_or_flow"} <= seen


async def test_other_answer_is_the_persons_words_and_leaves_facts_assumed(project) -> None:
    st = KnowledgeStore(project, KnowledgeMode.CONFIRMED)
    base = snapshot(project)
    q = st.questions()[0]
    st.answer(q.id, "other", "лист «итого» не считать")
    assert snapshot(project) == base  # факт остаётся предположением
    assert q.id not in {x.id for x in KnowledgeStore(project, KnowledgeMode.CONFIRMED).questions()}  # вопрос закрыт
    brief = KnowledgeStore(project, KnowledgeMode.CONFIRMED).brief()
    assert "слова человека: «лист «итого» не считать»" in brief
    assert 'words of a person: "лист' in KnowledgeStore(project, KnowledgeMode.CONFIRMED, lang="en").brief()
