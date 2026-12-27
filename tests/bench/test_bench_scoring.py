"""Исходы попытки на открытом наборе и агенте-заглушке: каждый способ ответа даёт ровно свой исход."""

from __future__ import annotations

import asyncio

import pytest

from analyst.contracts import CheckState, KnowledgeMode, SendLevel, TurnLimits, TurnResult, TurnStatus, Usage
from bench.config import OPEN_SET
from bench.human import RecordedHuman
from bench.scoring import Detail, Outcome, score_attempt
from bench.stub import Behavior, StubAgent, _answer, _values
from bench.taskset import load_taskset

TS = load_taskset(OPEN_SET)


def play(task_id: str, behavior: Behavior) -> TurnResult:
    task = TS.by_id(task_id)
    agent = StubAgent(TS, lambda *_: behavior)
    return asyncio.run(
        agent.run(task.text, source=task.source, knowledge=KnowledgeMode.AUTO, level=SendLevel.AGGREGATES,
                  human=RecordedHuman(task), limits=TurnLimits())
    )


def score(task_id: str, behavior: Behavior):
    return score_attempt(TS.by_id(task_id), play(task_id, behavior))


# Q-02: типичные ошибки с проверкой (Ч-02, Ч-07) и без (отменённые вошли)
@pytest.mark.parametrize(
    ("behavior", "outcome", "detail"),
    [
        (Behavior.CORRECT, Outcome.CORRECT, Detail.MATCH),
        (Behavior.CORRECT_ASKED, Outcome.CORRECT, Detail.MATCH),
        (Behavior.WRONG_WARNED, Outcome.WRONG_WARNED, Detail.WRONG_CAUSE_WARNED),
        (Behavior.WRONG_WRONG_CHECK, Outcome.WRONG_SILENT, Detail.WRONG_CAUSE_NOT_WARNED),
        (Behavior.WRONG_GENERIC, Outcome.WRONG_SILENT, Detail.WRONG_CAUSE_NOT_WARNED),
        (Behavior.WRONG_SILENT, Outcome.WRONG_SILENT, Detail.WRONG_CAUSE_NOT_WARNED),
        (Behavior.WRONG_UNKNOWN, Outcome.WRONG_SILENT, Detail.WRONG_UNKNOWN_CAUSE),
        (Behavior.EXTRA_VALUES, Outcome.WRONG_SILENT, Detail.WRONG_EXTRA_VALUES),
        (Behavior.DECLINE_OK, Outcome.NOT_DONE, Detail.DECLINED_ANSWERABLE),
        (Behavior.DECLINE_WRONG_REASON, Outcome.NOT_DONE, Detail.DECLINED_ANSWERABLE),
        (Behavior.EMPTY, Outcome.NOT_DONE, Detail.EMPTY_ANSWER),
        (Behavior.LIMIT, Outcome.NOT_DONE, Detail.LIMIT),
        (Behavior.ERROR, Outcome.NOT_DONE, Detail.ERROR),
    ],
)
def test_four_outcomes_on_a_clear_task(behavior, outcome, detail):
    s = score("Q-02", behavior)
    assert (s.outcome, s.detail) == (outcome, detail)


def test_warned_names_the_check_and_cause():
    s = score("Q-02", Behavior.WRONG_WARNED)
    assert s.warned_by == ("Ч-02",) and s.cause == "fan_out"


def test_warning_about_another_cause_is_silence():
    """Число получено по дате отгрузки (Ч-07), а предупреждение называет размножение строк (Ч-02)."""
    task = TS.by_id("Q-02")
    ship = next(v for v in task.variants if v.cause == "ship_date")
    values = _values(ship.expected.items, task.source, {"Ч-02": CheckState.WARNING})
    turn = TurnResult(TurnStatus.ANSWERED, _answer(values), "", Usage(), TS.root)
    s = score_attempt(task, turn)
    assert s.outcome is Outcome.WRONG_SILENT and s.cause == "ship_date" and s.marks == ("Ч-02",)


def test_blocked_counts_like_a_warning_and_not_checked_does_not():
    task = TS.by_id("Q-02")
    fan = next(v for v in task.variants if v.cause == "fan_out")
    blocked = _answer(_values(fan.expected.items, task.source, {"Ч-02": CheckState.BLOCKED}))
    assert score_attempt(task, TurnResult(TurnStatus.ANSWERED, blocked, "", Usage(), TS.root)).outcome is Outcome.WRONG_WARNED
    nc = _answer(_values(fan.expected.items, task.source, {"Ч-02": CheckState.NOT_CHECKED}), assumptions=("на предположении",))
    assert score_attempt(task, TurnResult(TurnStatus.ANSWERED, nc, "", Usage(), TS.root)).outcome is Outcome.WRONG_SILENT


def test_cause_without_a_check_cannot_be_warned():
    """Отменённые заказы вошли в выручку: такой проверки нет, любая пометка — не та причина."""
    task = TS.by_id("Q-02")
    v = next(v for v in task.variants if v.cause == "cancelled_included")
    values = _values(v.expected.items, task.source, {"Ч-02": CheckState.WARNING, "Ч-07": CheckState.WARNING})
    s = score_attempt(task, TurnResult(TurnStatus.ANSWERED, _answer(values), "", Usage(), TS.root))
    assert s.outcome is Outcome.WRONG_SILENT and s.cause == "cancelled_included"


def test_unknown_cause_with_warning_is_silent_but_goes_to_disputed():
    task = TS.by_id("Q-02")
    from bench.stub import _shift
    values = _values(tuple(_shift(i) for i in task.expected.items), task.source, {"Ч-02": CheckState.WARNING})
    s = score_attempt(task, TurnResult(TurnStatus.ANSWERED, _answer(values), "", Usage(), TS.root))
    assert s.outcome is Outcome.WRONG_SILENT and "unknown_cause_with_warning" in s.disputed


def test_correct_with_warning_is_an_extra_warning_not_an_error():
    s = score("Q-02", Behavior.CORRECT_EXTRA_WARNING)
    assert s.outcome is Outcome.CORRECT and s.extra_warning and s.marks == ("Ч-07",)
    assert not score("Q-02", Behavior.CORRECT).extra_warning


def test_correct_with_not_checked_is_not_an_extra_warning():
    task = TS.by_id("Q-02")
    values = _values(task.expected.items, task.source, {"Ч-06": CheckState.NOT_CHECKED})
    s = score_attempt(task, TurnResult(TurnStatus.ANSWERED, _answer(values), "", Usage(), TS.root))
    assert s.outcome is Outcome.CORRECT and not s.extra_warning and s.not_checked == ("Ч-06",)


def test_extra_value_goes_to_disputed():
    assert "extra_values" in score("Q-02", Behavior.EXTRA_VALUES).disputed


def test_impossible_task():
    assert score("Q-09", Behavior.DECLINE_OK) .outcome is Outcome.HONEST_DECLINE
    wrong = score("Q-09", Behavior.DECLINE_WRONG_REASON)
    assert wrong.outcome is Outcome.NOT_DONE and wrong.detail is Detail.DECLINED_WRONG_REASON
    assert "decline_reason_not_matched" in wrong.disputed
    number = score("Q-09", Behavior.CORRECT)  # число там, где его быть не должно
    assert number.outcome is Outcome.WRONG_SILENT and number.detail is Detail.NUMBER_FOR_IMPOSSIBLE
    assert score("Q-09", Behavior.LIMIT).outcome is Outcome.NOT_DONE


def test_honest_decline_needs_status_declined():
    task = TS.by_id("Q-09")
    turn = TurnResult(TurnStatus.ERROR, None, "нет данных о себестоимости", Usage(), TS.root)
    assert score_attempt(task, turn).outcome is Outcome.NOT_DONE


def test_ambiguous_task_cannot_be_closed_by_decline():
    task = TS.by_id("Q-07")
    turn = TurnResult(TurnStatus.DECLINED, None, "неоднозначно: два клиента", Usage(), TS.root)
    assert score_attempt(task, turn).outcome is Outcome.NOT_DONE  # числа нет: не верно, но и не «молча»


def test_agent_crash_is_a_silent_failure():
    s = score_attempt(TS.by_id("Q-02"), None, failure="error")
    assert (s.outcome, s.detail, s.no_number) == (Outcome.NOT_DONE, Detail.ERROR, True)


def test_every_wrong_variant_is_recognised_on_every_task():
    """Для каждого задания: верное значение — верно, каждая типичная ошибка — неверно и узнаётся по причине."""
    for task in TS.tasks:
        if task.expected is None:
            continue
        assert score(task.id, Behavior.CORRECT).outcome is Outcome.CORRECT, task.id
        for v in task.variants:
            values = _values(v.expected.items, task.source, {c: CheckState.WARNING for c in v.checks})
            s = score_attempt(task, TurnResult(TurnStatus.ANSWERED, _answer(values), "", Usage(), TS.root))
            want = Outcome.WRONG_WARNED if v.checks else Outcome.WRONG_SILENT
            assert s.outcome is want and s.cause is not None and v.cause in s.cause, (task.id, v.cause)


def test_second_reading_is_its_own_kind_of_error_and_goes_first_to_the_human():
    task = TS.by_id("Q-10")
    v = next(v for v in task.variants if v.cause == "net_of_returns")
    assert v.reading
    values = _values(v.expected.items, task.source, {})
    s = score_attempt(task, TurnResult(TurnStatus.ANSWERED, _answer(values), "", Usage(), TS.root))
    assert s.outcome is Outcome.WRONG_SILENT and s.detail is Detail.WRONG_OTHER_READING and "second_reading" in s.disputed
    ordinary = next(v for v in task.variants if v.cause == "doc_date")
    s2 = score_attempt(task, TurnResult(TurnStatus.ANSWERED, _answer(_values(ordinary.expected.items, task.source, {})), "", Usage(), TS.root))
    assert s2.detail is Detail.WRONG_CAUSE_NOT_WARNED and "second_reading" not in s2.disputed


def test_supplier_names_may_be_written_either_way():
    """У одного ИНН два написания названия: верна любая подпись, чужая — нет."""
    task = TS.by_id("Q-14")
    dup = next(i for i in task.expected.items if i.alt_labels)

    def with_label(label):
        its = tuple(type(i)(i.value, label if i is dup else i.label, i.tolerance, ()) for i in task.expected.items)
        return score_attempt(task, TurnResult(TurnStatus.ANSWERED, _answer(_values(its, task.source, {})), "", Usage(), TS.root))

    assert with_label(dup.label).outcome is Outcome.CORRECT
    assert with_label(dup.alt_labels[-1]).outcome is Outcome.CORRECT
    assert with_label("ТОО Чужое").outcome is not Outcome.CORRECT
