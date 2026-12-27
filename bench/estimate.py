"""Оценка цены прогона до запуска: ожидаемая, верхняя по 90-му процентилю пилота и жёсткий потолок от предела хода."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from analyst.contracts import TurnLimits


@dataclass(frozen=True, slots=True)
class Estimate:
    runs: int
    expected: Decimal
    upper_p90: Decimal
    hard_cap: Decimal  # число прогонов x предел денег на ход: больше код не даст потратить
    pilot_runs: int


def estimate_cost(
    tasks: int,
    pilot_money: list[Decimal],
    *,
    conditions: int = 3,
    attempts: int = 3,
    limits: TurnLimits = TurnLimits(),
) -> Estimate:
    runs = tasks * conditions * attempts
    if not pilot_money:
        raise ValueError("нужен хотя бы один пилотный прогон: оценить цену не с чего")
    xs = sorted(pilot_money)
    mean = sum(xs, Decimal(0)) / len(xs)
    p90 = xs[min(len(xs) - 1, int(len(xs) * 0.9))]
    return Estimate(runs=runs, expected=mean * runs, upper_p90=p90 * runs, hard_cap=limits.money * runs, pilot_runs=len(xs))


def estimate_by_condition(
    tasks: int,
    pilot: list[dict],
    *,
    attempts_per_task: int = 3,
    limits: TurnLimits = TurnLimits(),
) -> dict:
    """Цена полного прогона по пробному: средняя цена попытки считается по каждому условию отдельно."""
    from collections import defaultdict

    by: dict[str, list[dict]] = defaultdict(list)
    for r in pilot:
        by[r["condition"]].append(r)
    if not by:
        raise ValueError("в пробном прогоне нет ни одной попытки")
    out: dict[str, dict] = {}
    expected = upper = Decimal(0)
    for c, rows in by.items():
        xs = sorted(Decimal(r["usage"]["money"]) for r in rows)
        mean = sum(xs, Decimal(0)) / len(xs)
        p90 = xs[min(len(xs) - 1, int(len(xs) * 0.9))]
        inp = sum(r["usage"]["input_tokens"] for r in rows)
        out[c] = {"n": len(rows), "mean": mean, "p90": p90,
                  "steps": sum(r["usage"]["steps"] for r in rows) / len(rows),
                  "cache_share": (sum(r["usage"]["cached_tokens"] for r in rows) / inp) if inp else 0.0}
        expected += mean * tasks * attempts_per_task
        upper += p90 * tasks * attempts_per_task
    runs = tasks * attempts_per_task * len(by)
    return {"by_condition": out, "expected": expected, "upper_p90": upper, "hard_cap": limits.money * runs,
            "runs": runs, "pilot_runs": len(pilot)}
