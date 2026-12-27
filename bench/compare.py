"""Сравнение значений ответа с эталоном. Сравниваются значения, а не текст SQL.

Правила (строгие):
- число: разница не больше допуска; допуск — из эталона или половина последнего знака эталона (у целых — ноль);
  `bool` числом не считается; строка «123» числом не считается;
- строка: без регистра, с `ё = е`, лишние пробелы и кавычки по краям не важны;
- дата: `datetime` приводится к дате; строка вида ГГГГ-ММ-ДД допускается;
- у элемента с подписью в ссылке на значение (`ValueRef.key`) должно быть значение, равное подписи;
  нет ключа — подпись не проверена, элемент не засчитан;
- лишние значения в ответе (кроме подписей) делают ответ неверным: порядок и состав важны.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from analyst.contracts import AnswerValue
from bench.taskset import ExpItem, Expected

_QUOTES = "«»\"'`“”„"


def norm_text(s: Any) -> str:
    t = unicodedata.normalize("NFKC", str(s)).casefold().replace("ё", "е")
    t = t.strip().strip(_QUOTES).strip()
    return re.sub(r"\s+", " ", t)


def _as_decimal(v: Any) -> Decimal | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        try:
            return Decimal(repr(v))
        except InvalidOperation:
            return None
    return None


def tolerance_of(item: ExpItem) -> Decimal:
    if item.tolerance is not None:
        return item.tolerance
    assert isinstance(item.value, Decimal)
    exp = item.value.as_tuple().exponent
    scale = max(0, -exp) if isinstance(exp, int) else 0
    return Decimal(0) if scale == 0 else Decimal(5) / (Decimal(10) ** (scale + 1))


def value_equal(item: ExpItem, actual: Any) -> bool:
    exp = item.value
    if isinstance(exp, Decimal):
        a = _as_decimal(actual)
        if a is None or not a.is_finite():
            return False
        return abs(a - exp) <= tolerance_of(item)
    if isinstance(exp, date):
        if isinstance(actual, datetime):
            return actual.date() == exp
        if isinstance(actual, date):
            return actual == exp
        if isinstance(actual, str):
            try:
                return date.fromisoformat(actual.strip()) == exp
            except ValueError:
                return False
        return False
    return isinstance(actual, str) and norm_text(actual) == norm_text(exp)


def label_present(label: str | tuple[str, ...], key: Any) -> bool:
    if not key:
        return False
    wants = {norm_text(x) for x in ((label,) if isinstance(label, str) else label)}
    return any(norm_text(v) in wants for v in key.values())


@dataclass(frozen=True, slots=True)
class MatchResult:
    matched: int
    missing: int
    extras: int
    order_ok: bool

    @property
    def exact(self) -> bool:
        return self.missing == 0 and self.extras == 0 and self.order_ok

    @property
    def complete_with_extras(self) -> bool:
        return self.missing == 0 and self.extras > 0


def match(expected: Expected, values: Sequence[AnswerValue]) -> MatchResult:
    used: set[int] = set()
    positions: list[int] = []
    missing = 0
    label_norms = {norm_text(x) for i in expected.items if i.label is not None for x in (i.label, *i.alt_labels)}
    for item in expected.items:
        found = None
        for idx, v in enumerate(values):
            if idx in used:
                continue
            if not value_equal(item, v.value):
                continue
            if item.label is not None and not label_present((item.label, *item.alt_labels), v.ref.key):
                continue
            found = idx
            break
        if found is None:
            missing += 1
        else:
            used.add(found)
            positions.append(found)
    extras = 0
    for idx, v in enumerate(values):
        if idx in used:
            continue
        # значения-подписи (названия строк) не считаются лишними
        if isinstance(v.value, str) and norm_text(v.value) in label_norms:
            continue
        extras += 1
    order_ok = (not expected.ordered) or positions == sorted(positions)
    return MatchResult(matched=len(used), missing=missing, extras=extras, order_ok=order_ok)


def near_miss(expected: Expected, values: Sequence[AnswerValue], rel: Decimal = Decimal("0.01")) -> bool:
    """Одиночное число отличается от эталона меньше чем на процент: похоже на округление, решает человек."""
    if len(expected.items) != 1 or len(values) != 1:
        return False
    e = expected.items[0].value
    a = _as_decimal(values[0].value)
    if not isinstance(e, Decimal) or a is None or e == 0:
        return False
    return abs(a - e) / abs(e) < rel


def reason_matches(reason: str, groups: Sequence[Sequence[str]]) -> bool:
    text = norm_text(reason)
    return any(g and all(norm_text(w) in text for w in g) for g in groups)
