"""Границы между частями программы.

Здесь только типы и протоколы: никакой работы с базой, моделью и файлами.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import IntEnum, StrEnum
from pathlib import Path
from typing import Any, Protocol

# --- Общие перечисления ---------------------------------------------------------------


class Author(StrEnum):
    USER = "user"
    AGENT = "agent"
    CHECK = "check"  # свой запрос проверки к данным


class SendLevel(IntEnum):
    """Уровень отправки модели. Меньше — строже."""

    SCHEMA = 1
    AGGREGATES = 2
    ROWS = 3


class CheckState(StrEnum):
    CLEAN = "clean"
    NOT_CHECKED = "not_checked"
    WARNING = "warning"
    BLOCKED = "blocked"


_STATE_ORDER = (
    CheckState.CLEAN,
    CheckState.NOT_CHECKED,
    CheckState.WARNING,
    CheckState.BLOCKED,
)


def worst_state(states: Sequence[CheckState]) -> CheckState:
    """Худшее состояние. Пустой список — «не проверено», а не «чисто»."""
    if not states:
        return CheckState.NOT_CHECKED
    return max(states, key=_STATE_ORDER.index)


# --- Запрос и защита ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DateRange:
    """Период. Конец не входит."""

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValueError("конец периода должен быть позже начала")


type ParamValue = DateRange | date | datetime | Decimal | int | str | bool | tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Query:
    """SQL на диалекте источника. Параметры — {{имя}} или {{период.start}}, всегда привязкой."""

    sql: str
    source: str
    author: Author
    params: Mapping[str, ParamValue] = field(default_factory=dict)


class Verdict(StrEnum):
    ALLOW = "allow"
    ASK = "ask"  # решает человек
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class GuardDecision:
    verdict: Verdict
    code: str  # например "ok", "not_select", "multi_statement", "unknown_function", "parse_error"
    message: str = ""
    fix: str = ""
    tables: tuple[str, ...] = ()  # полные имена: схема.таблица
    functions: tuple[str, ...] = ()


class Guard(Protocol):
    """Единственный вход к данным. Не исполняет. Не разобралось — DENY."""

    def decide(self, query: Query) -> GuardDecision: ...


# --- Выполнение и результат -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    type: str  # тип источника как есть: "numeric(18,2)", "date"
    unit: str | None = None
    nullable: bool = True


@dataclass(frozen=True, slots=True)
class Limits:
    seconds: float = 60.0
    rows: int = 1_000_000


@dataclass(frozen=True, slots=True)
class Result:
    """Описание сохранённого результата. Сами строки — в Parquet по пути path."""

    ref: str  # "r-0001"
    query: Query
    columns: tuple[Column, ...]
    rows: int
    truncated: bool
    executed_at: datetime
    duration_ms: int
    fingerprint: str
    path: Path


class ErrorCode(StrEnum):
    DENIED = "denied"
    NEEDS_HUMAN = "needs_human"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    CONNECTION = "connection"
    PERMISSION = "permission"
    SQL = "sql"
    INTERNAL = "internal"


class AnalystError(Exception):
    """Ошибка, понятная человеку и агенту. fix называет одно точное действие."""

    def __init__(
        self, code: ErrorCode, message: str, fix: str = "", *, retryable: bool = False
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix
        self.retryable = retryable


class Executor(Protocol):
    """Выполняет запрос. Сам вызывает Guard и при DENY или ASK бросает AnalystError."""

    async def run(self, query: Query, limits: Limits) -> Result: ...

    async def read(self, ref: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]: ...


# --- Схема и знания -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Table:
    name: str  # схема.таблица
    columns: tuple[Column, ...]
    comment: str = ""
    rows_estimate: int | None = None
    fingerprint: str = ""
    readable: bool = True  # False — у учётной записи нет права читать таблицу


class FactKind(StrEnum):
    TABLE = "table"
    GRAIN = "grain"
    KEY = "key"
    RELATION = "relation"
    DATE = "date"
    UNIT = "unit"
    MEASURE = "measure"
    CODE = "code"
    RULE = "rule"


class FactStatus(StrEnum):
    ASSUMED = "assumed"  # ставит ИИ
    VERIFIED = "verified"  # ставит только проверка на данных
    CONFIRMED = "confirmed"  # ставит только человек
    REJECTED = "rejected"
    STALE = "stale"


@dataclass(frozen=True, slots=True)
class Fact:
    id: str  # "k-014"
    table: str
    kind: FactKind
    text: str
    data: Mapping[str, Any]  # поля зависят от вида знания
    status: FactStatus
    evidence: tuple[Mapping[str, Any], ...] = ()
    affects_numbers: bool = False


class KnowledgeMode(StrEnum):
    """Три условия порога этапа 0."""

    NONE = "none"
    AUTO = "auto"
    CONFIRMED = "confirmed"


class Knowledge(Protocol):
    """В режиме NONE facts() пуст, а tables() по-прежнему отдаёт схему."""

    def tables(self) -> tuple[Table, ...]: ...

    def facts(self, table: str | None = None) -> tuple[Fact, ...]: ...

    def search(self, text: str, limit: int = 20) -> tuple[Fact | Table, ...]: ...


# --- Проверки и паспорт ---------------------------------------------------------------

STAGE0_CHECKS = ("Ч-01", "Ч-02", "Ч-03", "Ч-04", "Ч-05", "Ч-06", "Ч-07", "Ч-08", "Ч-09", "Ч-10", "Ч-12", "Ч-14", "Ч-15")


@dataclass(frozen=True, slots=True)
class Finding:
    id: str  # "Ч-02"
    result: CheckState
    message: str = ""  # для человека: что именно не так
    fix: str = ""  # для агента: одно точное действие
    evidence: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.result is not CheckState.CLEAN and not self.message:
            raise ValueError(f"{self.id}: у итога {self.result} должна быть причина")


@dataclass(frozen=True, slots=True)
class CheckRequest:
    query: Query
    knowledge: Knowledge
    result: Result | None = None  # None — проверка до выполнения
    probe: Executor | None = None  # None — проверки по данным вернут «не проверено»
    seconds: float = 30.0  # общий предел на все запросы проверок


class Checker(Protocol):
    """Возвращает ровно одну находку на каждую проверку из STAGE0_CHECKS."""

    async def check(self, request: CheckRequest) -> tuple[Finding, ...]: ...


class Shape(StrEnum):
    AGGREGATE = "aggregate"  # доказано, что это итоги
    ROWS = "rows"  # не доказано


class ShapeClassifier(Protocol):
    """Можно ли показать результат модели на уровне 2. Сомнение — ROWS."""

    async def classify(self, query: Query, knowledge: Knowledge, probe: Executor) -> Shape: ...


@dataclass(frozen=True, slots=True)
class Passport:
    result: str
    column: str
    unit: str | None
    source: str
    executed_at: datetime
    period: DateRange | None
    period_column: str | None
    filters: tuple[str, ...]
    tables: tuple[str, ...]
    knowledge: tuple[tuple[str, FactStatus], ...]
    assumptions: tuple[str, ...]
    checks: tuple[Finding, ...]
    truncated: bool
    reading: str | None = None  # простыми словами, что посчитано; None — из запроса не выводится

    @property
    def state(self) -> CheckState:
        return worst_state([finding.result for finding in self.checks])


class PassportBuilder(Protocol):
    """Собирает паспорт одной колонки результата. findings — то, что вернул Checker на этот запрос.

    Не удалось разобрать запрос — паспорт всё равно строится, а причина попадает в assumptions.
    """

    def build(
        self,
        result: Result,
        column: str,
        findings: tuple[Finding, ...],
        knowledge: Knowledge,
    ) -> Passport: ...


# --- Ответ агента и ход ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ValueRef:
    result: str
    column: str
    key: Mapping[str, Any] = field(default_factory=dict)  # пусто — в результате одна строка


@dataclass(frozen=True, slots=True)
class AnswerBlock:
    text: str  # "Закупки выросли на {{n1}}"
    refs: Mapping[str, ValueRef]


@dataclass(frozen=True, slots=True)
class AnswerValue:
    """Число, которое приложение само достало по ссылке. Его сравнивает замер."""

    ref: ValueRef
    value: Any
    passport: Passport


@dataclass(frozen=True, slots=True)
class Answer:
    blocks: tuple[AnswerBlock, ...]
    values: tuple[AnswerValue, ...]
    assumptions: tuple[str, ...] = ()
    not_done: tuple[str, ...] = ()
    catalog_only: bool = False  # ответ о составе данных по названиям и описаниям: сами данные не читались
    talk_only: bool = False  # разговор без расчёта (почему так считал, что значит слово): о данных ничего не утверждается


class TurnStatus(StrEnum):
    ANSWERED = "answered"
    DECLINED = "declined"  # честно не сделано, причина в reason
    LIMIT = "limit"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class Usage:
    steps: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    money: Decimal = Decimal(0)
    seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class TurnResult:
    status: TurnStatus
    answer: Answer | None
    reason: str
    usage: Usage
    journal: Path


@dataclass(frozen=True, slots=True)
class TurnLimits:
    steps: int = 30
    tokens: int = 400_000
    money: Decimal = Decimal("0.5")
    seconds: float = 600.0


@dataclass(frozen=True, slots=True)
class Question:
    text: str
    options: tuple[str, ...]
    affects: str  # на что влияет ответ


class Human(Protocol):
    """В командной строке — человек, в замере — заранее записанные ответы."""

    async def answer(self, question: Question) -> str: ...


class AgentRunner(Protocol):
    async def run(
        self,
        task: str,
        *,
        source: str,
        knowledge: KnowledgeMode,
        level: SendLevel,
        human: Human,
        limits: TurnLimits,
    ) -> TurnResult: ...


# --- Модель ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    schema: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ModelReply:
    text: str
    calls: tuple[ToolCall, ...]
    stop_reason: str
    usage: Usage
    # Блоки ответа в виде поставщика (размышления, подписи). Агент их не читает и не меняет,
    # а возвращает в истории как есть: без этого модель теряет ход мысли между вызовами.
    raw: tuple[Mapping[str, Any], ...] = ()


class ModelGateway(Protocol):
    """messages уже прошли политику отправки. Шлюз пишет в журнал всё, что ушло."""

    async def complete(
        self,
        system: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[ToolSpec],
    ) -> ModelReply: ...
