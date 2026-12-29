"""Окончательный ответ: разбор текста со ссылками и поиск чисел вне ссылок (ТЗ 4.4, БП-2).

Число попадает в текст только через ссылку `{{имя}}`. Цифры и слова-числа вне ссылок возвращают
ответ агенту. Разрешены: числа и слова-числа из вопроса, даты, порядковые номера.
"""

from __future__ import annotations

from analyst.agent.words import W

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from analyst.contracts import AnswerBlock, ValueRef

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-zА-Яа-яЁё_][\w]*)\s*\}\}")

_MONTHS = "январ|феврал|март|апрел|ма[йяе]|июн|июл|август|сентябр|октябр|ноябр|декабр"
_MONTH_WORD = rf"(?:{_MONTHS})[а-яё]*"
_ORDINAL_SUFFIX = r"(?:й|я|е|го|му|м|х|ми|ая|ой|ый|ое|ые|их|ого|ому|ым|ей|ую|ий|ых)"
_YEAR = r"(?:19|20)\d{2}"
_UNIT = r"(?:(?:млн|млрд|трлн|тыс|тонн\w*|шт|кг|руб\w*|тенге|единиц\w*|раз|раза)\b|[₸$€%])"
# Год без пометки «год» не должен стоять перед единицей измерения: «ноябрь 1950 млн» — не год.
# После года без пометки не должно идти существительное во множественном числе («1987 документов» — количество).
_PLURAL_NOUN = r"[а-яё]{3,}(?:ов|ев|ёв|ей|ий|ок|ек|ук|ых|их)\b"
_YEAR_BARE = rf"{_YEAR}(?!\d)(?!\s*{_UNIT})(?!\s+{_PLURAL_NOUN})"
_PLAUSIBLE_YEAR = r"(?:199\d|20[0-3]\d)"
_YEAR_MARK = r"(?:гг?\.|гг?(?![а-яё])|год[а-яё]*)"
_YEAR_ANY = rf"(?:{_YEAR}(?!\d)\s*{_YEAR_MARK}|{_YEAR_BARE})"  # год с пометкой или без, но не перед единицей
_YEAR_OPT = rf"(?:\s+{_YEAR_ANY})?"
_BLANK = " "


def _valid_numeric_date(m: re.Match[str]) -> str:
    text = m.group(0)
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", text):
            date.fromisoformat(text[:10])
        else:
            d, mo, y = (int(x) for x in text.split("."))
            date(2000 + y if y < 100 else y, mo, d)
    except ValueError:
        return text  # настоящей даты нет: цифры остаются и будут найдены
    return _BLANK


def _valid_day_month(m: re.Match[str]) -> str:
    day = int(re.match(r"\d+", m.group(0)).group(0))  # type: ignore[union-attr]
    return _BLANK if 1 <= day <= 31 else m.group(0)


def _valid_day_range(m: re.Match[str]) -> str:
    nums = re.findall(r"(?<![\d])\d{1,2}(?![\d])", re.split(_MONTH_WORD, m.group(0), flags=re.IGNORECASE)[0])
    days = [int(x) for x in nums[:2]]
    return _BLANK if len(days) == 2 and all(1 <= d <= 31 for d in days) else m.group(0)


def _valid_ordinal(m: re.Match[str]) -> str:
    number = int(re.match(r"\d+", m.group(0)).group(0))  # type: ignore[union-attr]
    return _BLANK if 1 <= number <= 31 else m.group(0)


# Порядок важен: сначала длинные и точные шаблоны. Год разрешён только там, где он виден из текста:
# рядом «год», «г.», месяц или квартал. Иначе 2000 тонн сойдёт за год.
_DATE_RULES: tuple[tuple[re.Pattern[str], Any], ...] = (
    (re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?"), _valid_numeric_date),
    (re.compile(r"(?<![\d.])\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})(?![\d.])"), _valid_numeric_date),
    (re.compile(rf"\d{{1,2}}\s*(?:по|[-–—]|и)\s*\d{{1,2}}\s+{_MONTH_WORD}{_YEAR_OPT}", re.IGNORECASE), _valid_day_range),
    (re.compile(rf"\d{{1,2}}\s+{_MONTH_WORD}{_YEAR_OPT}", re.IGNORECASE), _valid_day_month),
    (re.compile(rf"{_MONTH_WORD}\s+{_YEAR_ANY}", re.IGNORECASE), lambda m: _BLANK),
    (re.compile(rf"[QqКк][1-4]\s*{_YEAR_ANY}"), lambda m: _BLANK),
    (re.compile(rf"\b[1-4]\s*-?\s*(?:й|го|м)?\s*квартал[а-яё]*{_YEAR_OPT}", re.IGNORECASE), lambda m: _BLANK),
    (re.compile(rf"(?<!\d){_YEAR}\s*(?:[-–—]|по|и|до)\s*{_YEAR}(?!\d)\s*{_YEAR_MARK}"), lambda m: _BLANK),
    (re.compile(rf"(?<!\d){_YEAR}(?!\d)\s*{_YEAR_MARK}"), lambda m: _BLANK),
    # «в 2026 закуплено», «за 2026 поставщик дал»: год по предлогу и по форме следующего слова; «до 2050» и «на 2000» — нет.
    (re.compile(rf"(?<![\w.])(?:в|за|с|со)\s+{_PLAUSIBLE_YEAR}(?!\d)(?!\s*{_UNIT})(?!\s+{_PLURAL_NOUN})", re.IGNORECASE), lambda m: _BLANK),
    (re.compile(r"\b[QqКк][1-4]\b"), lambda m: _BLANK),
    (re.compile(rf"\d+\s*-\s*{_ORDINAL_SUFFIX}\b"), _valid_ordinal),
)

_DIGITS = re.compile(r"[\d½¼¾⅓⅔]+(?:[.,]\d+)*")
_WORD = re.compile(r"[а-яё]+")
_EN_WORD = re.compile(r"(?<![\w])[a-z]+(?![\w])")
_ONE = r"(?:один|одна|одно|одни|одного|одной|одному|одним|одном|одних)"
# В допущениях и в «не удалось» слово «один» — оборот речи («выбрал один месяц»), вывода о данных там нет. В самом ответе правило прежнее.
_ONE_WORD = re.compile(rf"{_ONE}|одну|одною|one", re.IGNORECASE)
_THAT = r"(?:тот|та|то|те|того|той|тому|тем|тех|том)"
# «один» как местоимение, а не число: «один из», «ни один», «одно и то же».
_PRONOUNS = (
    re.compile(rf"\bни\s+{_ONE}\b"),
    re.compile(rf"\b{_ONE}\s+из\b"),
    re.compile(rf"\b{_ONE}\s+и\s+{_THAT}\s+же\b"),
    re.compile(r"\bс\s+одной\s+стороны\b"),
    re.compile(r"\bодним\s+словом\b"),
    # «дважды загруженные платежи»: наречие при причастии или прилагательном — не счёт; «выросли дважды» — счёт
    re.compile(r"\b(?:дважды|трижды|четырежды)\s+(?=[а-яё]{5,}(?:ые|ие|ий|ый|ой|ая|ое|ых|их|ым|им|ыми|ими|ую|юю|ого|его|ому|ему)\b)"),
)
# Номер результата («r-0170») — имя, а не число: ссылки и сами стоят на таких номерах.
_RESULT_ID = re.compile(r"(?<![\w-])r-\d{4,}(?![\w-])")
# «этими двумя», «обе эти»: отсылка к уже названному, а не счёт данных
_SMALL = r"(?:два|две|двух|двум|двумя|три|трёх|трех|трём|трем|тремя)"
_BACK = (
    re.compile(rf"\b(?:эти|этих|этим|этими|те\s+же|тех\s+же)\s+{_SMALL}\b"),
    re.compile(r"\b(?:these|those|the\s+same)\s+(?:two|three)\b"),
)
# Множитель процентов в описании формулы: «факт / план × 100», «умноженная на сто». Величины он не называет.
_TIMES_100 = re.compile(r"(?:[×*·]\s*|\bумнож[а-яё]*\s+на\s+|\bmultipl[a-z]*\s+by\s+)(?:100|сто|(?:a\s+|one\s+)?hundred)(?![\w.,]*\d)(?!\w)", re.IGNORECASE)
_PHRASES = (
    re.compile(r"\bв\s+разы\b"),
    re.compile(r"\bна\s+порядо?к[а-яё]*"),
)

# Точные формы: короткие слова нельзя искать по началу («пять» и «пятница»).
_NUMBER_WORDS = frozenset(
    """
    ноль нуль ноля нулю нулём
    один одна одно одну одни одного одному одним одной одних
    два две двух двум двумя три трёх трех трём трем тремя четыре четырёх четырех четырём четырем четырьмя
    пять пяти пятью шесть шести шестью семь семи семью восемь восьми восемью девять девяти девятью
    десять десяти десятью одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать
    семнадцать восемнадцать девятнадцать одиннадцати двенадцати тринадцати четырнадцати пятнадцати
    шестнадцати семнадцати восемнадцати девятнадцати
    двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто
    двадцати тридцати сорока пятидесяти шестидесяти семидесяти восьмидесяти девяноста
    сто ста сотня сотни сотен сотню
    двести двухсот трёхсот трехсот триста четыреста четырёхсот четырехсот пятьсот пятисот шестьсот шестисот
    семьсот семисот восемьсот восьмисот девятьсот девятисот
    десяток десятка десятков десятки десятками дюжина дюжины дюжину пара пары пару
    полтора полторы полтораста пополам половина половины половину половиной половин
    треть трети третью четверть четверти четвертью
    вдвое втрое вчетверо впятеро дважды трижды четырежды двое двоих трое троих четверо
    разы
    """.split()
)
_NUMBER_STEMS = ("тысяч", "миллион", "миллиард", "триллион", "многократн")
_COMPOUND = re.compile(
    r"^(?:дву|двух|трех|трёх|четырех|четырёх|пяти|шести|семи|восьми|девяти|десяти|сорока|сто|тысяче|полу)"
    r"(?:процентн|кратн|крат|летн|месячн|дневн|недельн|разов|тысячн|миллионн)"
)
_EN_NUMBER_WORDS = frozenset(
    """
    zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen
    seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand
    million billion trillion half twice thrice double triple dozen
    """.split()
)


_NUM_ADJ = re.compile(
    r"^(?:двойн|тройн|четверн|половин|удво|утроил|утроен|учетверил|учетверен)[а-яё]*$"
)


def _is_number_word(word: str) -> bool:
    return (
        word in _NUMBER_WORDS
        or word.startswith(_NUMBER_STEMS)
        or bool(_COMPOUND.match(word))
        or bool(_NUM_ADJ.match(word))
    )


@dataclass(frozen=True)
class AllowedNumbers:
    """Числа и слова-числа, которые назвал человек (вопрос) или которые видны в параметрах запросов хода.

    `names` — имена таблиц и колонок источника с цифрой внутри (строчными): они названия, а не числа."""

    digits: frozenset[str] = frozenset()
    words: frozenset[str] = frozenset()
    names: frozenset[str] = frozenset()

    @classmethod
    def from_question(cls, question: str) -> AllowedNumbers:
        text = question.lower()
        digits = frozenset(_normalize(m) for m in _DIGITS.findall(text))
        words = frozenset(w for w in _WORD.findall(text) if _is_number_word(w)) | frozenset(
            w for w in _EN_WORD.findall(text) if w in _EN_NUMBER_WORDS
        )
        return cls(digits, words)

    def with_years(self, years: Iterable[int]) -> AllowedNumbers:
        return AllowedNumbers(self.digits | {str(y) for y in years}, self.words, self.names)

    def with_names(self, names: Iterable[str]) -> AllowedNumbers:
        return AllowedNumbers(self.digits, self.words, self.names | known_names(names))

    def without_numbers(self) -> AllowedNumbers:
        """Для ответа о составе данных: никаких чисел, остаются только имена источника."""
        return AllowedNumbers(names=self.names)


def known_names(names: Iterable[str]) -> frozenset[str]:
    """Имена источника, которые можно писать с цифрой: в них есть и буква, и цифра. «2024» одни цифры, это число, а не имя."""
    out: set[str] = set()
    for name in names:
        for part in (name, *name.split(".")):
            low = part.lower()
            if any(ch.isdigit() for ch in low) and any(ch.isalpha() for ch in low):
                out.add(low)
    return frozenset(out)


# Единицы с цифрой: м2, м3, км2, m3, km2, CO2. Только целым словом, без цифры впереди: «100м3» остаётся числом 100.
_UNIT_WITH_DIGIT = re.compile(r"(?<![\w])(?:(?:к|д|с|м)?м|km|cm|dm|mm|m)[23](?![\w])|(?<![\w])CO[2₂](?![\w])", re.IGNORECASE)
_NAME_TOKEN = re.compile(r"\w+(?:\.\w+)*")
# Номер нашей проверки («Ч-09»): мы сами просим назвать предупреждение в допущениях.
_CHECK_ID = re.compile(r"(?<![\w])[ЧчCc]-\d{2}(?![\w])")
# Устройство ответа и дашборда, а не данные: «в два шага», «на трёх плитках», «пять графиков». Слова, которые бывают и предметом
# учёта (линия, точка, запрос, строка, таблица, колонка), сюда не входят: «три линии простаивали» — число о данных.
_LAYOUT_NOUN = r"(?:шаг|плит[ко]|график|диаграмм|дашборд|вкладк)[а-яё]*"
_LAYOUT_NOUN_EN = r"(?:steps?|tiles?|charts?|dashboards?|tabs?)"
_LAYOUT = re.compile(rf"(?<![\w.,])([а-яё]+|\d{{1,2}})(\s+(?:[а-яё]+(?:ых|их|ые|ие|ой|ый|ий|ая|ое|ую|ом|ем|ым|им|ыми|ими)\s+)?{_LAYOUT_NOUN})(?![\w])", re.IGNORECASE)
_LAYOUT_EN = re.compile(rf"(?<![\w.,])([a-z]+|\d{{1,2}})(\s+{_LAYOUT_NOUN_EN})(?![\w])", re.IGNORECASE)


def _mask_layout(text: str) -> str:
    """Счёт шагов, плиток и графиков заменяется пробелом: число здесь не из данных."""

    def drop(m: re.Match[str]) -> str:
        word = m.group(1).lower()
        return f" {m.group(2)}" if word.isdigit() or _is_number_word(word) or word in _EN_NUMBER_WORDS else m.group(0)

    return _LAYOUT_EN.sub(drop, _LAYOUT.sub(drop, text))


def _mask_names(text: str, names: frozenset[str]) -> str:
    """Имя источника целым словом (или цепочкой схема.таблица.колонка) заменяется пробелом. Часть слова имя не открывает."""
    if not names:
        return text

    def known(m: re.Match[str]) -> str:
        parts = m.group(0).lower().split(".")
        # цепочка «схема.таблица.колонка»: каждая часть с цифрой должна быть известным именем
        ok = any(p in names for p in parts) and all(p in names or not any(c.isdigit() for c in p) for p in parts)
        return " " if ok else m.group(0)

    return _NAME_TOKEN.sub(known, text)


def _normalize(token: str) -> str:
    return token.replace(",", ".")


def find_foreign_numbers(text: str, allowed: AllowedNumbers, *, strict: bool = False) -> list[str]:
    """Цифры и слова-числа вне ссылок, дат и порядковых номеров. Пустой список — чисто.

    Имена источника с цифрой и единицы вроде м3 числами не считаются. `strict` — ответ о составе данных: даты тоже числа."""
    rest = PLACEHOLDER.sub(" ", text)
    rest = _mask_names(rest, allowed.names)
    rest = _UNIT_WITH_DIGIT.sub(" ", rest)
    rest = _CHECK_ID.sub(" ", rest)
    rest = _TIMES_100.sub(" ", rest)
    rest = _RESULT_ID.sub(" ", rest)
    if not strict:
        rest = _mask_layout(rest)
        for pattern, replacement in _DATE_RULES:
            rest = pattern.sub(replacement, rest)
    found: list[str] = []
    for token in _DIGITS.findall(rest):
        if _normalize(token) not in allowed.digits:
            found.append(token)
    lowered = rest.lower()
    for pronoun in (*_PRONOUNS, *(() if strict else _BACK)):
        lowered = pronoun.sub(" ", lowered)
    for phrase in _PHRASES:
        found.extend(m.group(0) for m in phrase.finditer(lowered) if m.group(0) not in allowed.words)
    for word in _WORD.findall(lowered):
        if _is_number_word(word) and word not in allowed.words:
            found.append(word)
    for word in _EN_WORD.findall(lowered):
        if word in _EN_NUMBER_WORDS and word not in allowed.words:
            found.append(word)
    return found


def cover_numbers(text: str, allowed: AllowedNumbers, mark: str) -> tuple[str, int]:
    """Числа вне ссылок закрыты пометкой `mark`, остальной текст и ссылки целы. Возвращает текст и сколько закрыто.

    Правило то же, что у проверки: что она назвала чужим, то и закрыто. Закрыть удалось не всё — текст не годится, вернётся "" ."""
    out: list[str] = []
    count = last = 0
    for m in [*PLACEHOLDER.finditer(text), None]:
        part = text[last : m.start() if m else len(text)]
        for token in sorted(set(find_foreign_numbers(part, allowed)), key=len, reverse=True):
            part, n = re.subn(rf"(?<!\w){re.escape(token)}(?!\w)", lambda _m: mark, part, flags=re.IGNORECASE)
            count += n
        out.append(part + (m.group(0) if m else ""))
        last = m.end() if m else last
    done = "".join(out)
    return ("", count) if find_foreign_numbers(done, allowed) else (done, count)


_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")


def sentences_without_numbers(text: str, allowed: AllowedNumbers) -> str:
    """Предложения, где нет ни одного числа и ни одной ссылки. Для отказа и описания данных: о величинах они ничего не говорят."""
    parts = (p.strip() for p in _SENTENCE.split(text))
    return " ".join(p for p in parts if p and not PLACEHOLDER.search(p) and not find_foreign_numbers(p, allowed, strict=True))


# --- разбор ответа ----------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedAnswer:
    blocks: tuple[AnswerBlock, ...]
    assumptions: tuple[str, ...]
    not_done: tuple[str, ...]
    catalog_only: bool = False  # ответ о составе данных: по названиям и описаниям, без чисел и ссылок
    talk_only: bool = False  # разговор без расчёта: пояснение, чисел о данных и ссылок нет


@dataclass(frozen=True)
class ParsedDecline:
    reason: str


@dataclass(frozen=True)
class ParseFailure:
    problem: str


_FENCE = re.compile(r"^```[A-Za-z]*\s*\n(.*?)\n?```\s*$", re.DOTALL)


def _final_object(body: str) -> Any:
    """JSON ответа. Перед ним модель могла написать фразу («Даю итоговый ответ.»): она отбрасывается и человеку не показывается,
    а сам ответ проходит все проверки. После JSON не должно быть ничего, и объект в тексте должен быть один. Не разобрать — None."""
    try:
        return json.loads(body)
    except (json.JSONDecodeError, ValueError):
        pass
    at = re.search(r'\{\s*"(?:blocks|declined|catalog_only|talk_only)"', body)
    if at is None or at.start() == 0:
        return None
    try:
        raw = json.loads(re.sub(r"\s*```\s*$", "", body[at.start():]))
    except (json.JSONDecodeError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def parse_final(text: str) -> ParsedAnswer | ParsedDecline | ParseFailure:
    body = text.strip()
    fence = _FENCE.match(body)
    if fence:
        body = fence.group(1).strip()
    raw = _final_object(body)
    if raw is None:
        return ParseFailure(W("ans_40"))
    if not isinstance(raw, dict):
        return ParseFailure(W("ans_32"))
    if set(raw) == {"declined"}:
        reason = raw["declined"]
        if isinstance(reason, str) and reason.strip():
            return ParsedDecline(reason.strip())
        return ParseFailure(W("ans_33"))
    extra = set(raw) - {"blocks", "assumptions", "not_done", "catalog_only", "talk_only"}
    if extra:
        return ParseFailure(W("ans_34", e0=', '.join(sorted(extra))))
    catalog_only = raw.get("catalog_only", False)
    if catalog_only is not True and "catalog_only" in raw:
        return ParseFailure(W("cat_1"))
    talk_only = raw.get("talk_only", False)
    if talk_only is not True and "talk_only" in raw or talk_only and catalog_only:
        return ParseFailure(W("tlk_1"))
    blocks_raw = raw.get("blocks")
    if not isinstance(blocks_raw, list) or not blocks_raw:
        return ParseFailure(W("ans_35"))
    blocks: list[AnswerBlock] = []
    for i, item in enumerate(blocks_raw, 1):
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            return ParseFailure(W("ans_41", e0=i))
        refs_raw = item.get("refs", {})
        if not isinstance(refs_raw, dict):
            return ParseFailure(W("ans_42", e0=i))
        refs: dict[str, ValueRef] = {}
        for name, ref in refs_raw.items():
            if (
                not isinstance(ref, dict)
                or not isinstance(ref.get("result"), str)
                or not isinstance(ref.get("column"), str)
                or not isinstance(ref.get("key", {}), dict)
                or set(ref) - {"result", "column", "key"}
            ):
                return ParseFailure(
                    W("ans_45", e0=i, e1=name)
                )
            refs[str(name)] = ValueRef(ref["result"], ref["column"], dict(ref.get("key", {})))
        if (catalog_only or talk_only) and (refs or PLACEHOLDER.search(item["text"])):
            return ParseFailure(W("tlk_2" if talk_only else "cat_2", e0=i))
        blocks.append(AnswerBlock(item["text"], refs))

    def strings(key: str) -> tuple[str, ...] | None:
        value = raw.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return None
        return tuple(value)

    assumptions = strings("assumptions")
    not_done = strings("not_done")
    if assumptions is None or not_done is None:
        return ParseFailure(W("ans_36"))
    return ParsedAnswer(tuple(blocks), assumptions, not_done, catalog_only is True, talk_only is True)


def text_problems(
    blocks: tuple[AnswerBlock, ...],
    assumptions: tuple[str, ...],
    not_done: tuple[str, ...],
    allowed: AllowedNumbers,
    *,
    catalog_only: bool = False,
    uncited_ok: bool = False,
) -> list[str]:
    """Замечания к тексту: неизвестные ссылки и числа вне ссылок. В ответе о составе данных ссылок нет и чисел нет совсем."""
    problems: list[str] = []
    if catalog_only:
        allowed = allowed.without_numbers()
    cited = {m.group(1) for b in blocks for m in PLACEHOLDER.finditer(b.text)} & {
        name for b in blocks for name in b.refs
    }
    if not cited and not catalog_only and not uncited_ok:
        problems.append(
            W("ans_37")
        )
    for i, block in enumerate(blocks, 1):
        used = {m.group(1) for m in PLACEHOLDER.finditer(block.text)}
        missing = sorted(used - set(block.refs))
        if missing:
            problems.append(W("ans_43", e0=i, e1=', '.join(missing)))
        foreign = find_foreign_numbers(block.text, allowed, strict=catalog_only)
        if foreign:
            problems.append(
                W("cat_3" if catalog_only else "ans_44", e0=i, e1=', '.join(foreign))
            )
    for label, items in ((W("ans_38"), assumptions), (W("ans_39"), not_done)):
        for text in items:
            foreign = [f for f in find_foreign_numbers(text, allowed, strict=catalog_only) if catalog_only or not _ONE_WORD.fullmatch(f)]
            if foreign:
                problems.append(W("ans_46", e0=label, e1=', '.join(foreign)))
    return problems
