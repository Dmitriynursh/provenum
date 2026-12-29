"""Изучение базы без ИИ: ключи, повторы, пустые, даты, валюты, коды, связи, остатки.

Все запросы идут через ``Executor`` с автором ``CHECK``; каталог читается готовыми запросами из
``sources/catalog.py``. Находим по данным; имена колонок и комментарии — довод для порядка проверок и для
текста вопросов, но не основание для факта.

Правила статуса:
- ``VERIFIED`` — только когда проверка прошла по всей таблице (``sample: false``);
- по выборке — ``ASSUMED`` и ``sample: true``;
- то, что из данных однозначно не выводится (главная дата, остатки, валюта), — ``ASSUMED``,
  ``affects_numbers: true`` и вопрос человеку.
"""

from __future__ import annotations

import dataclasses
import datetime
import itertools
import math
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from analyst.contracts import (
    AnalystError,
    Author,
    ErrorCode,
    Fact,
    FactKind,
    FactStatus,
    Limits,
    Query,
    Question,
    Result,
)
from analyst.knowledge import fields as F
from analyst.knowledge.answers import Opt, add, confirm, edit, other, question_id, reject
from analyst.text import M
from analyst.knowledge.model import fact_id, now_iso, quote_ident, quote_table
from analyst.knowledge.schema import ColumnSchema, TableSchema, read_schema
from analyst.knowledge.semantics import SemanticsMixin
from analyst.knowledge.sqlfiles import SqlEvidence
from analyst.knowledge.store import OpenQuestion

ISO_CURRENCIES = frozenset(
    """AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD CAD CDF
    CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL
    HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL
    MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON
    RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH
    UGX USD UYU UZS VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWL""".split()
)

class _AnyOf:
    """Несколько шаблонов с общим ``search``: имена колонок бывают с пробелами, на кириллице, в регистре camelCase."""

    def __init__(self, *patterns: re.Pattern[str]) -> None:
        self._p = patterns

    def search(self, text: str) -> re.Match[str] | None:
        return next((m for p in self._p if (m := p.search(text))), None)


_ID_NAME = _AnyOf(
    re.compile(r"(^|[_\s.\-/])(id|code|key|no|num|nom|number|uid|guid|kod|pk|ид|номер|код|ключ|идентификатор|№)$|^(id|ид|номер|код)([_\s]|$)", re.I),
    re.compile(r"[a-zа-я0-9](ID|Id|ИД|Ид)$"),  # OrderID, КодID
)
# Знания видит модель с первого шага. Значение, которое встречается меньше чем в 5 строках, — это данные отдельных
# записей (фамилия, номер, дата рождения): в знания оно не попадает, только число таких значений.
MIN_ROWS = 5

# Довод из данных для связи без внешнего ключа, .sql и имени (см. _data_basis)
DATA_MIN_SHARE = 0.95  # доля строк с парой
DATA_MIN_DISTINCT = 20  # сколько разных значений совпало
DATA_DENSE = 0.5  # справочник «плотный», если занято не меньше половины целых в диапазоне ссылающейся колонки
DATA_SMALL_START = 100  # справочник, начинающийся с таких номеров и выше, малые числа не принимает

_GENERIC_NAMES = frozenset({"id", "code", "kod", "no", "num", "number", "nom", "key", "uid", "guid", "pk", "name", "nazv", "naim"})
_FRACTION_NAME = re.compile(
    r"tiyn|tyin|tiin|тиын|kopek|kopeck|копе[йе]|(^|_)cents?($|_)|центы?|центах|цент(а|ов)?\b", re.I
)
_STOCK_NAME = re.compile(r"balance|stock|on_?hand|inventor|остат|rest\b|qty_on", re.I)
_SURROGATE = re.compile(r"(^|_)(sk|bk|fk)$", re.I)  # field_sk: номер строки справочника в хранилище, складывать его бессмысленно
_MEASURE_NAME = re.compile(r"(^|[_\s])(qty|quantity|quant|kol|kolvo|count|cnt|sum|summa|summ|amount|amt|price|cena|cost|total|total)($|[_\s]|\d)|колич|сумм|цена|стоим", re.I)
_PRICE_NAME = re.compile(r"price|cena|rate|stav|tarif|kurs|pct|percent|цен|ставк|тариф|курс", re.I)
_MONEY_NAME = re.compile(r"amount|sum|price|cost|total|revenue|sales|сумм|цена|стоим|выруч", re.I)
_ORDER_DATE_NAME = re.compile(r"order|creat|doc|sale|event|trans|book|open|start|дата_?док|заказ", re.I)
_KEY_FAMILIES = {"int", "text", "date", "ts", "uuid"}  # деньги и дробные числа ключом не считаем: уникальны случайно
_COMPOSITE_FAMILIES = {"int", "text", "date", "ts", "uuid"}  # меры (numeric с дробью) частью ключа не бывают
_DIST_FAMILIES = {"int", "num", "float", "text", "date", "ts", "bool", "uuid"}
_MINMAX_FAMILIES = {"int", "num", "float", "text", "date", "ts"}

RelKey = tuple[str, tuple[str, ...], str, tuple[str, ...]]  # (дочерняя таблица, колонки, родитель, колонки)


class Probe(Protocol):
    async def run(self, query: Query, limits: Limits) -> Result: ...

    async def run_catalog(self, name: str, limits: Limits = ...) -> Result: ...

    async def read(self, ref: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]: ...

WHOLE = "база"  # место в отчёте для шагов, которые относятся ко всем таблицам сразу
# шаг изучения из отчёта (skipped[].step) → вид, по которому окно говорит человеку, что не получилось
STEP_KIND = {"профиль": "profile", "ключи": "keys", "связи": "links", "связь через нули слева": "links", "связи через нули слева": "links",
             "плотность справочника": "links", "версии справочника": "links", "версии справочников": "links", "копия таблицы": "copies",
             "копии таблиц": "copies", "перекрытие выгрузок": "copies", "части одного набора": "copies", "даты": "dates", "периоды действия": "dates"}


@dataclass(slots=True)
class DiscoverConfig:
    sample_threshold: int = 2_000_000  # таблицы крупнее изучаем по выборке
    sample_rows: int = 200_000
    key_budget: int = 120  # сколько наборов колонок проверять на уникальность в одной таблице (пары — не больше половины)
    relation_budget: int = 1500  # сколько пар «колонка — ключ» проверять во всей базе
    max_key_columns: int = 3
    min_share: float = 0.85  # ниже — связь по данным не признаём (если нет внешнего ключа или .sql)
    limits: Limits = field(default_factory=lambda: Limits(seconds=60.0, rows=100_000))
    timezone: str | None = None
    tables: tuple[str, ...] | None = None  # только эти таблицы (схема.таблица)
    total_seconds: float | None = None  # предел на всё изучение: что не успели, честно попадает в ``skipped``
    probe_rows: int = 50_000  # на скольких строках отсеивать наборы колонок, которые ключом быть не могут
    probe_from: int = 200_000  # с какого размера таблицы отсеивать


@dataclass(slots=True)
class ColProf:
    nn: int = 0
    nd: int | None = None
    min: str | None = None
    max: str | None = None
    iso_text: float = 0.0
    int_text: float = 0.0
    ymd: float = 0.0
    dmy: float = 0.0
    month_text: float = 0.0
    min_show: str | None = None  # край диапазона даты для знаний: день, месяц или год — самое точное, где набирается MIN_ROWS строк
    max_show: str | None = None
    top: list[tuple[str | None, int]] | None = None


@dataclass(slots=True)
class TableProf:
    n: int
    sample: bool
    src: str
    cols: dict[str, ColProf]


@dataclass(slots=True)
class KeyInfo:
    columns: tuple[str, ...]
    verified: bool  # проверено по всей таблице
    declared: str = ""  # вид ограничения
    doubt: str = ""  # ключ не объявлен, уникален по данным, но доказывает мало (мало строк, мера, написание): предположение


@dataclass(slots=True)
class TableOut:
    schema: TableSchema
    facts: list[Fact] = field(default_factory=list)
    checked_at: str = ""


@dataclass(slots=True)
class Learned:
    tables: dict[str, TableOut]
    questions: list[OpenQuestion]
    report: dict[str, Any]
    date_max: dict[str, dict[str, str]] = field(default_factory=dict)  # точные последние дни; пишутся в .local, не в знания

    @property
    def status(self) -> str:
        """``complete``, ``partial`` (что не вышло и почему — ``report["skipped"]``, ``report["not_learned"]``) или ``failed``."""
        return str(self.report.get("status", "complete"))


def _mk(
    table: str,
    kind: FactKind,
    key: list[Any],
    text: str,
    data: dict[str, Any],
    status: FactStatus,
    evidence: list[dict[str, Any]],
    affects: bool = False,
) -> Fact:
    return Fact(fact_id(table, kind, key), table, kind, text, data, status, tuple(evidence), affects)


def _num(v: str | None, fam: str) -> Any:
    if v is None:
        return None
    try:
        if fam == "int":
            return int(Decimal(v))
        if fam == "num":
            return Decimal(v)
    except Exception:  # noqa: BLE001
        return None
    return v



def _pct(k: int, n: int) -> str:
    """Доля в процентах для человека: «12%», малую долю — «меньше 1%»."""
    if n <= 0:
        return "0%"
    v = k * 100 / n
    return "меньше 1%" if 0 < v < 1 else f"{round(v)}%"


def _avg(x: float) -> str:
    """Среднее для человека: «24», «2,5» (без «.0»)."""
    return str(round(x)) if x >= 10 or abs(x - round(x)) < 0.05 else f"{x:.1f}".replace(".", ",")


class Discoverer(SemanticsMixin):
    def __init__(
        self, executor: Probe, source: str, config: DiscoverConfig | None = None, sql: SqlEvidence | None = None,
        cache: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self._ex = executor
        self._cache = cache  # ответы прежних изучений этого источника (только в памяти): таблица, уже изученная с другими, не читается снова
        self._deadline: float | None = None
        self.now = ""  # какая таблица читается сейчас: для показа человеку
        self._source = source
        self.cfg = config or DiscoverConfig()
        self._sql = sql
        self.queries = 0
        self.skipped: list[dict[str, str]] = []
        self.retried = 0
        self._version_candidates: dict[str, list[dict[str, Any]]] = {}  # таблица -> счётчик версии без доказательств (вопрос человеку)
        self.date_max: dict[str, dict[str, str]] = {}  # таблица -> колонка даты -> точный максимум (ГГГГ-ММ-ДД), только для службы
        self.schema: dict[str, TableSchema] = {}
        self.prof: dict[str, TableProf] = {}
        self.keys: dict[str, list[KeyInfo]] = {}
        self.out: dict[str, TableOut] = {}
        self.questions: list[OpenQuestion] = []
        self._fraction_asked: dict[str, list[tuple[str, str, str]]] = {}
        self.periods: dict[str, dict[str, Any]] = {}  # таблица -> найденная пара «с … по …»
        self.event_pairs: dict[str, dict[str, str]] = {}  # таблица -> {конец события: начало}
        self.unit_dictionaries: list[dict[str, Any]] = []
        self._guessing = getattr(self._ex, "schema", None) is not None  # файлы: ключи, связи и комментарии не объявлены
        self._weak_parents: set[str] = set()  # на эти таблицы «похоже ссылаются», но довода нет: связь не пишем, а справочником считаем
        self.report: dict[str, Any] = {"not_found": [], "contradictions": [], "false_candidates": [], "budget_cut": []}

    # --- запросы -----------------------------------------------------------------

    async def q(self, sql: str) -> list[dict[str, Any]]:
        """Один запрос изучения. Временный сбой (процесс расчётов упал) повторяется до двух раз. Запрос, оборванный по времени, не
        повторяется: второй раз он не уложится так же, а база работала бы впустую. Не вышло — ошибка уходит наверх и попадает в
        ``skipped``: пустого «ничего не нашлось» из сбоя не бывает."""
        if self._cache is not None and sql in self._cache:
            return [dict(r) for r in self._cache[sql]]
        last: AnalystError | None = None
        for _ in range(3):
            limits = self.cfg.limits
            if self._deadline is not None:
                left = self._deadline - time.monotonic()
                if left < 1:
                    raise AnalystError(ErrorCode.TIMEOUT, "Время на изучение вышло.", "Изучите таблицу отдельно на экране «Источники».")
                limits = dataclasses.replace(limits, seconds=min(limits.seconds, left))
            self.queries += 1
            try:
                res = await self._ex.run(Query(sql, self._source, Author.CHECK), limits)
                try:
                    rows = await self._ex.read(res.ref, 0, max(res.rows, 1))
                finally:
                    self._release(res.ref)
                if self._cache is not None and rows and len(rows) <= 1000 and len(self._cache) < 5000:
                    self._cache[sql] = [dict(r) for r in rows]
                return rows
            except AnalystError as e:
                if not getattr(e, "retryable", False) or e.code is ErrorCode.TIMEOUT:
                    raise
                last = e
                self.retried += 1
        assert last is not None
        raise last

    def _release(self, ref: str) -> None:
        release = getattr(self._ex, "release", None)
        if release is not None:
            release(ref)  # значения из чужих данных не остаются на диске

    async def _safe(self, where: str, what: str, coro: Any) -> Any:
        try:
            return await coro
        except AnalystError as e:
            self.skipped.append({"where": where, "step": what, "code": e.code.value, "message": e.message})
        except Exception as e:  # noqa: BLE001
            self.skipped.append({"where": where, "step": what, "code": "internal", "message": type(e).__name__})
        return None

    _mk_fact = staticmethod(_mk)

    @staticmethod
    def _with_decision(o: Opt) -> Opt:
        """Каждое действие над знанием называет решение: текст знания после ответа говорит, что решил человек, а не «подтверждено»."""
        if not isinstance(o.decision, M):
            return o
        fx = tuple(
            {**e, "text": o.decision.to_json()} if e["op"] in ("add", "edit") or (e["op"] in ("confirm", "reject") and "text" not in e) else e
            for e in o.effects
        )
        return dataclasses.replace(o, effects=fx)

    def sn(self, name: str) -> str:
        """Имя таблицы для человека: схему не пишем, если в источнике одна схема (в data остаётся полное имя)."""
        schemas = {n.split(".", 1)[0] for n in self.schema}
        return name.split(".", 1)[1] if len(schemas) == 1 and "." in name else name

    def _ask(
        self,
        kind: str,
        subject: str,
        text: str,
        opts: list[Opt],
        affects: str,
        why: str,
        impact: float,
        facts: tuple[str, ...],
        table: str,
    ) -> None:
        """Вопрос человеку. Номер — из вида и объекта. Вариант без действий над знаниями не предлагается; в конце всегда
        «другое» (текст для агента, на проверки не влияет). Без ни одного настоящего варианта вопрос не задаётся."""
        real = [self._with_decision(o) for o in opts if o.effects]
        if not real:
            return
        allo = [*real, other()]
        qid = question_id(kind, subject)
        self.questions = [q for q in self.questions if q.id != qid]
        self.questions.append(
            OpenQuestion(
                qid,
                Question(text, tuple(o.label for o in allo), affects),
                why,
                impact,
                facts,
                table,
                kind,
                subject,
                tuple(o.id for o in allo),
                {o.id: tuple(o.effects) for o in allo},
                tuple(o.id for o in allo if o.free_text),
                {o.id: o.decision.to_json() for o in allo if isinstance(o.decision, M)},
            )
        )

    # --- главный проход ----------------------------------------------------------

    async def learn(self) -> Learned:
        t0 = time.monotonic()
        if self.cfg.total_seconds is not None:
            self._deadline = t0 + self.cfg.total_seconds
        local_schema = getattr(self._ex, "schema", None)  # файлы: каталог из таблиц исполнителя, без запросов к базе
        self.schema = await local_schema() if local_schema is not None else await read_schema(self._ex)
        self.queries += 0 if local_schema is not None else 2
        if self.cfg.tables is not None:
            self.schema = {k: v for k, v in self.schema.items() if k in set(self.cfg.tables)}
        # таблицу без права не читаем вовсе, у частично открытой убираем колонки без права: ни запросов, ни знаний о них
        self.schema = {k: v.readable_part() for k, v in self.schema.items() if v.readable}
        for t in self.schema.values():
            self.out[t.name] = TableOut(t, [], now_iso())
        for t in self.schema.values():
            self.now = t.name
            await self._safe(t.name, "профиль", self._profile(t))
        for t in self.schema.values():
            if t.name in self.prof:
                await self._safe(t.name, "ключи", self._find_keys(t))
        for t in self.schema.values():
            if t.name in self.prof:
                await self._safe(t.name, "периоды действия", self._periods(t))
                await self._safe(t.name, "версии строк", self._versions(t))
        await self._safe("база", "справочники единиц", self._find_unit_dictionaries())
        await self._safe("база", "связи", self._relations())
        await self._safe("база", "связи через нули слева", self._zero_padded_relations())
        await self._safe("база", "версии справочников", self._versioned_relations())
        for t in self.schema.values():
            if t.name in self.prof:
                await self._safe(t.name, "даты", self._dates(t))
                await self._safe(t.name, "коды", self._codes(t))
        await self._safe("база", "копии таблиц", self._copies())
        await self._safe("база", "части одного набора", self._siblings())
        for t in self.schema.values():
            if t.name in self.prof:
                self._empty_columns(t)
        await self._safe("база", "справочник кодов", self._code_dictionaries())
        for t in self.schema.values():
            if t.name in self.prof:
                await self._safe(t.name, "валюты", self._units(t))
                await self._safe(t.name, "остатки", self._stock(t))
                await self._safe(t.name, "несуммируемое", self._nonadditive(t))
                await self._safe(t.name, "единицы", self._semantic_units(t))
                self._table_fact(t)
        if self._sql is not None:
            await self._safe("папка .sql", "отборы и агрегаты", self._sql_rules())
        for t in self.schema.values():
            if t.name in self.prof:
                self._fraction_units(t)
        self._ask_fraction_units()
        self.report["queries"] = self.queries
        self.report["seconds"] = round(time.monotonic() - t0, 1)
        self.report["skipped"] = self.skipped
        self.report["retried"] = self.retried
        # итог: «complete» — всё прошло; «partial» — часть шагов не выполнилась (что и почему — в «skipped»), таблицы без профиля
        # не изучены («not_learned»); «failed» — не изучено ничего. Пустой результат при сбое успехом не называется.
        not_learned = [t for t in self.schema if t not in self.prof]
        self.report["tables"] = len(self.schema)
        self.report["not_learned"] = not_learned
        has_facts = any(o.facts for o in self.out.values())
        self.report["status"] = (
            "failed" if self.schema and (not self.prof or (self.skipped and not has_facts))
            else "partial" if self.skipped or not_learned else "complete"
        )
        self.report["sql_files"] = (
            {"total": self._sql.files_total, "read": self._sql.files_read, "unreadable": self._sql.unreadable}
            if self._sql
            else None
        )
        qs = sorted(self.questions, key=lambda q: -q.impact)
        if self._guessing:
            # человек читает не больше трёх вопросов на файл: от которых меняется число (повторы, валюта, остаток, версия курса,
            # единица), потом дата, потом остальное; остальное остаётся предположением в знаниях
            per: dict[str, int] = defaultdict(int)
            kept = []
            for q in qs:
                per[q.table] += 1
                if per[q.table] <= 3:
                    kept.append(q)
            self.report["questions_per_file_cut"] = [q.question.text for q in qs if q not in kept]
            qs = kept
        self.report["questions_total"] = len(qs)
        self.report["questions_not_shown"] = [q.question.text for q in qs[10:]]  # сверх десяти: не теряем молча
        return Learned(self.out, qs[:10], self.report, self.date_max)

    # --- профиль -----------------------------------------------------------------

    async def _profile(self, t: TableSchema) -> None:
        sample = (t.rows_estimate or 0) > self.cfg.sample_threshold
        try:
            await self._profile_of(t, sample)
        except AnalystError as e:
            if sample or e.code is not ErrorCode.TIMEOUT:
                raise
            await self._profile_of(t, True)  # целиком не успеть (широкая таблица, тяжёлое представление): по выборке, и знания это говорят

    async def _profile_of(self, t: TableSchema, sample: bool) -> None:
        full = quote_table(t.name)
        src = f"(select * from {full} limit {self.cfg.sample_rows}) s" if sample else full
        prof = TableProf(0, sample, src, {})
        cols = t.columns
        first = True
        for chunk in _chunks(cols, 10):
            parts = ["count(*) as n"] if first else []
            for c in chunk:
                i, qc = c.ordinal, quote_ident(c.name)
                parts.append(f"count({qc}) as nn{i}")
                if c.family in _DIST_FAMILIES:
                    parts.append(f"count(distinct {qc}) as nd{i}")
                if c.family in _MINMAX_FAMILIES:
                    parts += [f"min({qc})::text as mn{i}", f"max({qc})::text as mx{i}"]
                if c.family == "text":
                    parts.append(f"count(*) filter (where {qc} ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}') as iso{i}")
                    parts.append(f"count(*) filter (where {qc} ~ '^-?[0-9]+$') as it{i}")
                    parts.append(f"count(*) filter (where {qc} ~ '^([01][0-9][/.][12][0-9][0-9][0-9]|[12][0-9][0-9][0-9]-[01][0-9])$') as my{i}")
                    parts.append(f"count(*) filter (where {qc} ~ '^[0-3][0-9][.][01][0-9][.][12][0-9][0-9][0-9]') as dmy{i}")
                if c.family == "int":
                    parts.append(
                        f"count(*) filter (where {qc} between 19000101 and 21001231 and ({qc} / 100) % 100 between 1 and 12 "
                        f"and {qc} % 100 between 1 and 31) as ymd{i}"
                    )
            row = (await self.q(f"select {', '.join(parts)} from {src}"))[0]
            if first:
                prof.n = row["n"]
                first = False
            for c in chunk:
                i = c.ordinal
                cp = ColProf(nn=row[f"nn{i}"], nd=row.get(f"nd{i}"), min=row.get(f"mn{i}"), max=row.get(f"mx{i}"))
                n = max(prof.n, 1)
                cp.iso_text = row.get(f"iso{i}", 0) / n
                cp.int_text = row.get(f"it{i}", 0) / n
                cp.ymd = row.get(f"ymd{i}", 0) / n
                cp.dmy = row.get(f"dmy{i}", 0) / n
                cp.month_text = row.get(f"my{i}", 0) / n
                prof.cols[c.name] = cp
        # значения низкой кратности: нужны для кодов и валют
        # одним запросом на несколько колонок (UNION ALL), порядок внутри колонки задаёт row_number — тот же, что был у order by
        low = [
            c for c in cols
            if prof.cols[c.name].nd is not None and prof.n != 0 and prof.cols[c.name].nd != prof.n
            and ((c.family == "text" and prof.cols[c.name].nd <= 40) or (c.family == "int" and prof.cols[c.name].nd <= 20) or c.family == "bool")
        ]
        for chunk in _chunks(low, 8):
            sub = " union all ".join(
                f"select {i} as c, v, n, rk from (select v, n, row_number() over (order by n desc, v) as rk from "
                f"(select {quote_ident(c.name)}::text as v, count(*) as n from {src} group by 1) g{i}) w{i} where rk <= 41"
                for i, c in enumerate(chunk)
            )
            got: dict[int, list[tuple[int, str | None, int]]] = defaultdict(list)
            for r in await self.q(sub):
                got[int(r["c"])].append((int(r["rk"]), r["v"], r["n"]))
            for i, c in enumerate(chunk):
                prof.cols[c.name].top = [(v, n) for _, v, n in sorted(got[i], key=lambda x: x[0])]
        self.prof[t.name] = prof

    # --- ключи -------------------------------------------------------------------

    async def _find_keys(self, t: TableSchema) -> None:
        prof = self.prof[t.name]
        n = prof.n
        out = self.out[t.name]
        keys: list[KeyInfo] = []
        self.keys[t.name] = keys
        if n == 0:
            self.report["not_found"].append({"table": t.name, "what": "ключ", "why": "таблица пуста"})
            return
        declared: dict[tuple[str, ...], str] = {tuple(t.primary): "primary key"} if t.primary else {}
        for u in t.uniques:
            declared.setdefault(tuple(u), "unique")
        verified = not prof.sample
        found: list[tuple[str, ...]] = []
        # 1. одиночные колонки: ответ уже в профиле
        for c in t.columns:
            cp = prof.cols[c.name]
            if c.family in _KEY_FAMILIES and cp.nd == n and cp.nn == n:
                found.append((c.name,))
        if any(t.col(f[0]).family not in ("date", "ts") for f in found):
            found = [f for f in found if t.col(f[0]).family not in ("date", "ts")]  # метки времени уникальны случайно
        # 2. объявленные составные
        for cols, (nd, nulls) in await self._unique_batch(t, [k for k in declared if len(k) > 1]):
            if nd == n and nulls == 0:
                found.append(cols)
        # 3. поиск составного: если одиночного нет, или он «случайный» (не объявлен и имя не похоже на ключ)
        credible = [
            f for f in found if len(f) == 1 and (f in declared or _ID_NAME.search(f[0]) or t.col(f[0]).family == "int")
        ]
        if not credible:
            budget_left = self.cfg.key_budget if not found else min(self.cfg.key_budget, 12)
            by_size: dict[int, list[tuple[str, ...]]] = defaultdict(list)
            for cs in self._composite_candidates(t, prof):
                by_size[len(cs)].append(cs)
            for size in range(2, self.cfg.max_key_columns + 1):
                group = [cs for cs in by_size.get(size, []) if not any(set(f) <= set(cs) for f in found)]
                if not group or budget_left <= 0:
                    continue
                # пары не съедают весь бюджет: на тройки остаётся не меньше половины
                cap = budget_left if size == self.cfg.max_key_columns else max(budget_left // 2, 1)
                take = group[:cap]
                if len(group) > len(take):
                    self.report["budget_cut"].append({"table": t.name, "size": size, "skipped": len(group) - len(take)})
                budget_left -= len(take)
                hit = False
                for cols, (nd, nulls) in await self._unique_batch(t, take):
                    if nd == n and nulls == 0:
                        found.append(cols)
                        hit = True
                if hit:
                    break
        if not found:
            found += await self._wide_key(t, prof)
        singles = [f for f in found if len(f) == 1]
        composites = [f for f in found if len(f) > 1]
        if len(composites) > 3:  # у плотной таблицы случайно уникальных наборов много: берём первые три (самые «плотные»)
            self.report["budget_cut"].append({"table": t.name, "what": "лишние составные ключи", "dropped": len(composites) - 3})
        found = singles + composites[:3]
        doubts = await self._key_doubts(t, prof, found, declared) if self._guessing else {}
        for cols in found:
            keys.append(KeyInfo(cols, verified, declared.get(cols, ""), doubts.get(cols, "")))
        if not found:
            self.report["not_found"].append({"table": t.name, "what": "ключ", "why": "ни один набор колонок не уникален"})
            await self._whole_row_duplicates(t)
        else:
            primary = self._choose_grain(t, found, declared)
            for cols in found:
                kind = FactKind.GRAIN if cols == primary else FactKind.KEY
                ev: list[dict[str, Any]] = [
                    {"by": "data", "check": "unique", "columns": list(cols), "rows": n, "sample": prof.sample}
                ]
                if cols in declared:
                    ev.append({"by": "constraint", "kind": declared[cols], "note": M("key_note_declared", kind=declared[cols])})
                what = ", ".join(cols)
                key_ok = verified and cols not in doubts
                tail = M("by_sample") if not verified else M(doubts[cols]) if cols in doubts else ""
                if cols in doubts:
                    ev.append({"by": "data", "doubt": doubts[cols]})
                if kind is FactKind.GRAIN:
                    text = M("key_grain", cols=what, tail=tail)
                elif len(cols) > 1:
                    text = M("key_other", cols=what, tail=tail)
                else:
                    label = next((c.comment for c in t.columns if c.name == cols[0] and c.comment and len(c.comment) <= 40), "")
                    text = M("key_other_one_l", label=label, col=cols[0], tail=tail) if label else M("key_other_one", col=cols[0], tail=tail)
                out.facts.append(
                    _mk(
                        t.name,
                        kind,
                        sorted(cols),
                        text,
                        {"columns": list(cols), "unique": True},
                        FactStatus.VERIFIED if key_ok else FactStatus.ASSUMED,
                        ev,
                    )
                )
        # ложные ключи: колонка «похожа» на ключ по имени или объявлена ключом, но в данных не уникальна
        for c in t.columns:
            cp = prof.cols[c.name]
            if (c.name,) in found or cp.nd is None or c.family not in _KEY_FAMILIES:
                continue
            nearly = cp.nd >= 0.9 * n or (not found and cp.nd >= 0.5 * n)
            near_unique = (
                c.family in ("text", "int")
                and cp.nd >= 0.98 * n
                and cp.nn == n
                and cp.nd < n
                and (c.family == "int" or _looks_like_identifier(cp))  # имена людей почти уникальны сами по себе
            )
            if (_ID_NAME.search(c.name) and nearly) or (c.name,) in declared or near_unique:
                dup, nul = n - cp.nd, n - cp.nn
                if dup > 0 or nul > 0:
                    self.report["false_candidates"].append(
                        {"table": t.name, "column": c.name, "duplicates": dup, "nulls": nul, "why": "похожа на ключ, данные не уникальны"}
                    )
                    out.facts.append(
                        _mk(
                            t.name,
                            FactKind.KEY,
                            [c.name],
                            M("key_false_near", col=c.name, dup=dup, nul=nul)
                            if near_unique and not _ID_NAME.search(c.name)
                            else M("key_false_like", col=c.name, dup=dup, nul=nul),
                            {"columns": [c.name], "unique": False, "near_unique": near_unique, "duplicate_rows": dup, "null_rows": nul},
                            FactStatus.REJECTED,
                            [{"by": "data", "check": "unique", "columns": [c.name], "rows": n, "sample": prof.sample}],
                        )
                    )
                    if near_unique and dup > 0:
                        kfid = fact_id(t.name, FactKind.KEY, [c.name])
                        self._ask(
                            "near_unique", f"{t.name}.{c.name}",
                            M("q_near_unique", t=self.sn(t.name), col=c.name, distinct=n - dup, rows=n, dup=dup),
                            [
                                Opt("dup_yes", M("opt_yes_dup"), (
                                    confirm(kfid),
                                    add(t.name, FactKind.TABLE, ["answer", "dup", c.name], {"role": "дубли записей", "column": c.name},
                                        M("dec_dup_yes", col=c.name), affects=True),
                                ), decision=M("dec_dup_yes", col=c.name)),
                                Opt("dup_no", M("opt_no_dup"), (
                                    confirm(kfid),
                                    add(t.name, FactKind.TABLE, ["answer", "repeat", c.name], {"role": "повторы допустимы", "column": c.name},
                                        M("dec_dup_no", col=c.name)),
                                ), decision=M("dec_dup_no", col=c.name)),
                            ],
                            M("aff_near_unique", t=self.sn(t.name)),
                            M("why_near_unique"),
                            62 + min(dup / n, 0.05) * 200,
                            (),
                            t.name,
                        )

    async def _key_doubts(
        self, t: TableSchema, prof: TableProf, found: list[tuple[str, ...]], declared: dict[tuple[str, ...], str]
    ) -> dict[tuple[str, ...], str]:
        """Ключ, который в источнике ничем не объявлен (файлы): уникальность по данным ещё не делает его проверенным ключом.
        Сомнение — предположение: мало строк, целое число без вида номера (мера вроде «Пробег / м»), текст, который повторяется
        при сравнении без регистра и пробелов (три написания одного названия)."""
        n = prof.n
        out: dict[tuple[str, ...], str] = {}
        primary = self._choose_grain(t, found, declared) if found else None
        for cols in found:
            if cols in declared:
                continue
            if n < 30:
                out[cols] = "key_doubt_small"
                continue
            if len(cols) != 1:
                if cols != primary:
                    out[cols] = "key_doubt_combo"  # второе, случайное сочетание колонок
                continue
            c = t.col(cols[0])
            cp = prof.cols[c.name]
            if c.family == "int" and not _ID_NAME.search(c.name):
                try:
                    dense = float(cp.max) - float(cp.min) + 1 <= 1.5 * n
                except (TypeError, ValueError):
                    dense = False
                if not dense:
                    out[cols] = "key_doubt_measure"
            elif c.family == "text":
                qc = quote_ident(c.name)
                row = (await self.q(f"select count(distinct lower(trim({qc}))) as d from {prof.src}"))[0]
                if int(row["d"]) < n:
                    out[cols] = "key_doubt_spelling"
                elif not _ID_NAME.search(c.name) and not _looks_like_identifier(cp):
                    out[cols] = "key_doubt_name"  # имена и названия у разных объектов могут совпасть
        return out

    async def _key_after_dedup(self, t: TableSchema, prof: TableProf, dn: int) -> dict[str, Any]:
        """Какие наборы колонок однозначны среди различных строк: по ним ``row_number()`` или ``GROUP BY`` убирает повторы верно.
        Поля факта ``duplicate_rows``: ``key_after_dedup`` — списки колонок (лучший первым), ``key_after_dedup_doubts`` — причина
        сомнения по набору (``"колонка,колонка"`` -> код: мало строк, мера, имя, написание, случайное сочетание),
        ``key_after_dedup_status`` — ``verified`` или ``assumed`` (все наборы под сомнением или таблица по выборке)."""
        dprof = TableProf(dn, prof.sample, f"(select distinct * from {prof.src}) dd", prof.cols)
        n = prof.n
        found: list[tuple[str, ...]] = [
            (c.name,) for c in t.columns
            if c.family in _KEY_FAMILIES and prof.cols[c.name].nn == n and prof.cols[c.name].nd == dn
        ]
        if any(t.col(f[0]).family not in ("date", "ts") for f in found):
            found = [f for f in found if t.col(f[0]).family not in ("date", "ts")]
        if not found and dn >= 2:
            cols = [c for c in t.columns if c.family in _COMPOSITE_FAMILIES and prof.cols[c.name].nn == n and (prof.cols[c.name].nd or 0) >= 2]
            combos = []
            for size in range(2, self.cfg.max_key_columns + 1):
                for combo in itertools.combinations(cols, size):
                    prod = 1
                    for c in combo:
                        prod *= prof.cols[c.name].nd or 1
                    if prod >= dn:
                        combos.append((prod / dn, tuple(c.name for c in combo)))
            combos.sort(key=lambda x: (len(x[1]), x[0]))
            for chunk in _chunks([c for _, c in combos[:12]], 8):
                parts = [f"count(distinct ({', '.join(quote_ident(c) for c in cs)})) as d{i}" for i, cs in enumerate(chunk)]
                row = (await self.q(f"select {', '.join(parts)} from {dprof.src}"))[0]
                found += [cs for i, cs in enumerate(chunk) if row[f"d{i}"] == dn]
                if found:
                    break
        doubts = await self._key_doubts(t, dprof, found, {}) if found else {}
        sure = [f for f in found if f not in doubts]
        return {
            F.KEY_AFTER_DEDUP: [list(f) for f in sorted(found, key=lambda f: (f in doubts, len(f)))],
            F.KEY_AFTER_DEDUP_DOUBTS: {",".join(f): doubts[f] for f in found if f in doubts},
            F.KEY_AFTER_DEDUP_STATUS: "verified" if sure and not prof.sample else "assumed",
        }

    async def _wide_key(self, t: TableSchema, prof: TableProf) -> list[tuple[str, ...]]:
        """Ключ из четырёх и более колонок (склад, ячейка, товар, дата), которого нет среди объявленных: все колонки-признаки вместе
        однозначны — убираем по одной, пока однозначность держится. В файлах объявленных ключей нет, поэтому поиск нужен."""
        n = prof.n
        cols = [
            c for c in t.columns
            if c.family in _COMPOSITE_FAMILIES and prof.cols[c.name].nn == n and (prof.cols[c.name].nd or 0) >= 2
        ]
        if not 4 <= len(cols) <= 8 or n < 2:
            return []
        names = tuple(c.name for c in sorted(cols, key=lambda c: -(prof.cols[c.name].nd or 0)))
        (res,) = await self._unique_batch(t, [names])
        if not (res[1][0] == n and res[1][1] == 0):
            return []
        keep = list(names)
        for c in reversed(names):  # сначала пробуем убрать колонки с малым числом значений
            trial = tuple(x for x in keep if x != c)
            if len(trial) < 2:
                continue
            (r,) = await self._unique_batch(t, [trial])
            if r[1][0] == n and r[1][1] == 0:
                keep = list(trial)
        return [tuple(sorted(keep, key=lambda x: t.col(x).ordinal))] if len(keep) >= 2 else []

    async def _whole_row_duplicates(self, t: TableSchema) -> None:
        """Нет ни одного уникального набора колонок: возможно, строки целиком повторяются (повторная выгрузка). Один запрос."""
        prof = self.prof[t.name]
        n = prof.n
        if n < 2 or any(c.family in ("json", "bin", "other") for c in t.columns):
            return
        row = (
            await self.q(
                f"select count(*) as n, (select count(*) from (select distinct * from {prof.src}) d) as dn from {prof.src}"
            )
        )[0]
        dup = int(row["n"]) - int(row["dn"])
        if dup <= 0:
            return
        after = await self._key_after_dedup(t, prof, int(row["dn"]))
        fact = _mk(
            t.name,
            FactKind.TABLE,
            ["duplicate_rows"],
            M("table_duplicates", dup=dup, rows=int(row["n"])),
            {F.DUPLICATE_ROWS: dup, F.ROWS: int(row["n"]), F.DISTINCT_ROWS: int(row["dn"]), F.SAMPLE: prof.sample, **after},
            FactStatus.ASSUMED if prof.sample else FactStatus.VERIFIED,
            [{"by": "data", "check": "distinct_rows", "rows": int(row["n"]), "distinct": int(row["dn"]), "sample": prof.sample}],
            True,
        )
        self.out[t.name].facts.append(fact)
        self._ask(
            "duplicate_rows", t.name,
            M("q_duplicates", t=self.sn(t.name), dup=dup, rows=int(row["n"])),
            [
                Opt("dedupe", M("opt_dup_remove"), (edit(fact.id, {F.DUPLICATES_POLICY: "count_once"}),), decision=M("dec_dups_once", t=self.sn(t.name))),
                Opt("keep", M("opt_dup_keep"), (edit(fact.id, {F.DUPLICATES_POLICY: "count_all"}),), decision=M("dec_dups_all", t=self.sn(t.name))),
            ],
            M("aff_duplicates", t=self.sn(t.name)),
            M("why_duplicates_in", t=self.sn(t.name), dup=dup, rows=int(row["n"])),
            88 + min(dup / n, 0.1) * 100,
            (fact.id,),
            t.name,
        )

    def _choose_grain(
        self, t: TableSchema, found: list[tuple[str, ...]], declared: dict[tuple[str, ...], str]
    ) -> tuple[str, ...]:
        def score(cols: tuple[str, ...]) -> tuple[int, int, int, int]:
            return (
                0 if declared.get(cols) == "primary key" else 1,
                0 if (cols in declared or any(_ID_NAME.search(c) for c in cols)) else 1,
                len(cols),
                min(t.col(c).ordinal for c in cols),
            )

        return min(found, key=score)

    def _composite_candidates(self, t: TableSchema, prof: TableProf) -> list[tuple[str, ...]]:
        n = prof.n
        cols = [
            c for c in t.columns if c.family in _COMPOSITE_FAMILIES and prof.cols[c.name].nn == n and (prof.cols[c.name].nd or 0) >= 2
        ]
        nd = {c.name: prof.cols[c.name].nd or 1 for c in cols}
        out: list[tuple[float, tuple[str, ...]]] = []
        for size in range(2, self.cfg.max_key_columns + 1):
            for combo in itertools.combinations(cols, size):
                prod = 1
                for c in combo:
                    prod *= nd[c.name]
                if prod < n:
                    continue  # столько разных сочетаний просто нет
                out.append((prod / n, tuple(c.name for c in combo)))
        out.sort(key=lambda x: (len(x[1]), x[0], x[1]))  # сначала короткие, потом самые «плотные»
        return [c for _, c in out]

    async def _unique_batch(
        self, t: TableSchema, sets: list[tuple[str, ...]]
    ) -> list[tuple[tuple[str, ...], tuple[int, int]]]:
        """Число разных сочетаний и строк с пустыми. На большой таблице сначала начало: повтор в нём уже доказывает, что набор не ключ
        (возвращается (-1, 0)), и вся таблица читается только ради оставшихся."""
        prof = self.prof[t.name]
        res: list[tuple[tuple[str, ...], tuple[int, int]]] = []
        if sets and prof.n > self.cfg.probe_from and not prof.sample:
            head = f"(select * from {prof.src} limit {self.cfg.probe_rows}) h"
            alive: list[tuple[str, ...]] = []
            for cols, (nd, nulls) in await self._unique_counts(head, sets):
                if nd == min(prof.n, self.cfg.probe_rows) and nulls == 0:
                    alive.append(cols)
                else:
                    res.append((cols, (-1, 0)))
            sets = alive
        return res + await self._unique_counts(prof.src, sets)

    async def _unique_counts(self, src: str, sets: list[tuple[str, ...]]) -> list[tuple[tuple[str, ...], tuple[int, int]]]:
        res: list[tuple[tuple[str, ...], tuple[int, int]]] = []
        for chunk in _chunks(sets, 16):
            parts = []
            for i, cols in enumerate(chunk):
                qs = ", ".join(quote_ident(c) for c in cols)
                inner = f"({qs})" if len(cols) > 1 else qs
                nulls = " or ".join(f"{quote_ident(c)} is null" for c in cols)
                parts.append(f"count(distinct {inner}) as d{i}")
                parts.append(f"count(*) filter (where {nulls}) as z{i}")
            row = (await self.q(f"select {', '.join(parts)} from {src}"))[0]
            for i, cols in enumerate(chunk):
                res.append((cols, (row[f"d{i}"], row[f"z{i}"])))
        return res

    # --- даты --------------------------------------------------------------------

    def _date_columns(self, t: TableSchema) -> list[tuple[ColumnSchema, str]]:
        prof = self.prof[t.name]
        out = []
        for c in t.columns:
            cp = prof.cols[c.name]
            share_nn = cp.nn / max(prof.n, 1)
            if c.family in ("date", "ts"):
                out.append((c, "date" if c.family == "date" else "timestamp"))
            elif c.family == "text" and cp.nn and cp.iso_text >= 0.98 * share_nn and cp.iso_text > 0.5:
                out.append((c, "iso_text"))
            elif c.family == "text" and cp.nn and cp.dmy >= 0.98 * share_nn and cp.dmy > 0.5:
                out.append((c, "dmy_text"))
            elif (
                c.family == "text" and cp.nn and cp.iso_text > 0.02 and cp.dmy > 0.02
                and cp.iso_text + cp.dmy >= 0.98 * share_nn and cp.iso_text + cp.dmy > 0.5
            ):
                out.append((c, "mixed_text"))  # часть значений ГГГГ-ММ-ДД, часть ДД.ММ.ГГГГ: одна дата, записанная по-разному
            elif c.family == "text" and cp.nn and cp.month_text >= 0.98 * share_nn and cp.month_text > 0.5:
                out.append((c, "month_text"))  # «ММ/ГГГГ»: месяц и год текстом — дата, а не код из 24 значений
            elif c.family == "int" and cp.nn and cp.ymd >= 0.98 * share_nn and cp.ymd > 0.5 and (cp.nd or 0) > 5:
                out.append((c, "yyyymmdd_int"))
        return out

    async def _exact_maxes(self, t: TableSchema, dcols: list[tuple[ColumnSchema, str]]) -> None:
        """Точный последний день каждой даты таблицы (для «данные по …» и периода по умолчанию в службе). В знания и в выдачу агенту он
        не попадает: там край огрублён (``_show``). Заглушка из далёкого будущего (9999-12-31, год 2099 и дальше) последним днём не
        считается: берём наибольшее значение ниже неё."""
        prof = self.prof[t.name]
        found: dict[str, str] = {}
        stubs: list[tuple[ColumnSchema, str]] = []
        for c, fmt in dcols:
            cp = prof.cols[c.name]
            day = _iso_day(cp.max, fmt) if fmt in ("date", "timestamp", "iso_text", "yyyymmdd_int") else None
            if day is None:
                continue
            if int(day[:4]) >= 2099:
                stubs.append((c, fmt))
            else:
                found[c.name] = day
        for c, fmt in stubs:
            qc = quote_ident(c.name)
            cond = {
                "date": f"{qc} < date '2099-01-01'",
                "timestamp": f"{qc} < timestamp '2099-01-01 00:00:00'",
                "iso_text": f"left({qc}, 10) < '2099-01-01'",
                "yyyymmdd_int": f"{qc} < 20990101",
            }[fmt]
            rows = await self._safe(t.name, "последняя дата без заглушки", self.q(f"select max({qc})::text as m from {prof.src} where {cond}"))
            day = _iso_day(rows[0]["m"], fmt) if rows and rows[0]["m"] else None
            if day is not None:
                found[c.name] = day
        if found:
            self.date_max[t.name] = found

    def _attribute_dates(self, t: TableSchema, dcols: list[tuple[ColumnSchema, str]]) -> set[str]:
        """Дата — свойство объекта, а не момент события: одна строка на объект (единственный ключ), даты разбросаны на десятилетия
        (рождения, основания), на таблицу ссылаются другие. Общий признак, слов «рождения» здесь нет. Лучше не назвать главную дату,
        чем назвать такую."""
        prof = self.prof[t.name]
        single = any(len(k.columns) == 1 and k.verified for k in self.keys.get(t.name, []))
        referenced = any(f.kind is FactKind.RELATION and f.data.get("to") == t.name for o in self.out.values() for f in o.facts)
        if not (single and referenced) or prof.n < 5:
            return set()
        out = set()
        for c, fmt in dcols:
            if fmt not in ("date", "timestamp"):
                continue
            cp = prof.cols[c.name]
            try:
                span = int(str(cp.max)[:4]) - int(str(cp.min)[:4])
            except (TypeError, ValueError):
                continue
            if span >= 18:
                out.add(c.name)
        return out

    def _is_reference(self, t: TableSchema) -> bool:
        """Справочник: на таблицу ссылаются, она сама ни на кого не ссылается и своих мер у неё нет."""
        out = self.out[t.name]
        if any(f.kind is FactKind.RELATION for f in out.facts):
            return False
        parent = t.name in self._weak_parents or any(
            f.kind is FactKind.RELATION and f.data.get("to") == t.name for o in self.out.values() for f in o.facts
        )
        if not parent:
            return False
        prof = self.prof[t.name]
        key_cols = {c for k in self.keys.get(t.name, []) for c in k.columns}
        return not any(
            c.name not in key_cols
            and ((c.family in ("num", "float") and (prof.cols[c.name].nd or 0) > 1) or (c.family == "int" and (prof.cols[c.name].nd or 0) > 20))
            for c in t.columns
        )

    async def _date_edges(self, t: TableSchema, dcols: list[tuple[ColumnSchema, str]]) -> None:
        """Сколько строк лежит на первом и последнем дне и месяце колонки: по этому решаем, насколько точно показать край."""
        prof = self.prof[t.name]
        parts: list[str] = []
        todo = [(c, f) for c, f in dcols if f not in ("dmy_text", "month_text", "mixed_text")]
        for i, (c, fmt) in enumerate(todo):
            qc, src = quote_ident(c.name), prof.src
            for w, agg in (("mn", "min"), ("mx", "max")):
                if fmt in ("date", "timestamp"):
                    day = f"{qc}::date = (select {agg}({qc})::date from {src})"
                    month = f"date_trunc('month', {qc}) = date_trunc('month', (select {agg}({qc}) from {src}))"
                elif fmt == "iso_text":
                    day = f"left({qc}, 10) = (select left({agg}({qc}), 10) from {src})"
                    month = f"left({qc}, 7) = (select left({agg}({qc}), 7) from {src})"
                else:  # yyyymmdd_int
                    day = f"{qc} = (select {agg}({qc}) from {src})"
                    month = f"{qc} / 100 = (select {agg}({qc}) / 100 from {src})"
                parts += [f"count(*) filter (where {day}) as {w}d{i}", f"count(*) filter (where {month}) as {w}m{i}"]
        row = (await self.q(f"select {', '.join(parts)} from {prof.src}"))[0] if parts else {}
        for i, (c, fmt) in enumerate(todo):
            cp = prof.cols[c.name]
            cp.min_show = _show(cp.min, row.get(f"mnd{i}"), row.get(f"mnm{i}"), fmt)
            cp.max_show = _show(cp.max, row.get(f"mxd{i}"), row.get(f"mxm{i}"), fmt)

    async def _dates(self, t: TableSchema) -> None:
        prof, out = self.prof[t.name], self.out[t.name]
        dcols = self._date_columns(t)
        if not dcols or prof.n == 0:
            return
        await self._date_edges(t, dcols)
        await self._exact_maxes(t, dcols)
        pinfo = self.periods.get(t.name) or {}
        pcols = {pinfo["from"], pinfo["to"]} if pinfo else set()  # пара «с … по …»: не соперники главной даты
        mcols = [(c, f) for c, f in dcols if c.name not in pcols]
        not_period = self._attribute_dates(t, mcols)  # даты-свойства объекта: рождения, основания; период отчёта по ним не считают
        mcols = [(c, f) for c, f in mcols if c.name not in not_period]
        order: dict[tuple[str, str], tuple[int, int]] = {}
        real = [c for c, f in dcols if f in ("date", "timestamp")][:4]
        pairs = list(itertools.permutations(real, 2))
        if pairs:
            parts = []
            for i, (a, b) in enumerate(pairs):
                qa, qb = quote_ident(a.name), quote_ident(b.name)
                parts.append(f"count(*) filter (where {qa} <= {qb}) as le{i}")
                parts.append(f"count(*) filter (where {qa} is not null and {qb} is not null) as bt{i}")
            row = (await self.q(f"select {', '.join(parts)} from {prof.src}"))[0]
            for i, (a, b) in enumerate(pairs):
                order[(a.name, b.name)] = (row[f"le{i}"], row[f"bt{i}"])
        scores: dict[str, float] = {}
        notes: dict[str, list[str]] = {}
        for c, fmt in dcols:
            cp = prof.cols[c.name]
            s, nt = 0.0, []
            if cp.nn == prof.n:
                s += 2
                nt.append("заполнена везде")
            else:
                nt.append(f"пустых {prof.n - cp.nn}")
            if fmt in ("date", "timestamp"):
                s += 0.5
            for (a, b), (le, bt) in order.items():
                if a == c.name and bt and le / bt >= 0.99:
                    s += 1
                    nt.append(f"не позже {b} в {le * 100 // bt}% строк")
            if _ORDER_DATE_NAME.search(c.name):
                s += 0.5
                nt.append("имя похоже на дату события")
            scores[c.name], notes[c.name] = s, nt
        ranked = sorted(mcols, key=lambda cf: (-scores[cf[0].name], cf[0].ordinal))
        by_data = ranked[0][0].name if ranked else None
        main = by_data
        sql_note = ""
        reference = self._is_reference(t)
        if self._sql is not None:
            used = {c.name: self._sql.period_filters.get((t.name, c.name), set()) for c, _ in dcols}
            used = {k: v for k, v in used.items() if v}
            if used:
                pick = max(used, key=lambda k: (len(used[k]), -t.col(k).ordinal))
                main = pick
                files = sorted(used[pick])
                sql_note = M(
                    "why_date_sql" if pick == by_data else "why_date_sql_other",
                    files=len(files), names=", ".join(files[:3]), pick=pick, by_data=by_data,
                )
        several = len(mcols) > 1
        fids = []
        spans: dict[str, str] = {}
        for c, fmt in dcols:
            cp = prof.cols[c.name]
            role = "main" if (c.name == main and not reference and c.name not in not_period) else "other"
            if c.name in pcols:
                role = "valid_from" if c.name == pinfo["from"] else "valid_to"
            # текст ДД.ММ.ГГГГ сравнивать по буквам нельзя; край диапазона — одна запись, показываем год, если на нём мало строк
            lo, hi = (None, None) if fmt in ("dmy_text", "month_text", "mixed_text") else (cp.min_show, cp.max_show)
            data: dict[str, Any] = {"column": c.name, "role": role, "format": fmt, "min": lo, "max": hi}
            # часовой пояс: timestamptz хранится в UTC; у остальных пояс неизвестен (дата без времени поясом не сдвигается)
            data["timezone"] = "utc_stored" if "with time zone" in c.type else "unknown"
            if role in ("valid_from", "valid_to"):
                other = pinfo["to"] if role == "valid_from" else pinfo["from"]
                data.update(pair=other, open_end=pinfo["open_end"], end_inclusive=pinfo["end_inclusive"])
            elif c.name in (self.event_pairs.get(t.name) or {}) and role == "other":
                data["pair"] = self.event_pairs[t.name][c.name]  # конец события с длительностью: не период действия
            span = f" ({lo} … {hi})" if lo else ""
            spans[c.name] = span
            if role == "valid_from":
                text = M("date_from", col=c.name, pair=data["pair"], span=span)
            elif role == "valid_to":
                oe = pinfo["open_end"]
                op = M("date_open_now") if oe is None else M("date_open_stub", value=oe) if oe != "none" else ""
                text = M("date_to", col=c.name, pair=data["pair"], span=span, open=op)
            else:
                note = (
                    M("date_attribute_note") if c.name in not_period
                    else M("date_reference_note") if reference and role in ("main", "other") else ""
                )
                if role == "other" and data.get("pair"):
                    text = M("date_other_event", col=c.name, pair=data["pair"], span=span, note=note)
                else:
                    text = M("date_main" if role == "main" else "date_other", col=c.name, span=span, note=note)
            ev = [{"by": "data", "min": lo, "max": hi, "null_rows": prof.n - cp.nn, "rows": prof.n, "sample": prof.sample}]
            if self._sql is not None and self._sql.period_filters.get((t.name, c.name)):
                ev.append({"by": "sql_file", "period_filter_files": sorted(self._sql.period_filters[(t.name, c.name)])[:5]})
            f = _mk(t.name, FactKind.DATE, [c.name], text, data, FactStatus.ASSUMED, ev, affects=several and role == "main")
            out.facts.append(f)
            fids.append(f.id)
        if several and not reference:
            dcols = mcols
            why = "; ".join(f"{c.name}: " + ", ".join(notes[c.name]) for c, _ in dcols)
            gap = scores[ranked[0][0].name] - scores[ranked[1][0].name]
            # человеку: одно-два предложения; полный разбор (и баллы) остаётся в доказательствах фактов
            mp = prof.cols[main]
            if sql_note:
                human = sql_note
            elif mp.nn == prof.n:
                human = M("why_date_full", main=main)
            else:
                human = M("why_date_nulls", main=main, p=(prof.n - mp.nn) * 100 / prof.n)
            gaps = [
                M("why_date_gap", col=c.name, p=(prof.n - prof.cols[c.name].nn) * 100 / prof.n)
                for c, _ in dcols
                if c.name != main and prof.cols[c.name].nn < prof.n
            ][:3]
            basis = M("why_date", head=human, gaps=(M("why_date_gaps", list=gaps) if gaps else ""))
            signals = {"by": "data", "choice_signals": why, "chosen": main}
            out.facts[:] = [
                dataclasses.replace(x, evidence=(*x.evidence, signals)) if x.id in fids else x for x in out.facts
            ]
            date_fid = {c.name: fact_id(t.name, FactKind.DATE, [c.name]) for c, _ in dcols}
            by_end = sorted((c.name for c, _ in dcols), key=lambda n: str(prof.cols[n].max or ""))  # пояснение к варианту: более ранняя или более поздняя дата
            date_rank = {n: ("mid" if len(by_end) < 2 or 0 < i < len(by_end) - 1 else "first" if i == 0 else "last") for i, n in enumerate(by_end)}
            self._ask(
                "main_date", t.name,
                M("q_date", t=self.sn(t.name), cols=", ".join(c.name for c, _ in dcols)),
                [
                    Opt(
                        f"date:{c.name}", M("opt_date_" + date_rank[c.name], col=c.name, span=spans[c.name]),
                        (edit(date_fid[c.name], {"role": "main"}, M("date_main", col=c.name, span=spans[c.name], note=""), True),),
                        decision=M("dec_main_date", t=self.sn(t.name), col=c.name),
                    )
                    for c, _ in dcols
                ],
                M("aff_period_any", t=self.sn(t.name)),
                basis,
                55 + 40 * min(math.log10(max(prof.n, 10)) / 5, 1) + (5 if (gap < 1 and not sql_note) else 0),
                tuple(fids),
                t.name,
            )

    # --- коды --------------------------------------------------------------------

    async def _codes(self, t: TableSchema) -> None:
        prof, out = self.prof[t.name], self.out[t.name]
        dates = {c.name for c, _ in self._date_columns(t)}
        grain = next((f for f in out.facts if f.kind is FactKind.GRAIN), None)
        # колонки ключа не коды; но колонка запасного составного ключа (случайно уникального) кодом быть может
        key_cols = {c for k in self.keys.get(t.name, []) if len(k.columns) == 1 for c in k.columns} | set(
            grain.data["columns"] if grain else ()
        )
        ref_cols = {c for f in out.facts if f.kind is FactKind.RELATION for c in f.data["from"]}
        for c in t.columns:
            cp = prof.cols[c.name]
            if cp.top is None or c.name in dates or c.name in key_cols or c.name in ref_cols or not cp.nd:
                continue
            if c.family == "text" and self._currency_values(cp):
                continue  # это валюта: отдельное знание
            if cp.nd < 2 or cp.nd > (30 if c.family == "text" else 12):
                continue
            if c.family == "int" and prof.n and cp.nd / prof.n > 0.2:
                continue
            by_comment = bool(c.comment and c.comment.strip())
            if c.family == "int" and not by_comment:
                # число с несколькими значениями — количество, балл, порядковый номер, численность: справочником его называют
                # только с доказательством (таблица-справочник и текстовая расшифровка ищутся отдельно, комментарий — здесь)
                self.report.setdefault("skipped_low_cardinality_int", []).append(f"{t.name}.{c.name}")
                continue
            shown, hidden = _frequent(cp.top)
            counts = dict(shown)
            if shown:
                body = ", ".join(f"{v} ({k})" if cp.nd <= 12 else f"{v}" for v, k in shown)
                tail = M("code_values_tail", hidden=hidden, min=MIN_ROWS) if hidden else ""
                text = M("code_values", col=c.name, nd=cp.nd, body=body, tail=tail)
            else:
                text = M("code_hidden_all", col=c.name, nd=cp.nd, min=MIN_ROWS)
            out.facts.append(
                _mk(
                    t.name,
                    FactKind.CODE,
                    [c.name],
                    text,
                    {"column": c.name, "values": {v: "" for v in counts}, "counts": counts, "distinct": cp.nd, "rare_values": hidden},
                    FactStatus.ASSUMED,
                    [{"by": "data", "distinct": cp.nd, "rows": prof.n, "sample": prof.sample}]
                    + ([{"by": "comment", "hint": c.comment}] if by_comment and c.family == "int" else []),
                )
            )

    # --- справочник кодов --------------------------------------------------------

    async def _code_dictionaries(self) -> None:
        """Таблица вида (``таблица.колонка``, код, расшифровка): по данным находим, какие колонки она расшифровывает."""
        by_bare: dict[str, list[str]] = defaultdict(list)
        for tn in self.schema:
            by_bare[tn.rsplit(".", 1)[-1]].append(tn)
        for d in self.schema.values():
            prof = self.prof.get(d.name)
            if prof is None or prof.sample or not 0 < prof.n <= 5000:
                continue
            for a in d.columns:
                cp = prof.cols[a.name]
                if a.family != "text" or cp.top is None or not cp.nd or cp.nd > 40:
                    continue
                targets: dict[str, tuple[str, str]] = {}
                for v, _ in cp.top:
                    m = re.fullmatch(r"(?:(\w+)\.)?(\w+)\.(\w+)", v or "")
                    if not m:
                        break
                    schema, tname, col = m.groups()
                    full = f"{schema}.{tname}" if schema else (by_bare.get(tname, [None])[0] if len(by_bare.get(tname, [])) == 1 else None)
                    if full not in self.schema or col not in {c.name for c in self.schema[full].columns}:
                        break
                    targets[v] = (full, col)
                else:
                    if not targets:
                        continue
                    others = [c for c in d.columns if c.name != a.name]
                    kc = next((c for c in others if c.family in ("int", "text") and c.name != a.name and _ID_NAME.search(c.name)), None) or next(
                        (c for c in others if c.family == "int"), None
                    )
                    lc = next((c for c in others if c.family == "text" and c is not kc), None)
                    if kc is None or lc is None:
                        continue
                    rows = await self.q(
                        f"select {quote_ident(a.name)}::text as a, {quote_ident(kc.name)}::text as k, {quote_ident(lc.name)}::text as l from {quote_table(d.name)}"
                    )
                    groups: dict[str, dict[str, str]] = defaultdict(dict)
                    for r in rows:
                        groups[r["a"]][r["k"]] = r["l"]
                    for label, mapping in groups.items():
                        full, col = targets[label]
                        self._apply_dictionary(full, col, mapping, d.name, kc.name, lc.name)

    def _apply_dictionary(self, table: str, col: str, mapping: dict[str, str], dtable: str, kcol: str, lcol: str) -> None:
        prof = self.prof.get(table)
        if prof is None:
            return
        cp = prof.cols[col]
        used = {(v if v is not None else "NULL"): k for v, k in (cp.top or [])}
        uncovered_all = [v for v in used if v != "NULL" and v not in mapping]
        complete = cp.top is not None and not uncovered_all
        # показываем расшифровку только тех кодов, которых в таблице-пользователе не меньше MIN_ROWS строк; считаем по ней,
        # а не по справочнику: справочник из 11 строк сам по себе «редкий», а код «Приход» у 3000 строк — нет
        visible = {k: v for k, v in mapping.items() if used.get(k, 0) >= MIN_ROWS}
        hidden = len(mapping) - len(visible)
        uncovered = [v for v in uncovered_all if used[v] >= MIN_ROWS]
        uncovered_rare = len(uncovered_all) - len(uncovered)
        counts = {k: used[k] for k in visible}
        fid = fact_id(table, FactKind.CODE, [col])
        out = self.out[table]
        out.facts = [f for f in out.facts if f.id != fid]
        text = M(
            "code_dict",
            col=col,
            pairs="; ".join(f"{k} — {v}" for k, v in visible.items()),
            hid=(M("code_dict_hid_after" if visible else "code_dict_hid_only", hidden=hidden, min=MIN_ROWS) if hidden else ""),
            unc=(M("code_dict_unc", list=", ".join(uncovered)) if uncovered else ""),
            rare=(M("code_dict_rare", n=uncovered_rare) if uncovered_rare else ""),
        )
        out.facts.append(
            _mk(
                table,
                FactKind.CODE,
                [col],
                text,
                {"column": col, "values": visible, "counts": counts, "distinct": cp.nd, "dictionary": dtable, "rare_values": hidden},
                FactStatus.VERIFIED if complete and not prof.sample else FactStatus.ASSUMED,
                [
                    {
                        "by": "data",
                        "dictionary": dtable,
                        "code_column": kcol,
                        "label_column": lcol,
                        "uncovered": uncovered,
                        "uncovered_rare": uncovered_rare,
                        "sample": prof.sample,
                    }
                ],
            )
        )

    # --- валюта ------------------------------------------------------------------

    def _currency_values(self, cp: ColProf) -> bool:
        if not cp.top or not cp.nd or cp.nd > 40:
            return False
        vals = [(v, k) for v, k in cp.top if v is not None]
        rows = sum(k for _, k in vals)
        if not rows or len(vals) != cp.nd:
            return False
        return sum(k for v, k in vals if v in ISO_CURRENCIES) / rows >= 0.95

    async def _units(self, t: TableSchema) -> None:
        prof, out = self.prof[t.name], self.out[t.name]
        cur = [c for c in t.columns if c.family == "text" and self._currency_values(prof.cols[c.name])]
        if not cur:
            return
        key_cols = {c for k in self.keys.get(t.name, []) for c in k.columns}
        fk_cols = {c for f in out.facts if f.kind is FactKind.RELATION for c in f.data["from"]}
        money = [
            c
            for c in t.columns
            if c.family in ("num", "float")
            and c.name not in key_cols
            and c.name not in fk_cols
            and (_MONEY_NAME.search(c.name) or c.scale == 2)
        ]
        if not money:
            return
        c = cur[0]
        values_all = [v for v, _ in (prof.cols[c.name].top or []) if v is not None]
        values, hidden_cur = _frequent(prof.cols[c.name].top)
        values = [v for v, _ in values if v != "NULL"]
        hidden_cur = len(values_all) - len(values)
        shown_cur = M("currency_shown", values=", ".join(values), hid=(M("currency_hid", hidden=hidden_cur) if hidden_cur else ""))
        fids = []
        for m in money:
            f = _mk(
                t.name,
                FactKind.UNIT,
                [m.name],
                M("unit_currency", col=m.name, cur=c.name, shown=shown_cur),
                {"column": m.name, "unit_column": c.name, "values": values},
                FactStatus.ASSUMED,
                [
                    {"by": "data", "unit_column": c.name, "distinct_units": len(values_all), "rows": prof.n, "sample": prof.sample},
                    {"by": "name" if _MONEY_NAME.search(m.name) else "type", "hint": m.type},
                ],
                affects=len(values_all) > 1,
            )
            out.facts.append(f)
            fids.append(f.id)
        if len(values_all) > 1:
            self._ask(
                "currency", t.name,
                M("q_currency", cols=", ".join(m.name for m in money), t=self.sn(t.name), k=len(values_all), shown=shown_cur),
                [
                    Opt("each", M("opt_cur_each"), tuple(edit(fid, {F.CURRENCY_POLICY: "separate"}) for fid in fids),
                        decision=M("dec_cur_each", cols=", ".join(m.name for m in money))),
                    Opt("convert", M("opt_cur_convert"), tuple(edit(fid, {F.CURRENCY_POLICY: "convert"}) for fid in fids),
                        decision=M("dec_cur_convert", cols=", ".join(m.name for m in money))),
                    Opt("as_is", M("opt_cur_asis"), tuple(edit(fid, {F.CURRENCY_POLICY: "as_is"}) for fid in fids),
                        decision=M("dec_cur_asis", cols=", ".join(m.name for m in money))),
                ],
                M("aff_any_total", cols=", ".join(m.name for m in money)),
                M("why_currency", cur=c.name),
                100,
                tuple(fids),
                t.name,
            )

    # --- остатки -----------------------------------------------------------------

    async def _stock(self, t: TableSchema) -> None:
        prof, out = self.prof[t.name], self.out[t.name]
        n = prof.n
        grain = next((f for f in out.facts if f.kind is FactKind.GRAIN), None)
        dates = {c.name for c, f in self._date_columns(t) if f in ("date", "timestamp", "yyyymmdd_int")}
        key_cols = self._core_key_cols(t)
        fk_cols = {c for f in out.facts if f.kind is FactKind.RELATION for c in f.data["from"]}
        measures = [
            c
            for c in t.columns
            if c.family in ("num", "int", "float")
            and c.name not in key_cols
            and c.name not in dates
            and c.name not in fk_cols
            and not _SURROGATE.search(c.name)
            and not (c.family == "int" and prof.cols[c.name].nd == n)
        ]
        all_measures = measures
        gcols = list(grain.data["columns"]) if grain is not None else []
        rates_table = any(c in dates for c in gcols) and any(
            t.col(c).family == "text" and self._currency_values(prof.cols[c]) for c in gcols if c not in dates
        )
        priced = [c for c in measures if _PRICE_NAME.search(c.name)] if not rates_table else []
        for c in priced:
            out.facts.append(
                _mk(
                    t.name,
                    FactKind.MEASURE,
                    [c.name, "price"],
                    M("measure_price", col=c.name),
                    {"name": c.name, "sql": c.name, "table": t.name, "additive": "нет"},
                    FactStatus.ASSUMED,
                    [{"by": "name", "hint": c.name}],
                    affects=True,
                )
            )
        measures = [c for c in measures if c not in priced]
        if not (measures or priced) or not n:
            return
        grid = None
        dcol = None
        if grain is not None:
            gc = list(grain.data["columns"])
            dd = [c for c in gc if c in dates]
            rest = [c for c in gc if c not in dates]
            cur_in_grain = [c for c in rest if t.col(c).family == "text" and self._currency_values(prof.cols[c])]
            if dd and cur_in_grain:
                # курсы: (дата, валюта) -> число. Это не остатки и не суммируется ни по какой оси
                for c in all_measures:
                    out.facts.append(
                        _mk(
                            t.name,
                            FactKind.MEASURE,
                            [c.name, "rate"],
                            M("measure_rate", col=c.name, date=dd[0], cur=cur_in_grain[0]),
                            {"name": c.name, "sql": c.name, "table": t.name, "date": dd[0], "additive": "нет"},
                            FactStatus.ASSUMED,
                            [{"by": "data", "grain": gc, "currency_column": cur_in_grain[0], "rows": n}],
                            affects=True,
                        )
                    )
                out.facts.append(
                    _mk(t.name, FactKind.TABLE, ["role", "rates"], M("table_rates", date=dd[0]), {"role": "курсы", "date": dd[0]},
                        FactStatus.ASSUMED, [{"by": "data", "grain": gc}])
                )
                return
            if dd and rest:
                dcol = dd[0]
                qs = ", ".join(quote_ident(c) for c in rest)
                inner = f"({qs})" if len(rest) > 1 else qs
                row = (await self.q(f"select count(distinct {inner}) as e from {prof.src}"))[0]
                grid = n / ((prof.cols[dcol].nd or 1) * max(row["e"], 1))
                # две даты — период действия записи (цены, ставки), а не снимки; мало дат — сетку не доказывают
                if len(dates) >= 2 or (prof.cols[dcol].nd or 0) < 4:
                    grid = None
        if self.periods.get(t.name):
            return  # таблица периодов (цена или ставка на срок), а не снимки: значения держатся из-за срока действия
        named = [c for c in measures if _STOCK_NAME.search(c.name)]
        # Одного факта «одна строка на сущность и дату» мало: длительность за день тоже лежит на сетке «дата × сущность».
        # Остаток держится от даты к дате (значение близко к собственному прошлому), поток — нет.
        persist: dict[str, dict[str, float] | None] = {}
        entity = [c for c in (grain.data["columns"] if grain is not None else []) if c not in dates]
        if dcol and entity:
            for c in measures[:8]:
                persist[c.name] = await self._persistence(t, entity, dcol, c.name)
        chosen = []
        notes_stock: dict[str, str] = {}
        for c in measures:
            p = persist.get(c.name)
            persistent = p is not None and (p["corr"] >= 0.7 or p["eq"] >= 0.5)
            if persistent:
                chosen.append(c)
                notes_stock[c.name] = (
                    M("stock_eq", p=p["eq"] * 100) if p["eq"] >= 0.5 else M("stock_corr", corr=p["corr"])
                )
            elif p is None and grid is not None and grid >= 0.7 and c in named:
                chosen.append(c)
                notes_stock[c.name] = M("stock_grid_name")
        if not chosen:
            return
        basis = M(
            "why_stock",
            notes=[M("stock_note", col=k, text=v) for k, v in notes_stock.items()],
            grid=(M("why_stock_grid", p=grid * 100) if grid is not None else ""),
        )
        fids = []
        for c in chosen:
            f = _mk(
                t.name,
                FactKind.MEASURE,
                [c.name, "stock"],
                M("measure_stock", col=c.name, date=dcol),
                {"name": c.name, "sql": f"sum({c.name})", "table": t.name, "date": dcol, "additive": "не по времени"},
                FactStatus.ASSUMED,
                [{"by": "data", "grid_fill": None if grid is None else round(grid, 3), "rows": n, "sample": prof.sample,
                  "persistence": persist.get(c.name)}]
                + ([{"by": "name", "hint": c.name}] if c in named else []),
                affects=True,
            )
            out.facts.append(f)
            fids.append(f.id)
        out.facts.append(
            _mk(
                t.name,
                FactKind.TABLE,
                ["role", "stock"],
                M("table_stock", date=dcol),
                {"role": "остатки", "date": dcol},
                FactStatus.ASSUMED,
                [{"by": "data", "basis": basis}],
                affects=True,
            )
        )
        stock_tab = fact_id(t.name, FactKind.TABLE, ["role", "stock"])
        self._ask(
            "stock_or_flow", t.name,
            M("q_stock", t=self.sn(t.name), cols=", ".join(c.name for c in chosen), date=dcol),
            self._stock_options(t.name, [c.name for c in chosen], fids, stock_tab),
            M("aff_stock", cols=", ".join(c.name for c in chosen)),
            basis,
            85 if grid is not None and grid >= 0.7 else 55,
            tuple(fids),
            t.name,
        )

    def _stock_options(self, table: str, cols: list[str], fids: list[str] | tuple[str, ...], stock_tab: str | None) -> list[Opt]:
        """«Остаток» подтверждает найденное; «оборот» отклоняет остаток и записывает меру, которую по датам складывать можно."""
        flow = [
            add(table, FactKind.MEASURE, [c, "flow"], {"name": c, "sql": c, "table": table, "additive": "да"},
                M("measure_flow", col=c), affects=True)
            for c in cols
        ]
        return [
            Opt("stock", M("opt_stock_stock"), (*(confirm(f) for f in fids), *([confirm(stock_tab)] if stock_tab else [])),
                decision=M("dec_stock", cols=", ".join(cols))),
            Opt("flow", M("opt_stock_flow"), (*(reject(f) for f in fids), *([reject(stock_tab)] if stock_tab else []), *flow),
                decision=M("dec_flow", cols=", ".join(cols))),
        ]

    # --- пустые колонки ----------------------------------------------------------

    def _empty_columns(self, t: TableSchema) -> None:
        prof = self.prof[t.name]
        empty = [c.name for c in t.columns if prof.n > 0 and prof.cols[c.name].nn == 0]
        if not empty:
            return
        self.out[t.name].facts.append(
            _mk(
                t.name,
                FactKind.TABLE,
                ["empty_columns"],
                M("table_empty", rows=prof.n, cols=", ".join(empty)),
                {"empty_columns": empty, "rows": prof.n},
                FactStatus.ASSUMED if prof.sample else FactStatus.VERIFIED,
                [{"by": "data", "rows": prof.n, "null_rows": prof.n, "sample": prof.sample}],
            )
        )

    # --- единицы по имени или комментарию ----------------------------------------

    def _fraction_units(self, t: TableSchema) -> None:
        """Имя или комментарий колонки прямо называют дробную единицу (тиын, копейка, цент): сумма лежит в сотых долях."""
        out = self.out[t.name]
        for c in t.columns:
            if c.family not in ("int", "num", "float"):
                continue
            hit = _FRACTION_NAME.search(c.name) or _FRACTION_NAME.search(c.comment or "")
            if not hit:
                continue
            fid = fact_id(t.name, FactKind.UNIT, [c.name, "scale"])
            where = "name" if _FRACTION_NAME.search(c.name) else "comment"
            ev = {"by": where, "hint": c.name if where == "name" else c.comment}
            existing = next((f for f in out.facts if f.id == fid), None)
            if existing is not None:
                out.facts[out.facts.index(existing)] = Fact(
                    existing.id, existing.table, existing.kind, existing.text, existing.data, existing.status,
                    existing.evidence + (ev,), existing.affects_numbers,
                )
                continue
            fact = _mk(
                t.name,
                FactKind.UNIT,
                [c.name, "scale"],
                M("unit_fraction", col=c.name, where=M("where_name" if where == "name" else "where_comment")),
                {"column": c.name, "unit": "сотая доля основной единицы", "factor": 0.01},
                FactStatus.ASSUMED,
                [ev],
                affects=True,
            )
            out.facts.append(fact)
            self._fraction_asked.setdefault(c.name, []).append((t.name, fact.id, c.comment or c.name))

    def _ask_fraction_units(self) -> None:
        """Один вопрос на имя колонки, а не на каждую таблицу, где оно встретилось (представления и копии повторяют колонку)."""
        for col, items in self._fraction_asked.items():
            tables = ", ".join(t for t, _, _ in items)
            self._ask(
                "fraction_unit", col,
                M("q_fraction", col=col, hint=items[0][2], tables=tables),
                [
                    Opt("div100", M("opt_div100"), tuple(confirm(fid) for _, fid, _ in items), decision=M("dec_div100", col=col)),
                    Opt("plain", M("opt_plain"), tuple(reject(fid) for _, fid, _ in items), decision=M("dec_not_fraction", col=col)),
                ],
                M("aff_fraction", col=col),
                M("why_fraction"),
                88,
                tuple(fid for _, fid, _ in items),
                items[0][0],
            )
        self._fraction_asked = {}

    # --- части одного набора (архив прошлого года) -------------------------------

    async def _siblings(self) -> None:
        """Таблицы одной структуры с непересекающимися периодами дат: итог за период, задевающий обе, нужно собирать из обеих."""
        tabs = [t for t in self.schema.values() if t.kind == "r" and t.name in self.prof and len(t.columns) >= (3 if self._guessing else 4) and self.prof[t.name].n > 1]
        sig: dict[tuple[tuple[str, str], ...], list[TableSchema]] = defaultdict(list)
        for t in tabs:
            sig[tuple(sorted((c.name, c.type) for c in t.columns))].append(t)
        for group in sig.values():
            if len(group) < 2:
                continue
            for i, a in enumerate(group):
                for b in group[i + 1 :]:
                    if any(f.data.get("copy_of") in (a.name, b.name) for f in self.out[a.name].facts + self.out[b.name].facts if f.kind is FactKind.TABLE):
                        continue
                    pa, pb = self.prof[a.name], self.prof[b.name]
                    dcols = [c.name for c, f in self._date_columns(a) if f in ("date", "timestamp")]
                    spans = []
                    for dc in dcols:
                        lo_a, hi_a, lo_b, hi_b = pa.cols[dc].min, pa.cols[dc].max, pb.cols[dc].min, pb.cols[dc].max  # для сравнения; наружу — _edge
                        if None in (lo_a, hi_a, lo_b, hi_b):
                            continue
                        if hi_a < lo_b or hi_b < lo_a:  # периоды не пересекаются (ISO-даты сравниваются как строки)
                            spans.append((dc, lo_a, hi_a, lo_b, hi_b))
                    overlap_rows = 0  # при непересекающихся датах одинаковых строк быть не может
                    if not spans:
                        # даты пересекаются (повторная выгрузка с перекрытием): один запрос на пару — сколько строк целиком есть в обеих
                        if not dcols or any(c.family in ("json", "bin", "other") for c in a.columns):
                            continue
                        r = await self._safe(
                            a.name, "перекрытие выгрузок",
                            self.q(f"select count(*) as k from (select * from {quote_table(a.name)} intersect select * from {quote_table(b.name)}) x"),
                        )
                        overlap_rows = int(r[0]["k"]) if r else 0
                        if overlap_rows < max(1, 0.01 * min(pa.n, pb.n)):
                            continue
                        dc = dcols[0]
                        lo_a, hi_a, lo_b, hi_b = pa.cols[dc].min, pa.cols[dc].max, pb.cols[dc].min, pb.cols[dc].max
                        if None in (lo_a, hi_a, lo_b, hi_b):
                            continue
                    else:
                        dc, lo_a, hi_a, lo_b, hi_b = spans[0]
                    earlier, later = (a, b) if lo_a <= lo_b else (b, a)
                    for me, other in ((a, b), (b, a)):
                        pm, po = (pa, pb) if me is a else (pb, pa)
                        lo, hi = pm.cols[dc].min_show, pm.cols[dc].max_show
                        olo, ohi = po.cols[dc].min_show, po.cols[dc].max_show
                        fact = _mk(
                            me.name,
                            FactKind.TABLE,
                            ["sibling", other.name],
                            M("table_sibling_overlap", other=self.sn(other.name), col=dc, lo=lo, hi=hi, olo=olo, ohi=ohi, k=overlap_rows)
                            if overlap_rows
                            else M("table_sibling", other=self.sn(other.name), col=dc, lo=lo, hi=hi, olo=olo, ohi=ohi),
                            {F.ROLE: F.ROLE_SIBLING, F.SIBLING: other.name, F.DATE_COLUMN: dc, F.PERIOD: [lo, hi], F.SIBLING_PERIOD: [olo, ohi],
                             F.OVERLAP_ROWS: overlap_rows},
                            FactStatus.ASSUMED,
                            [{"by": "data", "same_columns": len(a.columns), "date_column": dc}],
                            affects=True,
                        )
                        self.out[me.name].facts.append(fact)
                    fids = tuple(f.id for me in (a, b) for f in self.out[me.name].facts if f.data.get("sibling") in (a.name, b.name))
                    self._ask(
                        "table_sibling", later.name,
                        M(
                            "q_sibling_overlap" if overlap_rows else "q_sibling", a=self.sn(earlier.name), b=self.sn(later.name), col=dc,
                            alo=self.prof[earlier.name].cols[dc].min_show, ahi=self.prof[earlier.name].cols[dc].max_show,
                            blo=self.prof[later.name].cols[dc].min_show, bhi=self.prof[later.name].cols[dc].max_show, k=overlap_rows,
                        ),
                        [
                            Opt("yes", M("opt_sibling_yes"), tuple(confirm(f) for f in fids),
                                decision=M("dec_sib_yes", a=self.sn(earlier.name), b=self.sn(later.name))),
                            Opt("no", M("opt_sibling_no"), tuple(reject(f) for f in fids),
                                decision=M("dec_sib_no", a=self.sn(earlier.name), b=self.sn(later.name))),
                        ]
                        if not overlap_rows
                        else [
                            Opt("distinct", M("opt_sibling_distinct"), tuple(edit(f, {F.UNION_POLICY: "distinct"}) for f in fids),
                                decision=M("dec_sib_distinct", a=self.sn(earlier.name), b=self.sn(later.name))),
                            Opt("all", M("opt_sibling_all"), tuple(edit(f, {F.UNION_POLICY: "all"}) for f in fids),
                                decision=M("dec_sib_all", a=self.sn(earlier.name), b=self.sn(later.name))),
                            Opt("no", M("opt_sibling_no"), tuple(reject(f) for f in fids),
                                decision=M("dec_sib_no", a=self.sn(earlier.name), b=self.sn(later.name))),
                        ],
                        M("aff_sibling", a=self.sn(earlier.name), b=self.sn(later.name)),
                        M("why_sibling"),
                        85,
                        fids,
                        later.name,
                    )

    # --- справочники с версиями --------------------------------------------------

    async def _grid_ok(self, table: str, entity: list[str], date_col: str) -> bool:
        """Снимки: почти каждая сущность есть на каждой дате (строк не меньше 70% от «даты × сущности»), дат не меньше 3."""
        prof = self.prof[table]
        nd = prof.cols[date_col].nd or 0
        if nd < 3 or not prof.n:
            return False
        e = ", ".join(quote_ident(c) for c in entity)
        inner = f"({e})" if len(entity) > 1 else e
        row = (await self.q(f"select count(distinct {inner}) as e from {prof.src}"))[0]
        return prof.n / (nd * max(row["e"], 1)) >= 0.7

    async def _versioned_relations(self) -> None:
        """Код в справочнике повторяется по периодам действия (ключ «код + дата»): соединение по одному коду размножает строки."""
        sqlj = self._sql.joins if self._sql else {}
        cands: dict[RelKey, dict[str, Any]] = {}
        parents: list[tuple[str, tuple[str, ...], list[str], bool]] = []
        for ptab, keys in self.keys.items():
            P = self.schema[ptab]
            pinfo = self.periods.get(ptab) or {}
            if pinfo and len(pinfo.get("entity") or []) == 1:
                # таблица периодов: сущность и начало найдены по данным, ключ «сущность + начало» может быть и не найден
                parents.append((ptab, tuple(pinfo["entity"]), [pinfo["from"]], True))
                continue
            for k in keys:
                if not k.verified or len(k.columns) < 2:
                    continue
                dated = [c for c in k.columns if P.col(c).family in ("date", "ts")]
                rest = tuple(c for c in k.columns if c not in dated)
                if not dated or len(rest) != 1 or any(len(x) == 1 for x in self._verified_keys(ptab)):
                    continue  # есть и одиночный ключ — «код + дата» это случайный второй ключ
                parents.append((ptab, rest, dated, False))
        for ptab, rest, dated, is_periods in parents:
            if True:
                P = self.schema[ptab]
                pc = P.col(rest[0])
                if pc.family not in ("int", "text"):
                    continue
                # «код повторяется по периодам» — свойство таблицы периодов или снимков; у таблиц измерений и событий код
                # повторяется по другим причинам (много событий на объект), и такая связь была бы ложной
                if not is_periods and not await self._grid_ok(ptab, list(rest), dated[0]):
                    continue
                pprof = self.prof[ptab].cols[rest[0]]
                for ctab, C in self.schema.items():
                    if ctab == ptab or ctab not in self.prof:
                        continue
                    if [(c.name, c.type) for c in C.columns] == [(c.name, c.type) for c in P.columns]:
                        continue  # та же структура: это части одного набора (соседние месяцы), а не родитель и потомок
                    real_parent = {
                        c for f in self.out[ctab].facts if f.kind is FactKind.RELATION and not f.data.get("only_with_date")
                        and f.data.get("to") != ptab for c in f.data["from"]
                    }
                    for cc in C.columns:
                        if cc.family != pc.family:
                            continue
                        cprof = self.prof[ctab].cols[cc.name]
                        if not cprof.nn or not cprof.nd or not _ranges_overlap(cc.family, cprof, pprof):
                            continue
                        if cprof.nd == self.prof[ctab].n and cprof.nn == self.prof[ctab].n:
                            continue  # в своей таблице код уникален: это справочник; верное направление обратное (из периодов в справочник)
                        if cc.name in real_parent:
                            continue  # у кода уже есть настоящий родитель, где он уникален: таблица событий не справочник версий
                        name = self._name_score(cc.name, ptab, rest[0])
                        files: set[str] = set()
                        for j, fs in sqlj.items():
                            if (j.table_a, j.cols_a, j.table_b, j.cols_b) in ((ctab, (cc.name,), ptab, rest), (ptab, rest, ctab, (cc.name,))):
                                files |= fs
                        cands[(ctab, (cc.name,), ptab, rest)] = {"name": name, "sql": files, "dated": dated}
        for (ctab, ccols, ptab, pcols), d in sorted(cands.items()):
            cprof = self.prof[ctab]
            (r,) = await self._match(ctab, "версии справочника", ccols, [(ptab, pcols, None)], unique=False)
            if r is None or not r["nn"]:
                continue
            share = r["m"] / r["nn"]
            pprof = self.prof[ptab]
            coverage = r["md"] / max(pprof.cols[pcols[0]].nd or 1, 1)
            strong = bool(d["sql"] or d["name"] >= 8)
            if share < 0.95 or not strong:
                continue
            versions = pprof.n / max(pprof.cols[pcols[0]].nd or 1, 1)
            dated = d["dated"]
            child_dates = [f"{ctab}.{c.name}" for c, _ in self._date_columns(self.schema[ctab])]
            for f in self.out[ctab].facts:
                if f.kind is FactKind.RELATION:
                    pt = f.data["to"]
                    child_dates += [f"{pt}.{c.name}" for c, _ in self._date_columns(self.schema[pt])]
            # операции, которые ссылаются на ctab (например, движения по товарам): их дата тоже может задавать курс или версию
            for other, o_out in self.out.items():
                if other != ctab and any(f.kind is FactKind.RELATION and f.data["to"] == ctab for f in o_out.facts):
                    child_dates += [f"{other}.{c.name}" for c, _ in self._date_columns(self.schema[other])]
            fact = _mk(
                ctab,
                FactKind.RELATION,
                [*ccols, ptab, *pcols, "versioned"],
                M("rel_versioned", ctab=self.sn(ctab), ccol=ccols[0], ptab=self.sn(ptab), pcol=pcols[0], dated=", ".join(dated), v=round(versions, 1)),
                {
                    "from": list(ccols),
                    "to": ptab,
                    "to_columns": list(pcols),
                    "type": "many_to_many",
                    "matched_share": round(share, 4),
                    "versioned_by": dated,
                    "only_with_date": True,
                    "versions_per_code": round(versions, 2),
                },
                FactStatus.VERIFIED if (strong and not cprof.sample and not pprof.sample) else FactStatus.ASSUMED,
                [
                    {"by": "data", "matched_share": round(share, 4), "rows": r["nn"], "sample": cprof.sample},
                    *([{"by": "sql_file", "files": len(d["sql"]), "names": sorted(d["sql"])[:5]}] if d["sql"] else []),
                    *([{"by": "name", "hint": "имя колонки совпадает"}] if d["name"] >= 8 else []),
                ],
                affects=True,
            )
            self.out[ctab].facts.append(fact)
            is_rates = any(
                c.family == "text" and self._currency_values(self.prof[ptab].cols[c.name]) for c in self.schema[ptab].columns
            )
            at_dates = tuple(dict.fromkeys(d for d in child_dates if d.rsplit(".", 1)[0] != ptab))
            opts = [
                Opt("latest", M("opt_rate_latest" if is_rates else "opt_ver_latest"), (edit(fact.id, {F.VERSION_CHOICE: "latest"}),),
                    decision=M("dec_rate_latest" if is_rates else "dec_ver_latest", ctab=self.sn(ctab), ptab=self.sn(ptab), pcol=pcols[0])),
                *(
                    Opt(
                        f"at:{d}",
                        M("opt_rate_at" if is_rates else "opt_ver_at", col=self.sn(d.rsplit(".", 1)[0]) + "." + d.rsplit(".", 1)[1]),
                        (edit(fact.id, {F.VERSION_CHOICE: "at_date", F.DATE_COLUMN: d}),),
                        decision=M("dec_rate_at" if is_rates else "dec_ver_at", ctab=self.sn(ctab), ptab=self.sn(ptab), pcol=pcols[0],
                                   col=self.sn(d.rsplit(".", 1)[0]) + "." + d.rsplit(".", 1)[1]),
                    )
                    for d in at_dates
                ),
            ]
            self._ask(
                "versioned_join", f"{ctab}->{ptab}",
                M("q_versioned", ptab=self.sn(ptab), pcol=pcols[0], v=round(versions, 1), dated=", ".join(dated), ctab=self.sn(ctab)),
                opts,
                M("aff_versioned", ctab=self.sn(ctab), ptab=self.sn(ptab), pcol=pcols[0], v=round(versions, 1)),
                M("why_versioned" if share < 0.9995 else "why_versioned_all", ctab=self.sn(ctab), ptab=self.sn(ptab), share=share * 100),
                90,
                (fact.id,),
                ctab,
            )

    # --- копии таблиц ------------------------------------------------------------

    async def _copies(self) -> None:
        tabs = [t for t in self.schema.values() if t.kind == "r" and t.name in self.prof and self.keys.get(t.name)]
        budget = 20
        for a in tabs:
            for b in tabs:
                if a is b or self.prof[a.name].n >= self.prof[b.name].n or self.prof[a.name].n == 0:
                    continue
                btypes = {c.name: c.type for c in b.columns}
                common = [c.name for c in a.columns if btypes.get(c.name) == c.type]
                if len(common) < max(2, 0.8 * len(a.columns)):
                    continue
                key = next((k.columns for k in self.keys[a.name] if set(k.columns) <= set(common) and k.verified), None)
                if key is None or key not in self._verified_keys(b.name) or budget <= 0:
                    continue
                budget -= 1
                on = " and ".join(f"y.{quote_ident(c)} = x.{quote_ident(c)}" for c in key)
                rest = [c for c in common if c not in key]
                eq = ""
                if rest:
                    lhs = ", ".join(f"x.{quote_ident(c)}" for c in rest)
                    rhs = ", ".join(f"y.{quote_ident(c)}" for c in rest)
                    eq = f" and ({lhs}) is not distinct from ({rhs})"
                res = await self._safe(
                    a.name,
                    "копия таблицы",
                    self.q(
                        f"select count(*) as n, count(y.{quote_ident(key[0])}) as k, "
                        f"count(*) filter (where y.{quote_ident(key[0])} is not null{eq}) as e "
                        f"from {quote_table(a.name)} x left join {quote_table(b.name)} y on {on}"
                    ),
                )
                if not res:
                    continue
                n, k, e = res[0]["n"], res[0]["k"], res[0]["e"]
                if not n or k / n < 0.95 or e / n < 0.5:
                    continue  # одинаковые номера при разных строках — это не копия (номера подряд повторяются у архивов)
                hint = bool(re.search(r"old|bak|copy|tmp|arch|backup|stary|star", a.name.rsplit(".", 1)[-1], re.I))
                fact = _mk(
                    a.name,
                    FactKind.TABLE,
                    ["copy", b.name],
                    M("table_copy", of=self.sn(b.name), k=k / n * 100, e=e / n * 100),
                    {F.ROLE: F.ROLE_COPY, F.COPY_OF: b.name, F.KEY: list(key), F.KEY_SHARE: round(k / n, 4), F.EQUAL_SHARE: round(e / n, 4), F.OVERLAP_ROWS: int(e), F.ROWS: n, F.OF_ROWS: self.prof[b.name].n},
                    FactStatus.ASSUMED,
                    [{"by": "data", "key_in_other": k, "rows_equal": e, "rows": n}] + ([{"by": "name", "hint": a.name}] if hint else []),
                    affects=True,
                )
                self.out[a.name].facts.append(fact)
                self._ask(
                    "table_copy", a.name,
                    M("q_copy", a=self.sn(a.name), rows=n, b=self.sn(b.name), brows=self.prof[b.name].n, k=k / n * 100, e=e / n * 100),
                    [
                        Opt("copy", M("opt_copy_skip"), (confirm(fact.id),), decision=M("dec_copy", a=self.sn(a.name), b=self.sn(b.name))),
                        Opt("separate", M("opt_copy_use"), (reject(fact.id),), decision=M("dec_not_copy", a=self.sn(a.name), b=self.sn(b.name))),
                    ],
                    M("aff_copy", a=self.sn(a.name), b=self.sn(b.name)),
                    M("why_copy", hint=(M("why_copy_hint") if hint else "")),
                    80,
                    (fact.id,),
                    a.name,
                )

    # --- таблица -----------------------------------------------------------------

    def _table_fact(self, t: TableSchema) -> None:
        prof, out = self.prof[t.name], self.out[t.name]
        role = next((f.data["role"] for f in out.facts if f.kind is FactKind.TABLE and "role" in f.data), None)
        data: dict[str, Any] = {"rows_estimate": prof.n, "sample": prof.sample}
        if role:
            data["role"] = role
        out.facts.insert(
            0,
            _mk(
                t.name,
                FactKind.TABLE,
                ["info"],
                M("table_info", rows=prof.n, tail=(M("by_sample") if prof.sample else "")),
                data,
                FactStatus.ASSUMED if prof.sample else FactStatus.VERIFIED,
                [{"by": "data", "rows": prof.n, "sample": prof.sample}],
            ),
        )

    # --- связи -------------------------------------------------------------------

    @staticmethod
    def _name_score(child: str, parent_table: str, parent_col: str) -> int:
        cn, pn = child.lower().replace("_", ""), parent_col.lower().replace("_", "")
        bare = parent_table.rsplit(".", 1)[-1].lower().replace("_", "")
        score = 0
        if len(bare) >= 3 and cn == bare:
            score += 8
        # «code», «id», «no» есть у десятка таблиц: одинаковое общее слово — не довод
        if child.lower() == parent_col.lower() and pn not in _GENERIC_NAMES and len(pn) >= 3:
            score += 10
        if len(bare) >= 3 and bare in cn and cn != bare:
            rest = cn.replace(bare, "", 1)
            score += 8 if rest in _GENERIC_NAMES else 4
        if pn not in _GENERIC_NAMES and len(pn) >= 3 and cn.endswith(pn) and len(cn) > len(pn):
            score += 2
        # дерево в одной таблице: parent_unit_id → unit_id («родитель», «вышестоящий» и т. п. перед именем ключа)
        m = re.match(r"^(parent|par|up|super|master|owner|родител\w*|предок|вышестоящ\w*)[_ ]?(.+)$", child.lower().replace(" ", "_"), re.I)
        if m and len(pn) >= 3 and m.group(2).replace("_", "") == pn:
            score += 8
        return score

    _GENERIC_WORDS = frozenset({"id", "code", "kod", "key", "no", "num", "nom", "number", "name", "naim", "nazv", "value", "type", "tip",
                                "номер", "код", "ключ", "имя", "название", "тип", "ид"})

    @classmethod
    def _words(cls, name: str) -> set[str]:
        parts = re.split(r"[^0-9A-Za-zА-Яа-яЁё]+|(?<=[a-zа-я])(?=[A-ZА-Я])", name)
        return {w.lower() for w in parts if w and len(w) >= 3 and w.lower() not in cls._GENERIC_WORDS and not w.isdigit()}

    def _share_word(self, ccol: str, ptab: str, pcol: str) -> bool:
        """Общее слово (не «id», «код», «name») в названии колонки и в названии таблицы или ключа справочника: подтипы на любом языке."""
        cw = self._words(ccol)
        pw = self._words(ptab.rsplit(".", 1)[-1]) | self._words(pcol)
        if cw & pw:
            return True
        return any(len(a) >= 4 and len(b) >= 4 and (a.startswith(b[:4]) or b.startswith(a[:4])) for a in cw for b in pw)

    def _core_key_cols(self, t: TableSchema) -> set[str]:
        """Колонки настоящего ключа: одиночные и ключ строки (grain). Случайно уникальные составные наборы не считаются."""
        grain = next((f for f in self.out[t.name].facts if f.kind is FactKind.GRAIN), None)
        return {c for k in self.keys.get(t.name, []) if len(k.columns) == 1 for c in k.columns} | set(
            grain.data["columns"] if grain else ()
        )

    def _verified_keys(self, table: str) -> set[tuple[str, ...]]:
        return {k.columns for k in self.keys.get(table, []) if k.verified}

    async def _relations(self) -> None:
        sqlj = self._sql.joins if self._sql else {}
        cands: dict[RelKey, dict[str, Any]] = {}

        def add(child: str, ccols: tuple[str, ...], parent: str, pcols: tuple[str, ...], **info: Any) -> None:
            d = cands.setdefault((child, ccols, parent, pcols), {"fk": "", "sql": set(), "name": 0, "weak": ""})
            if info.get("weak"):
                d["weak"] = info["weak"]
            if "fk" in info:
                d["fk"] = info["fk"]
            if "sql" in info:
                d["sql"] |= info["sql"]
            if "name" in info:
                d["name"] = max(d["name"], info["name"])

        for tn, t in self.schema.items():
            if tn not in self.prof:
                continue
            for cols, ptab, pcols, cname in t.foreign:
                if ptab in self.prof and tuple(pcols) in self._verified_keys(ptab):
                    add(tn, tuple(cols), ptab, tuple(pcols), fk=cname)
        for ptab in self.keys:
            P = self.schema[ptab]
            for pcols in self._verified_keys(ptab):
                if len(pcols) == 1:
                    pc = P.col(pcols[0])
                    if pc.family not in ("int", "text", "uuid"):
                        continue
                    pprof = self.prof[ptab].cols[pcols[0]]
                    for ctab, C in self.schema.items():
                        if ctab not in self.prof:
                            continue
                        for cc in C.columns:
                            if (ctab, cc.name) == (ptab, pcols[0]) or cc.family != pc.family:
                                continue
                            cprof = self.prof[ctab].cols[cc.name]
                            if not cprof.nn or not cprof.nd or not _ranges_overlap(cc.family, cprof, pprof):
                                continue
                            nscore = self._name_score(cc.name, ptab, pcols[0])
                            weak = self._weak_name(cc.name, ptab, pcols[0])
                            if cprof.nd <= 30 and self.prof[ptab].n >= 10 * cprof.nd and nscore < 8 and not weak:
                                continue  # мало значений на большой справочник: по данным это не ссылка, проверять дорого и незачем
                            add(ctab, (cc.name,), ptab, pcols, name=nscore, weak=weak)
                else:
                    fams = [P.col(c).family for c in pcols]
                    for ctab, C in self.schema.items():
                        if ctab == ptab or ctab not in self.prof:
                            continue
                        cn = {c.name: c for c in C.columns}
                        if all(c in cn and cn[c].family == f for c, f in zip(pcols, fams, strict=True)):
                            add(ctab, tuple(pcols), ptab, tuple(pcols), name=10)
        # соединения из .sql: проверяем и те, чьи значения не пересеклись, — это место возможного противоречия
        for j, fs in sqlj.items():
            for ta, ca, tb, cb in ((j.table_a, j.cols_a, j.table_b, j.cols_b), (j.table_b, j.cols_b, j.table_a, j.cols_a)):
                if ta in self.prof and tb in self.prof and cb in self._verified_keys(tb) and (ta != tb or ca != cb):
                    if all(c in {x.name for x in self.schema[ta].columns} for c in ca):
                        add(ta, ca, tb, cb, sql=fs)
        order = sorted(cands.items(), key=lambda kv: (0 if kv[1]["fk"] else 1, -len(kv[1]["sql"]), -kv[1]["name"], kv[0]))
        if len(order) > self.cfg.relation_budget:
            self.report["budget_cut"].append({"what": "связи", "skipped": len(order) - self.cfg.relation_budget})
            order = order[: self.cfg.relation_budget]
        by_child: dict[tuple[str, tuple[str, ...]], list[tuple[RelKey, dict[str, Any]]]] = defaultdict(list)
        for item in order:
            by_child[item[0][:2]].append(item)
        measured: list[tuple[RelKey, dict[str, Any], dict[str, int]]] = []
        for (ctab, ccols), items in by_child.items():
            self.now = ctab
            found = await self._match(ctab, "связи", ccols, [(key[2], key[3], None) for key, _ in items])
            measured += [(key, d, m) for (key, d), m in zip(items, found, strict=True) if m is not None]
        accepted: list[dict[str, Any]] = []
        for key, d, m in measured:
            ctab, ccols, ptab, pcols = key
            if not m["nn"]:
                continue
            share = m["m"] / m["nn"]
            support = bool(d["fk"] or d["sql"] or d["name"] >= 8)
            label = f"{ctab}.{list(ccols)} -> {ptab}.{list(pcols)}"
            if d["sql"] and share < 0.5 and not d["fk"]:
                self._contradiction(key, d, share)
                continue
            if share < self.cfg.min_share and not d["fk"]:
                if d["name"] >= 8:
                    self.report["false_candidates"].append({"relation": label, "share": round(share, 3), "why": "имя похоже, данные нет"})
                continue
            strong = bool(d["fk"] or d["sql"] or d["name"] >= 8)
            coverage = m["md"] / max(self.prof[ptab].n, 1)
            child_is_key = any(set(k.columns) == set(ccols) for k in self.keys.get(ctab, []))
            # сокращённое имя (довод по имени послабее): колонка названа началом имени справочника или его ключом без
            # служебного окончания; нужно полное совпадение пар, и колонка не мера
            weak_ok = bool(d.get("weak")) and share >= 0.99 and len(ccols) == 1 and not self._is_measure(ctab, ccols[0])
            # малый справочник (до 40 строк): полное вложение значений и общее слово в названиях колонки и таблицы — предположение,
            # хотя на малом числе строк ключ сам по себе мало что доказывает
            small_ok = bool(
                self.prof[ptab].n <= 40 and share >= 0.95 and m["md"] >= 2 and len(ccols) == 1 and not child_is_key
                and not self._is_measure(ctab, ccols[0]) and (d["name"] >= 4 or d.get("weak") or self._share_word(ccols[0], ptab, pcols[0]))
            )
            if not strong and not weak_ok and not small_ok:
                why = ""
                if child_is_key:
                    why = "ключ таблицы совпал с ключом другой: номера подряд пересекаются случайно; нужны имя, внешний ключ или .sql"
                elif m["nd"] <= 30 and self.prof[ptab].n >= 10 * m["nd"]:
                    why = "мало значений на большой справочник: совпадение случайно"
                elif coverage < 0.5 and await self._data_basis(key, share, coverage, m) is None:
                    # малая доля занятого справочника подозрительна только для плотных номеров; у редких номеров и текстов
                    # её нет: там случайное совпадение маловероятно само по себе
                    why = f"используется лишь {round(coverage * 100)}% значений ключа: похоже на случайное совпадение; нужны имя, внешний ключ или .sql"
                if why:
                    rec = {"relation": label, "share": round(share, 3), "coverage": round(coverage, 3), "why": why}
                    self.report["false_candidates"].append(rec)
                    if share >= 0.99 and not child_is_key and coverage >= 0.1 and m["nd"] > 30:
                        self.report.setdefault("weak_relations", []).append(rec)
                    continue
            data_basis: dict[str, Any] | None = None
            if not support:
                # ни внешнего ключа, ни .sql, ни имени. Довод из данных — малая вероятность случайного совпадения, а не доля
                # пар: плотные номера от 1 до N совпадут с любым небольшим числом, редкие номера и тексты — нет
                if weak_ok:
                    data_basis = {"by": "name", "kind": "abbreviation", "hint": d["weak"], "matched_distinct": m["md"], "matched_share": round(share, 4)}
                elif small_ok:
                    data_basis = {"by": "name", "kind": "small_dictionary", "parent_rows": self.prof[ptab].n, "matched_distinct": m["md"],
                                  "matched_share": round(share, 4)}
                else:
                    data_basis = await self._data_basis(key, share, coverage, m)
                if data_basis is None:
                    if share >= 0.99:
                        self._weak_parents.add(ptab)
                    self.report.setdefault("relations_without_basis", []).append(
                        {
                            "relation": label,
                            "share": round(share, 4),
                            "coverage": round(coverage, 3),
                            "why": "довода нет: ни внешнего ключа, ни .sql, ни имени, а совпадение могло быть случайным "
                            "(плотные номера, мера, мало разных значений); в знания не записано",
                        }
                    )
                    continue
            accepted.append({"key": key, "d": d, "m": m, "share": share, "support": support, "coverage": coverage, "data_basis": data_basis})
        # номер уникален в обеих таблицах и «ссылки» идут в обе стороны: оставляем ту, где вложение полнее (часть значений без
        # родителя — довод против), при равенстве — от меньшей таблицы к большей
        by_key = {a["key"]: a for a in accepted}
        drop = set()
        for k, a in by_key.items():
            r = by_key.get((k[2], k[3], k[0], k[1]))
            if r is None or id(a) in drop or id(r) in drop:
                continue
            na, nr = self.prof[k[0]].n, self.prof[k[2]].n
            loser = a if (a["share"], -na) < (r["share"], -nr) else r
            drop.add(id(loser))
        accepted = [a for a in accepted if id(a) not in drop]
        groups: dict[tuple[str, tuple[str, ...]], list[dict[str, Any]]] = defaultdict(list)
        for a in accepted:
            groups[(a["key"][0], a["key"][1])].append(a)
        for (ctab, ccols), grp in groups.items():
            supported = [a for a in grp if a["support"] or a["d"]["name"] >= 8]
            if len(supported) > 1:
                # из подтверждённых оставляем самое сильное: внешний ключ и .sql сильнее имени; при равенстве — вопрос
                strong = [a for a in supported if a["d"]["fk"] or a["d"]["sql"]]
                if strong:
                    supported = strong
                else:
                    top = max(a["d"]["name"] for a in supported)
                    supported = [a for a in supported if a["d"]["name"] == top]
                    if len(supported) > 1:  # при равных именах решают данные: часть значений без родителя — довод против
                        best = max(a["share"] for a in supported)
                        supported = [a for a in supported if a["share"] >= best - 0.02]
                if len(supported) > 1:
                    for a in supported:
                        a["ambiguous"] = True
                    self._ask(
                        "relation_target", f"{ctab}.{','.join(ccols)}",
                        M("q_ambiguous", cols=", ".join(ccols), ctab=self.sn(ctab), tables="; ".join(self.sn(a["key"][2]) for a in supported)),
                        [self._target_opt(a, supported) for a in supported],
                        M("aff_joins_by", cols=", ".join(ccols)),
                        M("why_ambiguous"),
                        75,
                        (),
                        ctab,
                    )
            keep = supported or grp
            if len(grp) > 1 and keep and not any(a["d"]["fk"] for a in keep):
                # подходящих родителей несколько (номер уникален в нескольких таблицах): связь не бывает проверенной; лучший по имени и
                # полноте вложения идёт первым, вопрос человеку называет все
                keep = sorted(keep, key=lambda a: (-a["d"]["name"], -a["share"], -a["coverage"]))
                if supported:
                    for a in keep:
                        a["ambiguous"] = True
                    ranked = keep + [a for a in grp if a not in keep]
                    self._ask(
                        "relation_target", f"{ctab}.{','.join(ccols)}",
                        M("q_ambiguous", cols=", ".join(ccols), ctab=self.sn(ctab), tables="; ".join(self.sn(a["key"][2]) for a in ranked)),
                        [self._target_opt(a, ranked) for a in ranked],
                        M("aff_joins_by", cols=", ".join(ccols)),
                        M("why_ambiguous_best", best=self.sn(keep[0]["key"][2])),
                        75,
                        (),
                        ctab,
                    )
            if len(grp) > 1 and not supported:
                # подходит несколько таблиц, и ни имя, ни внешний ключ, ни .sql не выбирают одну: связь не пишем
                # (verified читают проверки и агент, а предположение «одна из четырёх» хуже, чем ничего)
                names = [a["key"][2] for a in keep]
                self.report["false_candidates"].append(
                    {"relation": f"{ctab}.{list(ccols)}", "why": "подходит к нескольким таблицам без подтверждения: " + ", ".join(names)}
                )
                if len(names) <= 3:
                    self._ask(
                        "relation_target", f"{ctab}.{','.join(ccols)}",
                        M("q_ambiguous_nofk", cols=", ".join(ccols), ctab=self.sn(ctab), tables="; ".join(self.sn(x) for x in names)),
                        [self._target_opt(a, keep) for a in keep],
                        M("aff_joins_by", cols=", ".join(ccols)),
                        M("why_ambiguous_nofk"),
                        75,
                        (),
                        ctab,
                    )
                continue
            elif len(grp) > 1:
                dropped = [a["key"][2] for a in grp if a not in keep]
                if dropped:
                    self.report["false_candidates"].append(
                        {"relation": f"{ctab}.{list(ccols)}", "why": "тоже подходит к " + ", ".join(dropped) + ", но подтверждения нет"}
                    )
            for a in keep:
                self._relation_fact(a)

    async def _match(
        self, ctab: str, step: str, ccols: tuple[str, ...], parents: list[tuple[str, tuple[str, ...], str | None]], *, unique: bool = True
    ) -> list[dict[str, int] | None]:
        """Сколько строк (``m`` из ``nn``) и разных значений (``md`` из ``nd``) колонки нашлось в каждом родителе; ``None`` — не измерено.

        Значения колонки сначала сворачиваются до разных, потом соединяются с ключами родителя. Прежнее ``x in (select …)`` внутри
        ``count(*) filter`` сервер при ключах больше ``work_mem`` перебирал заново для каждой строки: обрыв на 60 с вместо одной секунды.
        ``unique=False`` — у родителя значение повторяется, берутся разные. Третье в ``parents`` — выражение над ``v.k0`` вместо него самого."""
        src = self.prof[ctab].src
        ks = [f"k{i}" for i in range(len(ccols))]
        cols = ", ".join(f"{quote_ident(c)} as {k}" for c, k in zip(ccols, ks, strict=True))
        names = ", ".join(quote_ident(c) for c in ccols)
        some = " and ".join(f"{quote_ident(c)} is not null" for c in ccols)
        head = f"with v as (select {cols}, count(*) as n from {src} where {some} group by {names}) "

        def one(i: int, ptab: str, pcols: tuple[str, ...], expr: str | None) -> str:
            pk = ", ".join(f"{quote_ident(c)} as {k}" for c, k in zip(pcols, ks, strict=True))
            on = f"p.k0 = {expr}" if expr else " and ".join(f"p.{k} = v.{k}" for k in ks)
            there = " and ".join(f"{quote_ident(c)} is not null" for c in pcols)
            return (
                f"select {i} as i, coalesce(sum(v.n), 0)::bigint as nn, coalesce(sum(v.n) filter (where p.k0 is not null), 0)::bigint as m, "
                f"count(*) as nd, count(p.k0) as md from v left join (select {'' if unique else 'distinct '}{pk} from {quote_table(ptab)} where {there}) p on {on}"
            )

        async def ask(part: list[tuple[int, tuple[str, tuple[str, ...], str | None]]]) -> list[dict[str, Any]]:
            return await self.q(head + " union all ".join(one(i, *p) for i, p in part))

        out: list[dict[str, int] | None] = [None] * len(parents)
        for chunk in _chunks(list(enumerate(parents)), 6):
            rows: list[dict[str, Any]] = []
            if len(chunk) > 1:
                try:
                    rows = await ask(chunk)
                except AnalystError:  # один тяжёлый родитель не должен губить остальных: ниже по одному
                    rows = []
            if not rows:
                for x in chunk:
                    rows += await self._safe(ctab, step, ask([x])) or []
            for r in rows:
                out[int(r["i"])] = {k: int(r[k]) for k in ("nn", "m", "nd", "md")}
        return out

    _SERVICE_ENDINGS = ("_id", "_kod", "_code", "_no", "_num", "_nom")
    _TABLE_PREFIXES = ("spr_", "dim_", "ref_", "dir_", "tbl_", "d_", "s_")

    def _weak_name(self, child: str, parent_table: str, parent_col: str) -> str:
        """Сокращённое имя: колонка (не короче трёх букв) совпадает с именем ключа справочника без служебного окончания
        или является началом имени таблицы-справочника. Возвращает пояснение или пустую строку."""
        c = child.lower()
        if len(c) < 3 or c in _GENERIC_NAMES:
            return ""
        stem = parent_col.lower()
        for suf in self._SERVICE_ENDINGS:
            if stem.endswith(suf) and len(stem) > len(suf):
                stem = stem[: -len(suf)]
                break
        if c == stem and stem not in _GENERIC_NAMES and stem != parent_col.lower():
            return f"колонка {child} — имя ключа {parent_col} без служебного окончания"
        bare = parent_table.rsplit(".", 1)[-1].lower()
        names = {bare, *(bare[len(p) :] for p in self._TABLE_PREFIXES if bare.startswith(p) and len(bare) > len(p))}
        if any(n.startswith(c) and n != c for n in names):
            return f"колонка {child} — начало имени таблицы {parent_table.rsplit('.', 1)[-1]}"
        return ""

    def _is_measure(self, table: str, col: str) -> bool:
        """Количество, деньги и прочие меры: по имени и по .sql (сумма или среднее). Ссылкой по имени они не становятся."""
        if _MEASURE_NAME.search(col):
            return True
        if self._sql is not None and any((table, col.lower(), f) in self._sql.aggregates for f in ("sum", "avg")):
            return True
        return self.schema[table].col(col).family in ("num", "float")

    async def _data_basis(self, key: RelKey, share: float, coverage: float, m: dict[str, int]) -> dict[str, Any] | None:
        """Довод из одних данных, когда нет ни внешнего ключа, ни .sql, ни имени.

        Пороги (README): совпало не меньше ``DATA_MIN_SHARE`` строк и не меньше ``DATA_MIN_DISTINCT`` разных значений
        (три совпавших кода ничего не доказывают); колонка не мера (не суммируется в .sql). Для целого справочника:
        либо номера редкие (занято меньше ``DATA_DENSE`` целых в диапазоне ссылающейся колонки), либо справочник
        начинается не с малых чисел (от ``DATA_SMALL_START``): тогда небольшое количество или счётчик в него не попадёт.
        Тексты и uuid подходят, если разных значений достаточно."""
        ctab, ccols, ptab, pcols = key
        if len(ccols) != 1 or len(pcols) != 1 or share < DATA_MIN_SHARE or m["md"] < DATA_MIN_DISTINCT:
            return None
        if self._sql is not None and any((ctab, ccols[0], f) in self._sql.aggregates for f in ("sum", "avg")):
            return None  # колонка-мера ссылкой не бывает
        fam = self.schema[ptab].col(pcols[0]).family
        out: dict[str, Any] = {"by": "data", "matched_distinct": m["md"], "matched_share": round(share, 4), "parent_values": self.prof[ptab].cols[pcols[0]].nd}
        if fam in ("text", "uuid"):
            out["kind"] = "text"
            return out
        pp, cp = self.prof[ptab].cols[pcols[0]], self.prof[ctab].cols[ccols[0]]
        pmin, lo, hi = _num(pp.min, "int"), _num(cp.min, "int"), _num(cp.max, "int")
        if pmin is None or lo is None or hi is None:
            return None
        if pmin >= DATA_SMALL_START:
            out.update(kind="int", parent_min=pmin)
            return out
        rows = await self._safe(
            ctab, "плотность справочника",
            self.q(f"select count(*) as c from {quote_table(ptab)} where {quote_ident(pcols[0])} between {lo} and {hi}"),
        )
        if not rows:
            return None
        density = rows[0]["c"] / max(hi - lo + 1, 1)
        if density >= DATA_DENSE:
            return None
        out.update(kind="int", parent_density=round(density, 3), parent_min=pmin)
        return out

    async def _zero_padded_relations(self) -> None:
        """Номер с ведущими нулями в одной таблице («000457») и без них в другой («457»): «как есть» не совпадает, а с нулями слева
        совпадает. Нули молча не отбрасываем: связь предположение, человеку вопрос «это одни и те же номера?», в знании написано, как
        соединять (``join_hint``). Запросов не больше одного на пару «колонка — ключ»."""
        budget = 30
        linked = {(f.table, c) for o in self.out.values() for f in o.facts if f.kind is FactKind.RELATION for c in f.data["from"]}
        parents: list[tuple[str, str, int]] = []
        for ptab, ks in self.keys.items():
            P = self.schema[ptab]
            for k in ks:
                if len(k.columns) != 1 or not k.verified:
                    continue
                c = P.col(k.columns[0])
                cp = self.prof[ptab].cols[c.name]
                if c.family == "text" and cp.min and cp.max and len(cp.min) == len(cp.max) >= 3 and cp.min.isdigit() and cp.max.isdigit() and cp.min.startswith("0"):
                    parents.append((ptab, c.name, len(cp.min)))
        for ptab, pcol, width in parents:
            for ctab, C in self.schema.items():
                if ctab == ptab or ctab not in self.prof:
                    continue
                for cc in C.columns:
                    cp = self.prof[ctab].cols[cc.name]
                    if (ctab, cc.name) in linked or cc.family not in ("int", "text") or (cp.nd or 0) < 5 or budget <= 0:
                        continue
                    if cc.family == "text" and not (cp.min and cp.max and cp.min.isdigit() and cp.max.isdigit()):
                        continue
                    if cp.min is None or len(str(cp.max)) > width:
                        continue
                    if cp.nd == self.prof[ctab].n:
                        continue  # в своей таблице номер уникален: это ключ, а не ссылка
                    if self._name_score(cc.name, ptab, pcol) < 4:
                        continue  # плотные малые номера совпадают с чем угодно: одних данных мало, нужно ещё и сходство имён
                    if cc.family == "text" and cp.min.startswith("0") and len(cp.min) == width:
                        continue  # нули уже на месте: обычная связь
                    budget -= 1
                    cast = "v.k0::text" if cc.family == "int" else "v.k0"
                    r, raw = await self._match(
                        ctab, "связь через нули слева", (cc.name,), [(ptab, (pcol,), f"lpad({cast}, {width}, '0')"), (ptab, (pcol,), cast)])
                    if r is None or raw is None or not r["nn"]:
                        continue
                    r["raw"] = raw["m"]
                    share = r["m"] / r["nn"]
                    if share < DATA_MIN_SHARE or r["raw"] / r["nn"] >= 0.5:
                        continue
                    if r["md"] < 5 or (r["md"] < DATA_MIN_DISTINCT and r["md"] < 0.9 * (cp.nd or 1)):
                        continue
                    hint = f"lpad({cc.name}::text, {width}, '0') = {pcol}"
                    key = [cc.name, ptab, pcol]
                    fact = _mk(
                        ctab, FactKind.RELATION, key,
                        M("rel_zero", ctab=self.sn(ctab), ccol=cc.name, ptab=self.sn(ptab), pcol=pcol, width=width, p=share * 100, hint=hint),
                        {"from": [cc.name], "to": ptab, "to_columns": [pcol], "type": "many_to_one", "matched_share": round(share, 4),
                         "normalize": "pad_zeros", "pad_to": width, "join_hint": hint},
                        FactStatus.ASSUMED,
                        [{"by": "data", "matched_distinct": r["md"], "matched_share": round(share, 4), "raw_share": round(r["raw"] / r["nn"], 4),
                          "note": "совпадает только после добавления нулей слева"}],
                        True,
                    )
                    self.out[ctab].facts.append(fact)
                    self._ask(
                        "zero_padded_join", f"{ctab}.{cc.name}->{ptab}.{pcol}",
                        M("q_zero", ctab=self.sn(ctab), ccol=cc.name, ptab=self.sn(ptab), pcol=pcol, width=width, p=share * 100),
                        [
                            Opt("same", M("opt_zero_same"),
                                (edit(fact.id, {"person_confirmed": True},
                                      M("rel_zero_confirmed", ctab=self.sn(ctab), ccol=cc.name, ptab=self.sn(ptab), pcol=pcol, hint=hint), True),),
                                decision=M("dec_zero_same", ctab=self.sn(ctab), ccol=cc.name, ptab=self.sn(ptab), pcol=pcol, hint=hint)),
                            Opt("different", M("opt_zero_different"), (reject(fact.id),),
                                decision=M("dec_zero_diff", ctab=self.sn(ctab), ccol=cc.name, ptab=self.sn(ptab), pcol=pcol)),
                        ],
                        M("aff_zero", ctab=self.sn(ctab), ptab=self.sn(ptab)),
                        M("why_zero", p=share * 100, md=r["md"]),
                        89,
                        (fact.id,),
                        ctab,
                    )

    def _parent_key_verified(self, ptab: str, pcols: tuple[str, ...]) -> bool:
        """Связь «проверена» только если ключ родителя проверен. В файлах ключ на малом числе строк или похожий на меру — предположение."""
        if not self._guessing:
            return True
        ks = [k for k in self.keys.get(ptab, []) if set(k.columns) == set(pcols)]
        return not ks or any(k.verified and not k.doubt for k in ks)

    @staticmethod
    def _rel_id(key: RelKey) -> str:
        ctab, ccols, ptab, pcols = key
        return fact_id(ctab, FactKind.RELATION, [*ccols, ptab, *pcols])

    def _target_opt(self, a: dict[str, Any], group: list[dict[str, Any]]) -> Opt:
        """Колонка подходит к нескольким таблицам: выбранная получает подтверждённую связь, остальные кандидаты отклоняются."""
        ctab, ccols, ptab, pcols = a["key"]
        fid = self._rel_id(a["key"])
        chosen = add(
            ctab, FactKind.RELATION, [*ccols, ptab, *pcols],
            {"from": list(ccols), "to": ptab, "to_columns": list(pcols), "type": "many_to_one", "matched_share": round(a["share"], 4)},
            M("rel_chosen", ctab=self.sn(ctab), ccols=", ".join(ccols), ptab=self.sn(ptab), pcols=", ".join(pcols)),
            affects=True,
        )
        others = tuple(reject(self._rel_id(b["key"]), M("dec_rel_other", ctab=self.sn(ctab), ccols=", ".join(ccols), ptab=self.sn(b["key"][2]),
                                                       pcols=", ".join(b["key"][3]))) for b in group if b is not a)
        chosen_text = M("rel_chosen", ctab=self.sn(ctab), ccols=", ".join(ccols), ptab=self.sn(ptab), pcols=", ".join(pcols))
        return Opt(f"table:{ptab}", self.sn(ptab), (chosen, *others), decision=chosen_text)

    def _contradiction(self, key: RelKey, d: dict[str, Any], share: float) -> None:
        ctab, ccols, ptab, pcols = key
        files = sorted(d["sql"])
        self.report["contradictions"].append(
            {"relation": f"{ctab}.{list(ccols)} -> {ptab}.{list(pcols)}", "sql_files": files, "data_share": round(share, 3)}
        )
        rdata = {"from": list(ccols), "to": ptab, "to_columns": list(pcols), "type": "many_to_one", "matched_share": round(share, 4)}
        rp = {"ctab": self.sn(ctab), "ccols": ", ".join(ccols), "ptab": self.sn(ptab), "pcols": ", ".join(pcols)}
        rtext = M("rel_from_sql", ctab=self.sn(ctab), ccols=", ".join(ccols), ptab=self.sn(ptab), pcols=", ".join(pcols))
        self._ask(
            "join_contradiction", f"{ctab}.{','.join(ccols)}->{ptab}.{','.join(pcols)}",
            M("q_contradiction", files=len(files), ctab=self.sn(ctab), ccols=", ".join(ccols), ptab=self.sn(ptab), pcols=", ".join(pcols), p=share * 100),
            [
                Opt("wrong", M("opt_join_wrong"), (add(ctab, FactKind.RELATION, [*ccols, ptab, *pcols], rdata, rtext, rejected=True),),
                    decision=M("dec_join_wrong", **rp)),
                Opt("incomplete", M("opt_data_incomplete"),
                    (add(ctab, FactKind.RELATION, [*ccols, ptab, *pcols], {**rdata, "dangling_policy": "data_gap"}, rtext, affects=True),),
                    decision=M("dec_join_incomplete", **rp)),
                Opt("intended", M("opt_as_intended"),
                    (add(ctab, FactKind.RELATION, [*ccols, ptab, *pcols], {**rdata, "dangling_policy": "intended"}, rtext, affects=True),),
                    decision=M("dec_join_intended", **rp)),
            ],
            M("aff_through_join", names=", ".join(files[:3])),
            M("why_sql_vs_data", names=", ".join(files[:5])),
            65,
            (),
            ctab,
        )

    def _relation_fact(self, a: dict[str, Any]) -> None:
        ctab, ccols, ptab, pcols = a["key"]
        if ctab != ptab and {(c.name, c.type) for c in self.schema[ctab].columns} == {(c.name, c.type) for c in self.schema[ptab].columns}:
            return  # две таблицы одной структуры: части одного набора или копия, а не родитель и потомок (дерево в одной таблице — связь)
        d, m, share = a["d"], a["m"], a["share"]
        cprof = self.prof[ctab]
        child_unique = any(set(k.columns) == set(ccols) for k in self.keys.get(ctab, []))
        dangling = m["nn"] - m["m"]
        ev: list[dict[str, Any]] = [
            {"by": "data", "matched_share": round(share, 4), "rows": m["nn"], "matched": m["m"], "dangling": dangling, "sample": cprof.sample}
        ]
        if d["fk"]:
            ev.append({"by": "constraint", "name": d["fk"]})
        if d["sql"]:
            ev.append({"by": "sql_file", "files": len(d["sql"]), "names": sorted(d["sql"])[:5]})
        if d["name"] >= 4:
            ev.append({"by": "name", "hint": "имя колонки похоже на имя таблицы"})
        if a.get("data_basis"):
            ev.append(a["data_basis"])
        text = (
            M("rel_fact", ctab=self.sn(ctab), ccols=", ".join(ccols), ptab=self.sn(ptab), pcols=", ".join(pcols), p=share * 100,
              dang=(M("rel_dangling", n=dangling) if dangling else ""))
            if dangling
            else M("rel_fact_all", ctab=self.sn(ctab), ccols=", ".join(ccols), ptab=self.sn(ptab), pcols=", ".join(pcols))
        )
        f = _mk(
            ctab,
            FactKind.RELATION,
            [*ccols, ptab, *pcols],
            text,
            {
                "from": list(ccols),
                "to": ptab,
                "to_columns": list(pcols),
                "type": "one_to_one" if child_unique else "many_to_one",
                "matched_share": round(share, 4),
                "dangling_rows": dangling,
            },
            FactStatus.ASSUMED
            if (
                cprof.sample or a.get("ambiguous") or not a["support"] or not self._parent_key_verified(ptab, pcols)
                or (self._guessing and child_unique and not d["fk"] and not d["sql"])  # уникальный номер в обеих: направление неизвестно
            )
            else FactStatus.VERIFIED,
            ev,
            affects=dangling > 0,
        )
        self.out[ctab].facts.append(f)
        if dangling:
            self._ask(
                "dangling_rows", f"{ctab}.{','.join(ccols)}->{ptab}",
                M("q_dangling", ctab=self.sn(ctab), n=dangling, p=dangling / m["nn"] * 100, cols=", ".join(ccols), ptab=self.sn(ptab)),
                [
                    Opt("exclude", M("opt_inner"), (edit(f.id, {F.DANGLING_POLICY: "exclude"}),),
                        decision=M("dec_dang_exclude", ctab=self.sn(ctab), ptab=self.sn(ptab))),
                    Opt("keep", M("opt_left"), (edit(f.id, {F.DANGLING_POLICY: "keep"}),),
                        decision=M("dec_dang_keep", ctab=self.sn(ctab), ptab=self.sn(ptab))),
                    Opt("data_error", M("opt_error"), (edit(f.id, {F.DANGLING_POLICY: "data_error"}),),
                        decision=M("dec_dang_error", ctab=self.sn(ctab), ptab=self.sn(ptab))),
                ],
                M("aff_join", ctab=self.sn(ctab), ptab=self.sn(ptab)),
                M("why_dangling", ptab=self.sn(ptab), m=m["m"], nn=m["nn"], tail=(M("by_sample") if cprof.sample else "")),
                60 + min(dangling / max(m["nn"], 1), 1) * 30,
                (f.id,),
                ctab,
            )

    def _looks_like_state_filter(self, table: str, cond: str, kept: int, n: int) -> bool:
        """Отбор, который вычёркивает меньшинство строк по колонке-признаку (малое число значений, булево, пусто/не пусто):
        так выглядят «не отменено», «не удалено», «проведено». Имён колонок не смотрим."""
        if kept / n < 0.8:
            return False
        cols = (self._sql.filter_cols.get((table, cond), set()) if self._sql else set())
        if not cols:
            return False
        prof = self.prof[table]
        t = self.schema[table]
        low = {c.name.lower() for c in t.columns if c.family == "bool" or (prof.cols[c.name].nd or 99) <= 12}
        nullable = " is null" in cond.lower() or " is not null" in cond.lower()
        return all(c in low for c in cols) or nullable

    # --- .sql: отборы и агрегаты -------------------------------------------------

    async def _sql_rules(self) -> None:
        assert self._sql is not None
        ev = self._sql
        for (table, cond), files in sorted(ev.filters.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            if table not in self.prof or table not in self.out:
                continue
            users = ev.table_files.get(table, set())
            if len(files) < 2:
                # один файл — это сведение о файле (тема запроса), а не правило
                self.report.setdefault("sql_single_file_filters", []).append({"table": table, "condition": cond, "file": sorted(files)[0]})
                continue
            date_names = {c.name.lower() for c, _ in self._date_columns(self.schema[table])}
            is_range = bool(re.search(r"(>=|<=|<|>|\bBETWEEN\b)", cond.replace("<>", "")))
            if ev.filter_cols.get((table, cond)) and ev.filter_cols[(table, cond)] <= date_names and is_range:
                continue  # отбор по дате с константой — период одного отчёта, а не правило
            prof = self.prof[table]
            rows = await self._safe(table, "отбор из .sql", self.q(f"select count(*) filter (where {cond}) as m from {prof.src}"))
            if rows is None:
                continue
            m = rows[0]["m"]
            f = _mk(
                table,
                FactKind.RULE,
                [cond],
                M("rule_sql", files=len(files), users=len(users), cond=cond),
                {"sql_condition": cond, "applies_to": table, "always": False},
                FactStatus.ASSUMED,
                [
                    {"by": "sql_file", "files": len(files), "of": len(users), "names": sorted(files)[:5]},
                    {"by": "data", "matched_rows": m, "rows": prof.n, "sample": prof.sample},
                ],
                affects=True,
            )
            self.out[table].facts.append(f)
            if prof.n and 0 < m < prof.n and self._looks_like_state_filter(table, cond, m, prof.n):
                excluded = prof.n - m
                self._ask(
                    "state_filter", f"{table}|{cond}",
                    M("q_state_filter", t=self.sn(table), users=len(users), cond=cond, files=len(files), p=m / prof.n * 100, excl=excluded),
                    [
                        Opt("always", M("opt_always"), (edit(f.id, {"always": True}),), decision=M("dec_filter_always", cond=cond, t=self.sn(table))),
                        Opt("not_always", M("opt_only_those"), (edit(f.id, {"always": False}),),
                            decision=M("dec_filter_not_always", cond=cond, t=self.sn(table))),
                    ],
                    M("aff_state_filter", t=self.sn(table)),
                    M("why_state_filter", names=", ".join(sorted(files)[:3])),
                    75,
                    (f.id,),
                    table,
                )
            if prof.n and m in (0, prof.n):
                self.report["contradictions"].append({"rule": cond, "table": table, "sql_files": sorted(files), "data_matched_rows": m, "rows": prof.n})
                self._ask(
                    "filter_mismatch", f"{table}|{cond}",
                    M("q_filter_empty" if m == 0 else "q_filter_all", files=len(files), t=self.sn(table), cond=cond),
                    [
                        Opt("wrong", M("opt_filter_wrong"), (reject(f.id),), decision=M("dec_filter_wrong", cond=cond, t=self.sn(table))),
                        Opt("values_changed", M("opt_values_changed"), (edit(f.id, {"values_changed": True}),),
                            decision=M("dec_filter_changed", cond=cond, t=self.sn(table))),
                        Opt("intended", M("opt_as_intended"), (edit(f.id, {"intended": True}),),
                            decision=M("dec_filter_intended", cond=cond, t=self.sn(table))),
                    ],
                    M("aff_filter", t=self.sn(table)),
                    M("why_filter", t=self.sn(table)),
                    70 if m == 0 else 45,
                    (f.id,),
                    table,
                )
        for (table, col, factor), files in sorted(ev.scaled.items(), key=lambda kv: kv[0]):
            if table not in self.out or col not in {c.name for c in self.schema[table].columns}:
                continue
            c = next(c for c in self.schema[table].columns if c.name == col)
            if c.family not in ("int", "num", "float") or any(f.kind is FactKind.UNIT and f.data.get("column") == col and f.data.get("factor") for f in self.out[table].facts):
                continue
            f = _mk(
                table,
                FactKind.UNIT,
                [col, "scale"],
                M("unit_scale_sql", col=col, factor=f"{factor:g}", files=len(files)),
                {"column": col, "unit": f"доля основной единицы, множитель {factor:g}", "factor": factor},
                FactStatus.ASSUMED,
                [{"by": "sql_file", "files": len(files), "names": sorted(files)[:5], "factor": factor}],
                affects=True,
            )
            self.out[table].facts.append(f)
            self._ask(
                "sql_scale", f"{table}.{col}",
                M("q_scale", files=len(files), col=col, t=self.sn(table), factor=f"{factor:g}"),
                [
                    Opt("multiply", M("opt_mult", factor=f"{factor:g}"), (confirm(f.id),), decision=M("dec_mult", col=col, factor=f"{factor:g}")),
                    Opt("plain", M("opt_plain"), (reject(f.id),), decision=M("dec_not_mult", col=col)),
                ],
                M("aff_col", col=col),
                M("why_scale"),
                90,
                (f.id,),
                table,
            )
        for (table, col, func), files in ev.aggregates.items():
            if func not in ("sum", "avg") or table not in self.out:
                continue
            stock = [
                f for f in self.out[table].facts
                if f.kind is FactKind.MEASURE and f.data.get("name") == col and f.data.get("additive") == "не по времени"
            ]
            if stock:
                self.report["contradictions"].append({"measure": f"{table}.{col}", "sql_files": sorted(files), "note": "суммируют остаток"})
                self._ask(
                    "agg_stock", f"{table}.{col}",
                    M("q_agg_stock", files=len(files), func=func, col=col, t=self.sn(table)),
                    [
                        Opt("stock", M("opt_agg_stock"), tuple(confirm(f.id) for f in stock), decision=M("dec_stock", cols=col)),
                        Opt("flow", M("opt_agg_flow"), (*(reject(f.id) for f in stock), *self._stock_options(table, [col], (), None)[1].effects),
                            decision=M("dec_flow", cols=col)),
                    ],
                    M("aff_col_totals", col=col),
                    M("why_agg"),
                    80,
                    tuple(f.id for f in stock),
                    table,
                )


def _iso_day(value: str | None, fmt: str) -> str | None:
    """Первые десять знаков даты как ГГГГ-ММ-ДД, если это настоящая дата."""
    if not value:
        return None
    v = str(value).strip()
    if fmt == "yyyymmdd_int":
        v = f"{v[:4]}-{v[4:6]}-{v[6:8]}" if len(v) >= 8 and v[:8].isdigit() else ""
    v = v[:10]
    try:
        dt_ = datetime.date.fromisoformat(v)
    except ValueError:
        return None
    return dt_.isoformat()


def _frequent(top: list[tuple[str | None, int]] | None) -> tuple[list[tuple[str, int]], int]:
    """Значения, у которых не меньше MIN_ROWS строк, и сколько значений скрыто. NULL считается значением «NULL»."""
    shown = [((v if v is not None else "NULL"), k) for v, k in (top or []) if k >= MIN_ROWS]
    return shown, len(top or []) - len(shown)


def _show(value: str | None, day_n: int | None, month_n: int | None, fmt: str) -> str | None:
    """Первая и последняя дата — это одна или несколько записей. Показываем самое точное, на чём набирается MIN_ROWS строк:
    день, иначе месяц, иначе год."""
    if value is None:
        return None
    v = str(value)
    if fmt == "yyyymmdd_int" and len(v) >= 8:
        v = f"{v[:4]}-{v[4:6]}-{v[6:8]}"
    if day_n is not None and day_n >= MIN_ROWS:
        return v[:10]
    if month_n is not None and month_n >= MIN_ROWS:
        return v[:7]
    return v[:4]


def _chunks(seq: list[Any], size: int):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def _ranges_overlap(fam: str, child: ColProf, parent: ColProf) -> bool:
    if fam == "uuid" or child.min is None or parent.min is None:
        return True
    a, b, c, d = _num(child.min, fam), _num(child.max, fam), _num(parent.min, fam), _num(parent.max, fam)
    if None in (a, b, c, d):
        a, b, c, d = child.min, child.max, parent.min, parent.max
    try:
        return a <= d and b >= c
    except TypeError:
        return True


def _looks_like_identifier(cp: ColProf) -> bool:
    """Текст одинаковой длины с цифрами (ИИН, номер документа), а не имя или название."""
    lo, hi = cp.min, cp.max
    return bool(lo and hi and len(lo) == len(hi) and len(lo) >= 5 and any(ch.isdigit() for ch in lo) and " " not in lo and " " not in hi)
