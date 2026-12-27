"""Цены за токены и подсчёт денег. Нет цены — явная ошибка настройки, не ноль."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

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

    def cost(self, *, uncached: int, cache_read: int, cache_write: int, output: int) -> Decimal:
        return (
            self.input * uncached
            + self.cache_read * cache_read
            + self.cache_write * cache_write
            + self.output * output
        ) / _MILLION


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
            missing = [f for f in _FIELDS if f not in row]
            if missing:
                raise ModelConfigError(f"в ценах {name} нет полей: {', '.join(missing)}")
            try:
                values = {f: Decimal(str(row[f])) for f in _FIELDS}
            except InvalidOperation:
                raise ModelConfigError(f"в ценах {name} не число") from None
            if any(v < 0 for v in values.values()):
                raise ModelConfigError(f"в ценах {name} есть отрицательная цена")
            out[name] = Price(**values, source=str(row.get("source", "")), as_of=str(row.get("as_of", "")))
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
