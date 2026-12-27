"""Сборка настоящих частей этапа 0 в одно приложение: защита, выполнение, проверки, паспорт, агент, шлюз.

Один вход для командной строки (`python -m analyst ask`) и для замера (`make` ниже: `python -m bench run --agent analyst.app:make`).

Файл настроек источников: `.local/sources.json` (своей копии, затем основной папки репозитория):

    {"sources": {"имя": {"host": "127.0.0.1", "port": 5540, "database": "bench_clear", "ssl": "disable",
                         "timezone": "Asia/Almaty", "password": {"pg_json": "reader"},
                         "project": "projects/demo"}}}

Пароль в файл не пишется: `{"pg_json": "reader"}` берёт имя и пароль роли из `.local/pg.json` (учебный сервер),
`{"keyring": "имя"}` — из хранилища Windows (`python -m analyst set-password имя`), имя пользователя тогда поле `user`.
`timezone` обязателен: без него границы периода сдвигаются. Источник `bench_*` без записи в файле берётся с учебного
сервера (`pg.json`, роль reader, пояс UTC).

`project` — папка проекта с изученной базой (`python -m analyst.knowledge learn --project <папка> --database <база>`);
относительный путь считается от `.local/` своей копии. Без поля: `.local/projects/<источник>`. Знаний нет — ход не начинается,
человеку говорят, какую команду выполнить. Режимы знаний none, auto и confirmed читает `KnowledgeStore` по этой папке.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from analyst.agent import Agent
from analyst.agent.policy import ensure_level_supported
from analyst.checks import SqlChecker, SqlPassportBuilder
from analyst.checks.shape import SqlShapeClassifier
from analyst.contracts import (
    AnalystError,
    Author,
    Column,
    ErrorCode,
    Fact,
    Human,
    Knowledge,
    KnowledgeMode,
    Limits,
    Query,
    SendLevel,
    Shape,
    ShapeClassifier,
    Table,
    TurnLimits,
    TurnResult,
)
from analyst.guard import SqlGuard
from analyst.knowledge import KnowledgeStore
from analyst.models import AnthropicGateway, ModelConfigError, OpenAICompatGateway
from analyst.sources import PostgresConfig, PostgresExecutor

DB_PASSWORD_SERVICE = "analyst-desktop/source-password"
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_KEY_NAME = "anthropic"


class SettingsError(Exception):
    """Настройки источника неполны или неверны. Текст написан для человека."""


class KnowledgeNotReady(AnalystError):
    def __init__(self, mode: KnowledgeMode) -> None:
        super().__init__(
            ErrorCode.INTERNAL,
            f"Условие знаний «{mode.value}» ещё не подключено: изучение базы готовит ядро.",
            "Запустите с условием none.",
        )


# --- пути и настройки источников ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Paths:
    own: Path  # `.local/` своей копии: результаты и журналы
    shared: Path  # `.local/` основной папки: учебный сервер и пароли

    @property
    def journals(self) -> Path:
        return self.own / "journals"

    @property
    def results(self) -> Path:
        return self.own / "results"


def default_paths() -> Paths:
    repo = Path(__file__).resolve().parents[2]
    own = Path(os.environ["ANALYST_LOCAL"]) if os.environ.get("ANALYST_LOCAL") else repo / ".local"
    if os.environ.get("ANALYST_SHARED_LOCAL"):
        return Paths(own, Path(os.environ["ANALYST_SHARED_LOCAL"]))
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return Paths(own, Path(out).parent / ".local")
    except (OSError, subprocess.CalledProcessError):
        return Paths(own, own)


@dataclass(frozen=True, repr=False)
class SourceSettings:
    name: str
    host: str
    port: int
    database: str
    user: str
    password: str
    ssl: str
    timezone: str
    project: Path | None = None  # папка проекта; None — `.local/projects/<источник>`

    def __repr__(self) -> str:  # пароль не попадает в журнал и трассировку
        return f"SourceSettings(name={self.name!r}, host={self.host!r}, port={self.port}, database={self.database!r}, password=***)"

    def to_config(self) -> PostgresConfig:
        return PostgresConfig(
            host=self.host,
            port=self.port,
            database=self.database,
            user=self.user,
            password=self.password,
            ssl=self.ssl,
            timezone=self.timezone,
        )


def _pg_json_role(paths: Paths, role: str) -> tuple[dict[str, Any], dict[str, str]]:
    path = paths.shared / "pg.json"
    if not path.exists():
        raise SettingsError(f"Нет файла {path}: учебный сервер не создан (scripts/pg.ps1).")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if role not in raw or not isinstance(raw[role], dict):
        raise SettingsError(f"В {path.name} нет роли «{role}».")
    return raw, raw[role]


def load_source_settings(name: str, paths: Paths | None = None) -> SourceSettings:
    paths = paths or default_paths()
    entry: Mapping[str, Any] | None = None
    for base in (paths.own, paths.shared):
        file = base / "sources.json"
        if file.exists():
            try:
                entry = json.loads(file.read_text(encoding="utf-8")).get("sources", {}).get(name)
            except ValueError:
                raise SettingsError(f"Файл {file} не разобран: проверьте JSON.") from None
            if entry is not None:
                break
    if entry is None:
        if name.startswith("bench_"):
            raw, role = _pg_json_role(paths, "reader")
            return SourceSettings(name, raw["host"], int(raw["port"]), name, role["user"], role["password"], "disable", "UTC")
        raise SettingsError(
            f"Источник «{name}» не описан. Добавьте его в {paths.own / 'sources.json'} (образец в analyst/app.py)."
        )
    for field in ("host", "port", "database", "timezone"):
        if field not in entry:
            raise SettingsError(f"У источника «{name}» не задано «{field}»." + (" Часовой пояс нужен явно, например Asia/Almaty." if field == "timezone" else ""))
    secret = entry.get("password")
    if isinstance(secret, str):
        raise SettingsError(f"У источника «{name}» пароль записан в файл настроек. Уберите его и используйте pg_json или keyring.")
    if not isinstance(secret, dict) or len(secret) != 1:
        raise SettingsError(f"У источника «{name}» не сказано, откуда брать пароль: {{\"pg_json\": \"reader\"}} или {{\"keyring\": \"имя\"}}.")
    if "pg_json" in secret:
        _, role = _pg_json_role(paths, str(secret["pg_json"]))
        user, password = role["user"], role["password"]
    elif "keyring" in secret:
        user = entry.get("user")
        if not user:
            raise SettingsError(f"У источника «{name}» не задан «user».")
        password = _keyring_password(str(secret["keyring"]))
    else:
        raise SettingsError(f"У источника «{name}» неизвестный способ получить пароль: {', '.join(secret)}.")
    return SourceSettings(
        name, str(entry["host"]), int(entry["port"]), str(entry["database"]), str(user), password,
        str(entry.get("ssl", "prefer")), str(entry["timezone"]),
        project=(paths.own / entry["project"]) if entry.get("project") else None,
    )


def _keyring_password(key: str) -> str:
    import keyring

    value = keyring.get_password(DB_PASSWORD_SERVICE, key)
    if not value:
        raise SettingsError(f"Пароль «{key}» не задан в хранилище Windows: python -m analyst set-password {key}")
    return value


# --- знания ------------------------------------------------------------------------------------------------------


class KnowledgeMissing(AnalystError):
    def __init__(self, source: str, project: Path) -> None:
        super().__init__(
            ErrorCode.INTERNAL,
            f"По источнику «{source}» нет изученных знаний (папка {project}).",
            f"Изучите базу: python -m analyst.knowledge learn --project {project} --database <база>",
        )


def has_knowledge(project: Path) -> bool:
    return any((project / "knowledge" / "auto").glob("*.json"))


class SchemaKnowledge:
    """Запасной случай условия none без изученной папки проекта: только имена таблиц, колонок и типы."""

    def __init__(self, tables: tuple[Table, ...]) -> None:
        self._tables = tables

    def tables(self) -> tuple[Table, ...]:
        return self._tables

    def facts(self, table: str | None = None) -> tuple[Fact, ...]:
        return ()

    def search(self, text: str, limit: int = 20) -> tuple[Fact | Table, ...]:
        needle = text.lower()
        return tuple(t for t in self._tables if needle in t.name.lower() or any(needle in c.name.lower() for c in t.columns))[:limit]


_SCHEMA_SQL = """select c.table_schema || '.' || c.table_name as tbl, c.column_name as col, c.data_type as typ,
 c.character_maximum_length as len, c.numeric_precision as prec, c.numeric_scale as scale, c.is_nullable as nullable
from information_schema.columns c
where c.table_schema not in ('pg_catalog', 'information_schema') and c.table_schema !~ '^pg_'
order by c.table_schema, c.table_name, c.ordinal_position"""


def _type(row: Mapping[str, Any]) -> str:
    t = str(row["typ"])
    if t == "numeric" and row.get("prec") is not None and row["prec"] != 32:
        return f"numeric({row['prec']},{row['scale'] or 0})"
    if t == "character varying" and row.get("len"):
        return f"varchar({row['len']})"
    return t


async def load_schema(executor: PostgresExecutor, source: str) -> SchemaKnowledge:
    """Схема из information_schema через Executor, то есть через защиту (мимо неё к базе никто не ходит)."""
    result = await executor.run(Query(_SCHEMA_SQL, source, Author.USER), Limits(seconds=30))
    rows = await executor.read(result.ref, 0, max(result.rows, 1))
    tables: dict[str, list[Column]] = {}
    for row in rows:
        tables.setdefault(row["tbl"], []).append(Column(row["col"], _type(row), nullable=row["nullable"] == "YES"))
    return SchemaKnowledge(tuple(Table(name, tuple(cols)) for name, cols in tables.items()))


class AutoShapeClassifier:
    """Классификатор «итоги или строки» всегда читает знания программы (auto), в каком бы условии ни шёл ход.

    Иначе в условии none он не знает ключей и не признаёт итогами ничего, и замер сравнивал бы знания со слепотой.
    Знания, которые видят агент, проверки и модель, от этого не меняются. Нет изученной папки — всё «строки».
    """

    def __init__(self, project_for: Callable[[str], Path], inner: Any | None = None) -> None:
        self._project_for = project_for
        self._inner = inner or SqlShapeClassifier()

    def _knowledge(self, query: Query) -> Knowledge | None:
        project = self._project_for(query.source)
        return KnowledgeStore(project, KnowledgeMode.AUTO) if has_knowledge(project) else None

    async def classify(self, query: Query, knowledge: Knowledge, probe: Any) -> Shape:
        return (await self.explain(query, knowledge, probe))[0]

    async def explain(self, query: Query, knowledge: Knowledge, probe: Any) -> tuple[Shape, str]:
        own = self._knowledge(query)
        if own is None:
            return Shape.ROWS, "нет изученной папки проекта: знаний для доказательства «итоги» нет"
        if hasattr(self._inner, "explain"):
            verdict = await self._inner.explain(query, own, probe)
            return verdict.shape, verdict.reason
        return await self._inner.classify(query, own, probe), ""


KnowledgeProvider = Callable[[str, KnowledgeMode], Knowledge]


class TurnStore(KnowledgeStore):
    """Хранилище, где добавленное агентом (`add_assumed`) живёт только в памяти хода и в `agent.json` не пишется."""

    def _write_agent(self) -> None:
        return None


class StoreProvider:
    """`KnowledgeStore` по папке проекта источника, во всех трёх режимах. Режим none хранилище урезает само.

    `persist_agent=False` (замер): знания, добавленные агентом, не попадают на диск, и следующая попытка их не видит.
    """

    def __init__(self, project_for: Callable[[str], Path], persist_agent: bool = True) -> None:
        self._project_for = project_for
        self._persist = persist_agent

    def has(self, source: str) -> bool:
        return has_knowledge(self._project_for(source))

    def __call__(self, source: str, mode: KnowledgeMode) -> Knowledge:
        project = self._project_for(source)
        if not has_knowledge(project):
            raise KnowledgeMissing(source, project)
        return (KnowledgeStore if self._persist else TurnStore)(project, mode)


# --- приложение --------------------------------------------------------------------------------------------------


class Application:
    """Реализует AgentRunner: на каждый источник свои защита, выполнение, проверки и агент; шлюз общий."""

    def __init__(
        self,
        *,
        gateway: Any,
        paths: Paths | None = None,
        knowledge: KnowledgeProvider | None = None,
        classifier: ShapeClassifier | None = None,
        project_notes: str = "",
        today: Callable[[], date] = date.today,
        observer: Callable[[dict[str, Any]], None] | None = None,
        settings_for: Callable[[str], SourceSettings] | None = None,
        project_for: Callable[[str], Path] | None = None,
        use_classifier: bool = True,
        persist_agent_knowledge: bool = True,
    ) -> None:
        self.paths = paths or default_paths()
        self._gateway = gateway
        self._settings_for = settings_for or (lambda name: load_source_settings(name, self.paths))
        self._project_for = project_for or self._default_project
        self._provider = knowledge or StoreProvider(self._project_for, persist_agent_knowledge)
        self._classifier = classifier if classifier is not None else (AutoShapeClassifier(self._project_for) if use_classifier else None)
        self._notes = project_notes
        self._today = today
        self._observer = observer
        self._agents: dict[str, tuple[PostgresExecutor, Agent]] = {}
        self._fallback: set[str] = set()  # источники без папки проекта (условие none по живой схеме)
        self._lock = asyncio.Lock()  # шлюз привязан к журналу одного хода

    def _default_project(self, source: str) -> Path:
        settings = self._settings_for(source)
        return settings.project or self.paths.own / "projects" / source

    def _agent(self, source: str) -> tuple[PostgresExecutor, Agent]:
        if source not in self._agents:
            settings = self._settings_for(source)
            guard = SqlGuard()
            executor = PostgresExecutor(settings.to_config(), source, self.paths.results / source, guard)

            async def knowledge_for(name: str, mode: KnowledgeMode) -> Knowledge:
                if name in self._fallback:
                    system = PostgresExecutor(settings.to_config(), name, self.paths.results / name / "_system", SqlGuard())
                    return await load_schema(system, name)
                return self._provider(name, mode)

            agent = Agent(
                gateway=self._gateway,
                executor=executor,
                knowledge_for=knowledge_for,
                checker=SqlChecker(guard),
                classifier=self._classifier,
                passports=SqlPassportBuilder(),
                journal_dir=self.paths.journals,
                project_notes=self._notes,
                today=self._today,
                observer=self._observer,
            )
            self._agents[source] = (executor, agent)
        return self._agents[source]

    async def run(
        self,
        task: str,
        *,
        source: str,
        knowledge: KnowledgeMode,
        level: SendLevel,
        human: Human,
        limits: TurnLimits,
    ) -> TurnResult:
        ensure_level_supported(level)
        async with self._lock:
            await self._prepare(source, knowledge)
            _, agent = self._agent(source)
            return await agent.run(task, source=source, knowledge=knowledge, level=level, human=human, limits=limits)

    async def _prepare(self, source: str, mode: KnowledgeMode) -> None:
        """Нет знаний — понятный отказ до вызова модели. Исключение: условие none идёт и без папки проекта, но все
        результаты тогда считаются строками, и человеку это говорят."""
        try:
            self._provider(source, mode)
        except KnowledgeMissing:
            if mode is not KnowledgeMode.NONE or not isinstance(self._provider, StoreProvider):
                raise
            if self._observer:
                self._observer({"kind": "notice", "text": (
                    f"Папки проекта с изученной базой у «{source}» нет: ход идёт по схеме без знаний, "
                    "а все результаты считаются строками (итоги доказать нечем). "
                    f"Изучить: python -m analyst.knowledge learn --project {self._project_for(source)} --database <база>")})
            self._fallback.add(source)

    async def replay(self, path: Path, source: str) -> Any:
        _, agent = self._agent(source)
        return await agent.replay(path)


# --- шлюз и фабрика для замера ------------------------------------------------------------------------------------


def build_gateway(
    *,
    provider: str = "anthropic",
    model: str = DEFAULT_MODEL,
    key_name: str | None = DEFAULT_KEY_NAME,
    base_url: str | None = None,
    effort: str | None = None,
    max_tokens: int = 16000,
    timeout: float = 600.0,
) -> Any:
    if provider == "anthropic":
        return AnthropicGateway(model, key_name=key_name, effort=effort, max_tokens=max_tokens, timeout=timeout)
    if provider == "openai_compat":
        return OpenAICompatGateway(model, base_url=base_url or "", key_name=key_name, max_tokens=max_tokens, timeout=timeout)
    raise ModelConfigError(f"неизвестный поставщик «{provider}»: anthropic или openai_compat")


def make(taskset: Any = None, today: Callable[[], date] | None = None) -> Application:
    """Фабрика для `python -m bench run --agent analyst.app:make`.

    Настройки из окружения: ANALYST_PROVIDER, ANALYST_MODEL, ANALYST_KEY_NAME, ANALYST_BASE_URL, ANALYST_EFFORT.
    «Сегодня» передаёт замер (`today`) или берётся из набора вопросов (`taskset.today`); иначе сегодняшняя дата.
    Папки проектов: `<taskset.projects>/<источник>` или `$ANALYST_PROJECTS/<источник>`, иначе по настройкам источника.
    Нет ключа или цены — короткое сообщение и выход, без трассировки.
    """
    env = os.environ
    try:
        gateway = build_gateway(
            provider=env.get("ANALYST_PROVIDER", "anthropic"),
            model=env.get("ANALYST_MODEL", DEFAULT_MODEL),
            key_name=env.get("ANALYST_KEY_NAME", DEFAULT_KEY_NAME) or None,
            base_url=env.get("ANALYST_BASE_URL"),
            effort=env.get("ANALYST_EFFORT") or None,
        )
        gateway.ensure_ready()
    except ModelConfigError as exc:
        raise SystemExit(exc.message) from None
    fixed: date | None = getattr(taskset, "today", None)
    projects = getattr(taskset, "projects", None) or env.get("ANALYST_PROJECTS")
    return Application(
        gateway=gateway,
        today=today or ((lambda: fixed) if fixed else date.today),
        project_for=(lambda source: Path(projects) / source) if projects else None,
        persist_agent_knowledge=False,  # попытки замера независимы
    )
