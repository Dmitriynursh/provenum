"""Каталог текстов для человека: ключ + параметры, слова подставляются при показе по языку.

    from analyst.text import M, render, plural
    m = M("rows_count", n=24)       # str на языке по умолчанию (ru); хранит .key и .params
    render("rows_count", "en", n=1)  # "1 row"
    m.to_json() / from_json(d)       # {"key": ..., "params": {...}} — это и хранят знания и вопросы

Шаблон: ``{name}`` — значение; ``{name:num}`` — число по правилам языка (2,5 / 2.5, без «.0»);
``{name:форма1|форма2|форма3}`` — число и слово в нужной форме (ru: один/несколько/много, en: one/other).
Значение параметра может быть вложенным ``M(...)`` — оно показывается на том же языке.
Каталог: ``ru.py``, ``en.py``; тест проверяет, что у каждого ключа есть оба языка с одними параметрами.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from analyst.text.en import CATALOG as EN
from analyst.text.ru import CATALOG as RU

LANGS = ("ru", "en")
DEFAULT = "ru"
CATALOGS: dict[str, dict[str, str]] = {"ru": RU, "en": EN}
_PH = re.compile(r"\{(\w+)(?::([^}]*))?\}")


def plural_index(lang: str, n: float) -> int:
    """Номер формы слова: ru — 0 (1, 21), 1 (2–4, 22), 2 (5–20, дробные); en — 0 (ровно 1), 1 (остальное)."""
    if lang == "ru":
        if n != int(n):
            return 1
        i = int(abs(n))
        if i % 10 == 1 and i % 100 != 11:
            return 0
        if 2 <= i % 10 <= 4 and not 12 <= i % 100 <= 14:
            return 1
        return 2
    return 0 if n == 1 else 1


def num(lang: str, x: float) -> str:
    """Число для человека: 24, 2,5 (en: 2.5); «.0» не пишем, от десяти — целое."""
    if x != int(x) and abs(x) < 10:
        s = f"{x:.1f}".rstrip("0").rstrip(".")
    else:
        s = str(round(x))
    return s.replace(".", ",") if lang == "ru" else s


def pct(lang: str, x: float) -> str:
    """Доля в процентах без лишних нулей: 12, 99,6; «100» только если ровно 100, «0» — только если ровно 0."""
    if x >= 100:
        s = "100"
    elif x <= 0:
        s = "0"
    elif x >= 10:
        s = str(min(round(x), 99)) if x > 99.5 else str(round(x))
    else:
        s = f"{x:.1f}".rstrip("0").rstrip(".")
        if s == "0":
            s = "0.1"
    return s.replace(".", ",") if lang == "ru" else s


def dec(lang: str, x: Any) -> str:
    """Точная десятичная дробь без float: 6696.50 -> «6 696,50» (ru) и «6,696.50» (en); целое без дробной части."""
    from decimal import Decimal

    d = Decimal(str(x))
    text = f"{d:,.2f}" if d != d.to_integral_value() else f"{d:,.0f}"
    if lang == "ru":
        return text.replace(",", " ").replace(".", ",")
    return text


def plural(lang: str, n: float, forms: str) -> str:
    parts = forms.split("|")
    i = plural_index(lang, n)
    word = parts[min(i, len(parts) - 1)]
    return f"{num(lang, n)} {word}"


class M(str):
    """Готовая строка (на языке по умолчанию) вместе с ключом и параметрами для показа на другом языке."""

    key: str
    params: Mapping[str, Any]

    def __new__(cls, key: str, **params: Any) -> M:
        obj = super().__new__(cls, render(key, DEFAULT, params))
        obj.key = key
        obj.params = params
        return obj

    def render(self, lang: str = DEFAULT) -> str:
        return render(self.key, lang, self.params)

    def to_json(self) -> dict[str, Any]:
        return {"key": self.key, "params": {k: _plain(v) for k, v in self.params.items()}}


def _plain(v: Any) -> Any:
    if isinstance(v, M):
        return v.to_json()
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


UNIT_WORDS = {
    "грамм": "gram", "м³": "m³", "м²": "m²", "миллилитр": "milliliter", "сантиметр": "centimeter", "миллиметр": "millimeter", "метр": "meter", "тонна": "ton",
    "литр": "liter", "час": "hour", "минута": "minute", "секунда": "second", "день": "day", "процент": "percent", "градус": "degree", "кг": "kg",
    "километр": "kilometer", "штука": "piece", "рубль": "ruble", "тенге": "tenge",
}


_TIDY = (
    (re.compile(r"(?:«\s*»|“\s*”|(?:(?<=\s)|^)\(\s*\)|(?:(?<=\s)|^)\[\s*\])"), ""),  # пустые кавычки и скобки от пустых параметров
    (re.compile(r"\s+([,.;:!?)])"), r"\1"),  # пробел перед знаком
    (re.compile(r"\(\s+"), "("),
    (re.compile(r",\s*([.;:!?])"), r"\1"),  # «,.»
    (re.compile(r"(?<![.…])\.[ ]*\.(?![.…])"), "."),  # «..», «. .» (многоточие из трёх точек не трогаем)
    (re.compile(r"([,;])\s*\1+"), r"\1"),
    (re.compile(r"\s{2,}"), " "),
)


def tidy(text: str) -> str:
    """Подстановка параметров не оставляет «..», «. .», «,.», пустых кавычек и скобок и пробела перед знаком."""
    for pat, repl in _TIDY:
        text = pat.sub(repl, text)
    return text.strip()


def render(key: str, lang: str, params: Mapping[str, Any] | None = None) -> str:
    """Текст по ключу. В проекте лежат ключ и параметры той версии, что его записала: под старым ключом нельзя менять набор
    параметров (нужен новый ключ). Если такое всё же случилось, на месте недостающего стоит «…»: проект обязан открыться."""
    cat = CATALOGS[lang]
    tpl = cat.get(key) or RU.get(key)
    if tpl is None:
        return "…"
    p = dict(params or {})

    def sub(m: re.Match[str]) -> str:
        name, spec = m.group(1), m.group(2)
        if name not in p:
            return "…"
        v = p[name]
        if isinstance(v, Mapping) and "key" in v:
            return render(v["key"], lang, v.get("params"))
        if isinstance(v, M):
            return v.render(lang)
        if isinstance(v, (list, tuple)):
            return ("; " if spec == "semi" else ", ").join(x.render(lang) if isinstance(x, M) else (render(x["key"], lang, x.get("params")) if isinstance(x, Mapping) else str(x)) for x in v)
        if spec is None:
            return str(v)
        if spec == "unit":  # единица хранится канонически (по-русски), показывается словом языка
            return UNIT_WORDS.get(str(v), str(v)) if lang == "en" else str(v)
        if spec == "pct":
            return pct(lang, float(v))
        if spec == "num":
            return num(lang, float(v))
        if spec == "dec":
            return dec(lang, v)
        return plural(lang, float(v), spec)

    return tidy(re.sub(r"\s+", " ", _PH.sub(sub, tpl)).strip())


def from_json(d: Mapping[str, Any] | str, lang: str = DEFAULT) -> str:
    """Показ сохранённого: словарь {key, params} — по языку; обычная строка (старые знания) — как есть."""
    if isinstance(d, Mapping):
        return render(d["key"], lang, d.get("params"))
    return d


def placeholders(tpl: str) -> set[str]:
    return {m.group(1) for m in _PH.finditer(tpl)}


# Тексты проверок числа лежат отдельным файлом и входят в общий каталог при загрузке пакета.
from analyst.text import checks as _checks  # noqa: E402

for _k, (_ru, _en) in _checks.PAIRS.items():
    if _k in RU or _k in EN:
        raise RuntimeError(f"ключ каталога занят: {_k}")  # тексты проверок не должны перезаписывать ключи ядра
    RU[_k] = _ru
    EN[_k] = _en
