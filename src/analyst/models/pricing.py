"""Цены за токены и подсчёт денег. Нет цены — явная ошибка настройки, не ноль."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from analyst.models.base import ModelConfigError

DEFAULT_PRICES = Path(__file__).with_name("prices.toml")
_MILLION = Decimal(1_000_000)
_FIELDS = ("input", "cache_read", "cache_write", "output")


@dataclass(frozen=True)
class Price:
    input: Decimal
    cache_read: Decimal
    cache_write: Decimal
    output: Decimal
    source: str = ""
    as_of: str = ""
    long_over: int = 0  # запрос длиннее этого числа токенов (весь вход вместе с кешем) целиком считается по ценам `long`
    long: Price | None = None

    def cost(self, *, uncached: int, cache_read: int, cache_write: int, output: int) -> Decimal:
        if self.long is not None and uncached + cache_read + cache_write > self.long_over:
            return self.long.cost(uncached=uncached, cache_read=cache_read, cache_write=cache_write, output=output)
        return (
            self.input * uncached
            + self.cache_read * cache_read
            + self.cache_write * cache_write
            + self.output * output
        ) / _MILLION


def _values(name: str, row: dict[str, Any]) -> dict[str, Decimal]:
    missing = [f for f in _FIELDS if f not in row]
    if missing:
        raise ModelConfigError(f"в ценах {name} нет полей: {', '.join(missing)}")
    try:
        values = {f: Decimal(str(row[f])) for f in _FIELDS}
    except InvalidOperation:
        raise ModelConfigError(f"в ценах {name} не число") from None
    if any(v < 0 for v in values.values()):
        raise ModelConfigError(f"в ценах {name} есть отрицательная цена")
    return values


class PriceTable:
    def __init__(self, prices: dict[str, Price]) -> None:
        self._prices = prices

    @classmethod
    def load(cls, path: Path = DEFAULT_PRICES) -> PriceTable:
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ModelConfigError(f"файл цен {path} не прочитан: {type(exc).__name__}") from None
        out: dict[str, Price] = {}
        for name, row in raw.get("models", {}).items():
            extra: dict[str, Any] = {}
            if long := row.get("long"):
                if not isinstance(long.get("over"), int) or long["over"] <= 0:
                    raise ModelConfigError(f"в ценах {name} нет порога длины (long.over)")
                extra = {"long_over": long["over"], "long": Price(**_values(f"{name}, long", long))}
            out[name] = Price(**_values(name, row), source=str(row.get("source", "")), as_of=str(row.get("as_of", "")), **extra)
        return cls(out)

    def price_for(self, provider: str, model: str) -> Price:
        price = self._prices.get(f"{provider}/{model}")
        if price is None:
            raise ModelConfigError(
                f'нет цены для {provider}/{model}: добавьте раздел [models."{provider}/{model}"] в prices.toml '
                "(для своего сервера цену 0 пишет человек)",
                code="no_price",
            )
        return price
