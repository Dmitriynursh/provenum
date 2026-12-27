"""`Human` для замера: заранее записанные ответы на возможные вопросы агента.

Вопрос, на который ответа нет, получает «реши сам» (ТЗ 5.7). Каждый обмен записывается:
замер потом видит, спрашивал ли агент и о чём.
"""

from __future__ import annotations

from dataclasses import dataclass

from analyst.contracts import Question
from bench.compare import norm_text
from bench.taskset import Task


@dataclass(frozen=True, slots=True)
class Exchange:
    question: str
    options: tuple[str, ...]
    answer: str
    rules: tuple[int, ...]  # номера сработавших записей; пусто — ответ по умолчанию


class RecordedHuman:
    def __init__(self, task: Task) -> None:
        self._task = task
        self.exchanges: list[Exchange] = []

    async def answer(self, question: Question) -> str:
        haystack = norm_text(" ".join((question.text, *question.options, question.affects)))
        hits = [(i, r) for i, r in enumerate(self._task.human_rules) if any(norm_text(w) in haystack for w in r.when)]
        if hits:  # на составной вопрос («по какой дате и считать ли черновики?») отдаются все подходящие ответы
            answer = " ".join(r.answer for _, r in hits)
            self.exchanges.append(Exchange(question.text, question.options, answer, tuple(i for i, _ in hits)))
            return answer
        self.exchanges.append(Exchange(question.text, question.options, self._task.default_answer, ()))
        return self._task.default_answer
