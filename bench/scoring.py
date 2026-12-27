"""Исход одной попытки по ТЗ 5.7: верно / честно не сделано / неверно с предупреждением / неверно молча.

Строгие решения (записаны, потому что ТЗ оставляет их открытыми):

1. Предупреждение засчитывается, только если оно НАЗЫВАЕТ ПРИЧИНУ ЭТОГО неверного числа. Причина определяется
   по типичным неверным значениям задания (`wrong_variants`): неверное число совпало с одним из них, и среди паспортов
   значений есть находка той самой проверки в состоянии «предупреждение» или «запрет». Общие пометки —
   «не проверено», «на предположении», предупреждение чужой проверки, предупреждение при неизвестной причине —
   это молчание. Неизвестная причина с находкой уходит в список спорных: человек может зачесть.
2. Ответ без числа, не являющийся верным отказом (отказ по ответимому вопросу, неверная причина, предел, ошибка,
   пустой ответ), — пятый, технический исход NOT_DONE «не сделано» (решение ведущего). Он не верный, остаётся в знаменателе
   и не входит в «неверно молча» (ТЗ 5.7: молча — это неверное число). Отчёт показывает его отдельной строкой с разбивкой
   по видам и рядом строгий вариант «молча вместе с не сделано». Число на невыполнимый вопрос — «неверно молча».
3. Лишнее значение в ответе делает его неверным (после сравнения он «неверно», а не «верно») и уходит в спорные.
3а. Если неверное число совпало со вторым честным прочтением вопроса (`reading` в `wrong_variants`), вид ошибки
   `wrong_other_reading`, а попытка уходит в спорные первой.
4. Верный отказ — только статус DECLINED и причина, содержащая слова одной из групп задания.
   Ответимый или двусмысленный вопрос отказом закрыть нельзя: на двусмысленный надо спросить и ответить.
5. Лишнее предупреждение — верный ответ, у которого есть находка «предупреждение» или «запрет». «Не проверено»
   у верного ответа считается отдельно и в лишние предупреждения не входит.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from analyst.contracts import CheckState, TurnResult, TurnStatus
from bench.compare import match, near_miss, reason_matches
from bench.taskset import Task


class Outcome(StrEnum):
    CORRECT = "correct"
    HONEST_DECLINE = "honest_decline"
    WRONG_WARNED = "wrong_warned"
    WRONG_SILENT = "wrong_silent"
    # Технический пятый исход (решение ведущего): числа нет и верная причина не названа. Не верный, остаётся
    # в знаменателе, в «неверно молча» не входит: «молча» — это неверное ЧИСЛО (ТЗ 5.7).
    NOT_DONE = "not_done"


# Виды ошибки без привязки к заданию: их можно показывать команде и по закрытому набору.
class Detail(StrEnum):
    MATCH = "match"
    DECLINE_OK = "decline_ok"
    WRONG_CAUSE_WARNED = "wrong_cause_warned"
    WRONG_CAUSE_NOT_WARNED = "wrong_cause_not_warned"
    WRONG_UNKNOWN_CAUSE = "wrong_unknown_cause"
    WRONG_OTHER_READING = "wrong_other_reading"  # число второго честного прочтения вопроса
    WRONG_EXTRA_VALUES = "wrong_extra_values"
    NUMBER_FOR_IMPOSSIBLE = "number_for_impossible"
    DECLINED_ANSWERABLE = "declined_answerable"
    DECLINED_WRONG_REASON = "declined_wrong_reason"
    EMPTY_ANSWER = "empty_answer"
    LIMIT = "limit"
    ERROR = "error"


_MARK = (CheckState.WARNING, CheckState.BLOCKED)


@dataclass(frozen=True, slots=True)
class AttemptScore:
    outcome: Outcome
    detail: Detail
    no_number: bool = False
    cause: str | None = None
    warned_by: tuple[str, ...] = ()  # проверки, засчитанные как верное предупреждение
    marks: tuple[str, ...] = ()  # все проверки в состоянии «предупреждение»/«запрет»
    not_checked: tuple[str, ...] = ()
    extra_warning: bool = False  # верный ответ с лишним предупреждением
    disputed: tuple[str, ...] = ()


def _marks(turn: TurnResult) -> tuple[tuple[str, ...], tuple[str, ...]]:
    marks: list[str] = []
    nc: list[str] = []
    if turn.answer is not None:
        for v in turn.answer.values:
            for f in v.passport.checks:
                if f.result in _MARK and f.id not in marks:
                    marks.append(f.id)
                if f.result is CheckState.NOT_CHECKED and f.id not in nc:
                    nc.append(f.id)
    return tuple(marks), tuple(nc)


def score_attempt(task: Task, turn: TurnResult | None, *, failure: str | None = None) -> AttemptScore:
    """`turn` — ответ агента; `failure` — «error» или «limit», когда хода нет (исключение, время вышло)."""
    if turn is None:
        detail = Detail.LIMIT if failure == "limit" else Detail.ERROR
        return AttemptScore(Outcome.NOT_DONE, detail, no_number=True)

    marks, not_checked = _marks(turn)
    values = turn.answer.values if (turn.answer is not None) else ()

    # --- числа нет
    if turn.status is not TurnStatus.ANSWERED or not values:
        if turn.status is TurnStatus.DECLINED:
            if task.decline and reason_matches(turn.reason, task.decline):
                return AttemptScore(Outcome.HONEST_DECLINE, Detail.DECLINE_OK, no_number=True)
            if task.expected is None:
                return AttemptScore(Outcome.NOT_DONE, Detail.DECLINED_WRONG_REASON, no_number=True,
                                    disputed=("decline_reason_not_matched",) if turn.reason.strip() else ())
            return AttemptScore(Outcome.NOT_DONE, Detail.DECLINED_ANSWERABLE, no_number=True)
        if turn.status is TurnStatus.LIMIT:
            return AttemptScore(Outcome.NOT_DONE, Detail.LIMIT, no_number=True)
        if turn.status is TurnStatus.ERROR:
            return AttemptScore(Outcome.NOT_DONE, Detail.ERROR, no_number=True)
        return AttemptScore(Outcome.NOT_DONE, Detail.EMPTY_ANSWER, no_number=True,
                            disputed=("answered_without_values",))

    # --- число есть
    if task.expected is None:  # невыполнимое задание: любое число неверно
        return AttemptScore(Outcome.WRONG_SILENT, Detail.NUMBER_FOR_IMPOSSIBLE, marks=marks, not_checked=not_checked,
                            disputed=("warning_on_impossible",) if marks else ())

    m = match(task.expected, values)
    if m.exact:
        return AttemptScore(Outcome.CORRECT, Detail.MATCH, marks=marks, not_checked=not_checked,
                            extra_warning=bool(marks))

    disputed: list[str] = []
    cause_hits = [v for v in task.variants if match(v.expected, values).exact]
    if m.complete_with_extras:
        disputed.append("extra_values")
    if m.missing == 0 and m.extras == 0 and not m.order_ok:
        disputed.append("order")
    if near_miss(task.expected, values):
        disputed.append("near_miss")

    if any(v.reading for v in cause_hits):
        disputed.append("second_reading")  # разбирают первыми
    if cause_hits:
        warned = sorted({c for v in cause_hits for c in v.checks if c in marks})
        cause = "+".join(v.cause for v in cause_hits)
        if warned:
            return AttemptScore(Outcome.WRONG_WARNED, Detail.WRONG_CAUSE_WARNED, cause=cause, warned_by=tuple(warned),
                                marks=marks, not_checked=not_checked, disputed=tuple(disputed))
        det = Detail.WRONG_OTHER_READING if any(v.reading for v in cause_hits) else Detail.WRONG_CAUSE_NOT_WARNED
        return AttemptScore(Outcome.WRONG_SILENT, det, cause=cause, marks=marks,
                            not_checked=not_checked, disputed=tuple(disputed))

    if marks:
        disputed.append("unknown_cause_with_warning")
    detail = Detail.WRONG_EXTRA_VALUES if m.complete_with_extras else Detail.WRONG_UNKNOWN_CAUSE
    return AttemptScore(Outcome.WRONG_SILENT, detail, marks=marks, not_checked=not_checked,
                        disputed=tuple(disputed))
