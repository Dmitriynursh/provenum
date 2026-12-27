"""Правило решения. Записывается в манифест прогона ДО первого запуска и после него не меняется (ТЗ 5.7, 5.8).

Пороги этапа 0 взяты из ТЗ 5.8 и плана этапа 0. Решение принимается по автоматическим знаниям на закрытом наборе
из 60 вопросов; на открытом наборе число — ориентир, а не решение.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

RULE: dict[str, Any] = {
    "version": 1,
    "primary_condition": "auto",
    "go": {"correct_min": 0.75, "silent_max": 0.05},
    "stop": {"correct_below": 0.60, "silent_above": 0.10},
    "boundary_points": 5,  # ближе 5 пунктов к любому порогу — «у самой границы»
    "decision_questions": 60,
    "text": (
        "верно >= 75% и неверно молча <= 5% — дальше как задумано; "
        "верно < 60% или неверно молча > 10% — стоп; между — дальше только с обязательным подтверждением знаний; "
        "у самой границы (5 пунктов) — ещё 60 вопросов, а не спор."
    ),
}


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: str  # go | conditional | stop
    near_boundary: bool
    text: str


def decide(correct: float, silent: float, rule: dict[str, Any] = RULE) -> Decision:
    go, stop = rule["go"], rule["stop"]
    if correct >= go["correct_min"] and silent <= go["silent_max"]:
        verdict, text = "go", "дальше как задумано"
    elif correct < stop["correct_below"] or silent > stop["silent_above"]:
        verdict, text = "stop", "стоп: «Проверь мой запрос» без агента или закрыть"
    else:
        verdict, text = "conditional", "дальше только с обязательным подтверждением знаний"
    band = rule["boundary_points"] / 100
    edges = (go["correct_min"], stop["correct_below"], go["silent_max"], stop["silent_above"])
    near = any(abs(x - e) <= band for x, e in ((correct, edges[0]), (correct, edges[1]), (silent, edges[2]), (silent, edges[3])))
    return Decision(verdict, near, text + ("; у самой границы — нужны ещё 60 вопросов" if near else ""))
