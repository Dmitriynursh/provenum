"""Executor для PostgreSQL на asyncpg.

Путь запроса: Guard → сеанс только на чтение → подготовленный запрос → курсор → пачки в Parquet.
Мимо Guard к базе здесь нет ни одной дороги: все запросы идут через ``_stream``.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg

from analyst.contracts import (
    AnalystError,
    Author,
    Column,
    ErrorCode,
    Limits,
    Query,
    Result,
    Verdict,
)
from analyst.guard import SqlGuard, bind
from analyst.sources.ext_hashes import SQL_BODY_HASHES
from analyst.sources import telemetry
from analyst.sources.catalog import CATALOG_FUNCTIONS, CATALOG_QUERIES
from analyst.sources.errors import (
    Reason,
    SourceError,
    classify_connect_error,
    classify_query_error,
)
from analyst.sources.parquet_io import ParquetSink, read_rows

_REF = re.compile(r"[rc]-\d{4,}")  # r — результаты агента и человека, c — служебные (автор CHECK)
_BATCH = 2000
_CATALOG_SECONDS = 10.0  # предел на чтение каталога: lock_timeout 2 с и statement_timeout на соединение
# Отказы, которые могли появиться из-за состояния каталога: перед ними подпись сверяется (иначе исправленный объект
# остаётся под запретом, пока какой-нибудь другой запрос не заставит перечитать каталог).
_CATALOG_DEPENDENT_CODES = frozenset(
    {
        "unknown_function", "shadowed_function", "shadowed_operator", "unknown_operator", "custom_type", "custom_type_column",
        "foreign_table", "foreign_program", "foreign_partition", "view_unchecked", "policy_unchecked", "forbidden_function",
    }
)
# Настройки, от которых зависит, как сервер читает текст запроса и что он значит. Задаются в каждом соединении
# и сверяются с сервером. Базовые настройки роли или базы их не переопределяют: параметры запуска главнее.
_PINNED = {
    "standard_conforming_strings": "on",  # иначе \' в строке — экранирование, и защита с сервером читают текст по-разному
    "backslash_quote": "safe_encoding",
    "transform_null_equals": "off",  # иначе «= NULL» значит «IS NULL»
    "DateStyle": "ISO, MDY",  # как читать '03/04/2024'
    "IntervalStyle": "postgres",
    "client_encoding": "UTF8",
    "array_nulls": "on",
    "bytea_output": "hex",
    "row_security": "on",
}
_VERIFIED = {"standard_conforming_strings", "backslash_quote", "transform_null_equals", "datestyle", "intervalstyle", "client_encoding", "array_nulls", "bytea_output", "row_security", "search_path", "timezone"}


def _norm(v: str) -> str:
    return v.replace('"', "").replace(" ", "").lower()
# Сервер сам остановит запрос чуть позже клиентского предела: страховка, если отмена с клиента не дошла.
_SERVER_GRACE_S = 3.0


@dataclass(frozen=True, slots=True)
class PostgresConfig:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)
    ssl: str | bool = "prefer"  # "disable" | "prefer" | "require" | "verify-full" | True | False
    connect_timeout: float = 10.0
    max_concurrent: int = 2  # Б-5
    timezone: str | None = None  # пояс проекта (ТЗ 4.3); None — как настроен сервер для этой учётной записи
    # «Доверять расширениям» (по умолчанию выключено): имена из SAFE_EXTENSIONS или "*" — все из списка. Нужно, если расширения
    # поставил не суперпользователь (управляемые облака): их функции и операторы без этого уходят человеку на подтверждение.
    trust_extensions: tuple[str, ...] = ()
    max_result_bytes: int = 25 * 1024 * 1024  # предел на размер результата в памяти; сверх него — обрезка (truncated)


@dataclass(frozen=True, slots=True)
class WriteAccess:
    can_write: bool
    reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()  # не запись, но человеку знать: например BYPASSRLS


_WRITE_SQL = """
select
  (select rolsuper from pg_roles where rolname = current_user) as superuser,
  (select rolcreaterole from pg_roles where rolname = current_user) as createrole,
  (select rolcreatedb from pg_roles where rolname = current_user) as createdb,
  (select rolreplication from pg_roles where rolname = current_user) as replication,
  (select rolbypassrls from pg_roles where rolname = current_user) as bypassrls,
  (select array_agg(r) from unnest(array['pg_write_all_data','pg_execute_server_program','pg_write_server_files',
        'pg_database_owner']) r
      where exists (select 1 from pg_roles where rolname = r) and pg_has_role(current_user, r, 'member')) as roles,
  has_database_privilege(current_database(), 'CREATE') as db_create,
  (select coalesce(array_agg(n.nspname order by n.nspname), '{}') from pg_namespace n
     where n.nspname !~ '^pg_' and n.nspname <> 'information_schema'
       and has_schema_privilege(n.oid, 'CREATE')) as schemas,
  (select coalesce(array_agg(n.nspname || '.' || c.relname order by n.nspname, c.relname), '{}') from (
        select c.* from pg_class c
        where c.relkind in ('r','p','v','m','f') limit 100000) c
     join pg_namespace n on n.oid = c.relnamespace
     where n.nspname !~ '^pg_' and n.nspname <> 'information_schema'
       and (has_table_privilege(c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE')
            or has_any_column_privilege(c.oid, 'INSERT,UPDATE'))) as tables
"""


# Дешёвая подпись пользовательской части каталога (каждая таблица каталога стоит ~3 мс при первом обращении в новом
# соединении, поэтому в подпись входят только те, что нужны защите; присоединение секции и CREATE EXTENSION меняют pg_class и pg_proc): сколько в ней строк и сумма номеров транзакций, которые их
# записали. Любое создание, удаление или изменение (в том числе CREATE OR REPLACE) её меняет. Системные объекты
# (oid < 16384) не читаются, поэтому цена не зависит от размера каталога PostgreSQL.
_SIGNATURE_SQL = """
with temp_ns as (
  select oid from pg_catalog.pg_namespace where nspname like 'pg\\_temp\\_%' or nspname like 'pg\\_toast\\_temp\\_%'
)
select concat_ws('|',
  (select count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) from pg_catalog.pg_rewrite where oid >= 16384),
  (select count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) from pg_catalog.pg_proc where oid >= 16384),
  (select count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) from pg_catalog.pg_operator where oid >= 16384),
  (select count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) from pg_catalog.pg_type
     where oid >= 16384 and typnamespace not in (select oid from temp_ns)),
  (select count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) from pg_catalog.pg_cast where oid >= 16384),
  (select count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) from pg_catalog.pg_class
     where oid >= 16384 and relpersistence <> 't'),
  (select count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) from pg_catalog.pg_constraint
     where oid >= 16384 and connamespace not in (select oid from temp_ns)),
  (select count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) from pg_catalog.pg_policy),
  (select count(*) || ':' || coalesce(sum(xmin::text::bigint), 0) from pg_catalog.pg_foreign_table)
)
"""

# Расширения, чьи объекты безвредны для чтения (ТЗ разбора БЗ-01). Принадлежность берём из pg_depend, а не по имени
# функции: пользователь может создать одноимённую функцию рядом. Нужны ещё: владелец расширения — суперпользователь,
# функция на языке C и не SECURITY DEFINER.
SAFE_EXTENSIONS = (
    "citext", "hstore", "pg_trgm", "uuid-ossp", "unaccent", "ltree", "intarray", "btree_gist", "btree_gin", "pgcrypto",
)

_SAFE_EXT_FUNCS_SQL = """
select p.oid::int8 as oid, lower(p.proname) as name, e.extname::text as ext, r.rolsuper as owner_super,
       l.lanname::text as lang, p.prosrc as src, p.probin as bin
from pg_catalog.pg_proc p
join pg_catalog.pg_depend d on d.objid = p.oid and d.classid = 'pg_catalog.pg_proc'::regclass and d.deptype = 'e'
join pg_catalog.pg_extension e on e.oid = d.refobjid and d.refclassid = 'pg_catalog.pg_extension'::regclass
join pg_catalog.pg_roles r on r.oid = e.extowner
join pg_catalog.pg_language l on l.oid = p.prolang
where e.extname = any($1::text[]) and not p.prosecdef
"""

_SAFE_EXT_TYPES_SQL = """
select t.oid::int8 as oid, e.extname::text as ext, r.rolsuper as owner_super
from pg_catalog.pg_type t
join pg_catalog.pg_depend d on d.objid = t.oid and d.classid = 'pg_catalog.pg_type'::regclass and d.deptype = 'e'
join pg_catalog.pg_extension e on e.oid = d.refobjid and d.refclassid = 'pg_catalog.pg_extension'::regclass
join pg_catalog.pg_roles r on r.oid = e.extowner
where e.extname = any($1::text[])
"""

_EXT_OWNERS_SQL = """
select e.extname::text as ext, r.rolsuper as owner_super
from pg_catalog.pg_extension e join pg_catalog.pg_roles r on r.oid = e.extowner
where e.extname = any($1::text[])
"""

_TYPE_FIELDS_SQL = """
select t.oid::int8 as type_oid, a.atttypid::int8 as field_oid
from pg_catalog.pg_type t join pg_catalog.pg_attribute a on a.attrelid = t.typrelid
where t.typtype = 'c' and t.oid >= 16384 and a.attnum > 0 and not a.attisdropped
"""

_RANGES_SQL = """
select rngtypid::int8 as range_oid, rngsubtype::int8 as sub_oid, rngmultitypid::int8 as multi_oid from pg_catalog.pg_range
"""

_USER_TYPES_SQL = """
select t.oid::int8 as oid, t.typname::text as name, t.typtype::text as kind, t.typbasetype::int8 as base,
       t.typelem::int8 as elem,
       exists (select 1 from pg_catalog.pg_constraint c where c.contypid = t.oid and c.contype = 'c') as has_check,
       exists (select 1 from pg_catalog.pg_depend d where d.objid = t.oid and d.classid = 'pg_catalog.pg_type'::regclass
                 and d.deptype = 'e') as in_extension
from pg_catalog.pg_type t
where t.oid >= 16384 and t.typtype in ('b', 'd', 'r', 'm', 'e', 'c')
"""

_USER_CASTS_SQL = """
select c.castsource::int8 as src, c.casttarget::int8 as dst, c.castfunc::int8 as fn,
       lower(s.typname) as src_name, lower(d.typname) as dst_name
from pg_catalog.pg_cast c
join pg_catalog.pg_type s on s.oid = c.castsource
join pg_catalog.pg_type d on d.oid = c.casttarget
where c.oid >= 16384 and c.castfunc >= 16384
"""

_TYPED_COLUMNS_SQL = """
select n.nspname || '.' || c.relname as tbl, a.attname::text as col, a.atttypid::int8 as typ
from pg_catalog.pg_attribute a
join pg_catalog.pg_class c on c.oid = a.attrelid
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where a.attnum > 0 and not a.attisdropped and a.atttypid = any($1::oid[]) and c.relkind in ('r', 'p', 'v', 'm', 'f')
  and n.nspname !~ '^pg_' and n.nspname <> 'information_schema'
"""

_FOREIGN_SQL = """
select c.oid::int8 as oid, n.nspname || '.' || c.relname as tbl, s.srvname::text as server, w.fdwname::text as fdw,
       coalesce(ft.ftoptions, '{}'::text[]) as opts
from pg_catalog.pg_foreign_table ft
join pg_catalog.pg_class c on c.oid = ft.ftrelid
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
join pg_catalog.pg_foreign_server s on s.oid = ft.ftserver
join pg_catalog.pg_foreign_data_wrapper w on w.oid = s.srvfdw
"""

_INHERITS_SQL = """
select pc.oid::int8 as parent, n.nspname || '.' || pc.relname as parent_name, i.inhrelid::int8 as child
from pg_catalog.pg_inherits i
join pg_catalog.pg_class pc on pc.oid = i.inhparent
join pg_catalog.pg_namespace n on n.oid = pc.relnamespace
"""

_POLICIES_SQL = """
select n.nspname || '.' || c.relname as tbl, pg_catalog.pg_get_expr(p.polqual, p.polrelid) as expr
from pg_catalog.pg_policy p
join pg_catalog.pg_class c on c.oid = p.polrelid
join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where p.polcmd in ('r', '*') and p.polqual is not null
  and exists (select 1 from unnest(p.polroles) r where r = 0 or pg_catalog.pg_has_role(current_user, r, 'member'))
"""

_SECDEF_SQL = """
select n.nspname || '.' || p.proname as f
from pg_catalog.pg_proc p join pg_catalog.pg_namespace n on n.oid = p.pronamespace
where p.prosecdef and n.nspname not in ('pg_catalog', 'information_schema') and n.nspname !~ '^pg_'
  and pg_catalog.has_function_privilege(p.oid, 'EXECUTE')
order by 1 limit 50
"""


class PostgresExecutor:
    """Выполняет запросы к одному источнику PostgreSQL."""

    def __init__(
        self,
        config: PostgresConfig,
        source: str,
        results_dir: Path,
        guard: SqlGuard | None = None,
    ) -> None:
        self._cfg = config
        self._source = source
        self._dir = Path(results_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        # Служебные результаты (автор CHECK: проверки, изучение базы) — отдельный ряд номеров и отдельная папка,
        # чтобы не сдвигать номера результатов агента и не оставлять лишнюю копию данных рядом с ними.
        self._service_dir = self._dir / "service"
        self._guard = guard or SqlGuard()
        self._sem = asyncio.Semaphore(config.max_concurrent)
        self._ready = False
        self._ready_lock = asyncio.Lock()
        self._write_access: WriteAccess | None = None
        self._search_path: str | None = None
        self._signature: str | None = None
        self._catalog_lock = asyncio.Lock()
        self.catalog_reloads = 0
        self._untrusted_ext: tuple[str, ...] = ()
        self._ref_lock = asyncio.Lock()
        self._service_last = 0
        self._results: dict[str, Result] = {}

    # --- подключение -------------------------------------------------------------

    async def _connect(self, seconds: float | None = None, *, read_only: bool = True) -> asyncpg.Connection:
        c = self._cfg
        settings = {
            "application_name": "analyst",
            "default_transaction_read_only": "on" if read_only else "off",
            **_PINNED,
        }
        if self._search_path:
            settings["search_path"] = self._search_path
        if c.timezone:
            settings["TimeZone"] = c.timezone
        if seconds is not None:
            settings["statement_timeout"] = str(int((seconds + _SERVER_GRACE_S) * 1000))
            settings["idle_in_transaction_session_timeout"] = str(int((seconds + 60) * 1000))
            settings["lock_timeout"] = "2000"  # блокировка таблиц запроса: дольше не ждём, объект сейчас меняется
        try:
            conn = await asyncpg.connect(
                host=c.host,
                port=c.port,
                database=c.database,
                user=c.user,
                password=c.password,
                ssl=_ssl_arg(c.ssl),
                timeout=c.connect_timeout,
                server_settings=settings,
            )
        except (AnalystError, asyncio.CancelledError):
            raise
        except Exception as e:
            raise classify_connect_error(e, c.host, c.port) from None
        try:
            await self._verify_settings(conn, settings)
            # интервал отдаётся текстом сервера («1 mon 2 days»): драйвер по умолчанию превращает месяц в 30 дней и теряет значение молча
            await conn.set_type_codec("interval", encoder=str, decoder=lambda text: text, schema="pg_catalog", format="text")
        except BaseException:
            await _safe_close(conn)
            raise
        return conn

    async def _verify_settings(self, conn: asyncpg.Connection, wanted: dict[str, str]) -> None:
        """Сервер мог не принять настройку или переопределить её: сверяем, а не верим. Расхождение — отказ."""
        check = {k.lower(): v for k, v in wanted.items() if k.lower() in _VERIFIED}
        rows = await conn.fetch("select lower(name) as name, setting from pg_settings where lower(name) = any($1::text[])", list(check))
        got = {r["name"]: r["setting"] for r in rows}
        for name, want in check.items():
            if _norm(got.get(name, "")) != _norm(want):
                raise SourceError(
                    ErrorCode.CONNECTION,
                    f"Сервер не принял настройку сеанса {name}; запросы не выполняются: разбор текста мог разойтись.",
                    "Проверьте настройки сервера и роли.",
                    reason=Reason.OTHER,
                )

    async def check_connection(self) -> WriteAccess:
        """Проверка подключения для экрана настройки: разные причины отказа различимы, право записи определено."""
        await self._ensure_ready(force=True)
        assert self._write_access is not None
        return self._write_access

    @property
    def write_access(self) -> WriteAccess | None:
        return self._write_access

    async def _ensure_ready(self, *, force: bool = False) -> None:
        async with self._ready_lock:
            if self._ready and not force:
                return
            conn = await self._connect(_CATALOG_SECONDS)
            try:
                row = await conn.fetchrow(_WRITE_SQL)
                access = _write_access(row)
                secdef = [r["f"] for r in await conn.fetch(_SECDEF_SQL)]
                warn = tuple(f"может выполнять функцию {f} с правами её владельца (SECURITY DEFINER)" for f in secdef)
                await self._load_catalog(conn)
                ext_warn = ()
                if self._untrusted_ext:
                    ext_warn = (
                        f"Расширения {', '.join(self._untrusted_ext)} установлены не суперпользователем: проверить, что их функции не "
                        "подменены, нельзя, поэтому запросы с их типами и операторами уходят человеку на подтверждение. Чтобы доверять "
                        "им, включите «доверять расширениям» в настройках источника (trust_extensions).",
                    )
                self._write_access = WriteAccess(access.can_write, access.reasons, access.warnings + warn + ext_warn)
            except asyncpg.InsufficientPrivilegeError:
                raise classify_connect_error(asyncpg.InsufficientPrivilegeError(), self._cfg.host, self._cfg.port) from None
            except AnalystError:
                raise
            except (asyncpg.LockNotAvailableError, asyncpg.QueryCanceledError, TimeoutError):
                raise AnalystError(
                    ErrorCode.TIMEOUT,
                    "Не удалось прочитать устройство базы: таблицы заблокированы другим сеансом (например, идёт ALTER TABLE, "
                    f"который ждёт долгий запрос). Ждали {_CATALOG_SECONDS:g} с.",
                    "Повторите через минуту; если это повторяется, попросите владельца базы закрыть долгие транзакции.",
                    retryable=True,
                ) from None
            except Exception as e:
                raise classify_query_error(e) from None
            finally:
                await _safe_close(conn)
            self._ready = True

    async def _load_catalog(self, conn: asyncpg.Connection) -> None:
        """Читает из базы всё, что нужно защите: представления, функции, операторы, типы, внешние таблицы, политики строк.
        Вызывается при первом запросе и каждый раз, когда подпись каталога изменилась."""
        signature = await conn.fetchval(_SIGNATURE_SQL)
        schema = (
            await conn.fetchval("select s from unnest(current_schemas(false)) s where s <> 'pg_catalog' limit 1") or "public"
        )
        views = await conn.fetch(
            "select schemaname || '.' || viewname as name, pg_get_viewdef((quote_ident(schemaname) || '.' "
            "|| quote_ident(viewname))::regclass, true) as definition from pg_views "
            "where schemaname !~ '^pg_' and schemaname <> 'information_schema'"
        )
        path = await conn.fetchval(
            "select string_agg(quote_ident(s), ', ') from unnest(current_schemas(false)) s where s <> 'pg_catalog'"
        )
        # pg_catalog первым: встроенные функции не затеняются одноимёнными из пользовательских схем
        if self._search_path is None:
            self._search_path = "pg_catalog, " + path if path else "pg_catalog"
        trust = {e.lower() for e in self._cfg.trust_extensions}
        trust_all = "*" in trust

        def trusted(ext: str, owner_super: bool) -> bool:
            # владелец — суперпользователь, либо человек явно выбрал «доверять расширениям» для источника
            return owner_super or trust_all or ext in trust

        owners = await conn.fetch(_EXT_OWNERS_SQL, list(SAFE_EXTENSIONS))
        self._untrusted_ext = tuple(sorted(r["ext"] for r in owners if not trusted(r["ext"], r["owner_super"])))
        safe_funcs: dict[int, str] = {}
        for r in await conn.fetch(_SAFE_EXT_FUNCS_SQL, list(SAFE_EXTENSIONS)):
            if not trusted(r["ext"], r["owner_super"]) or not _ext_function_ok(r):
                continue
            safe_funcs[r["oid"]] = r["name"]
        safe_types = {r["oid"] for r in await conn.fetch(_SAFE_EXT_TYPES_SQL, list(SAFE_EXTENSIONS)) if trusted(r["ext"], r["owner_super"])}
        # функции и операторы пользовательских схем; безвредные функции проверенных расширений сюда не входят,
        # а одноимённая функция вне расширения остаётся и по-прежнему даёт вопрос
        ufuncs = await conn.fetch(
            "select p.oid::int8 as oid, lower(p.proname) as n from pg_proc p join pg_namespace s on s.oid = p.pronamespace "
            "where s.nspname not in ('pg_catalog', 'information_schema') and s.nspname !~ '^pg_toast'"
        )
        uops = await conn.fetch(
            "select o.oprname::text as n, o.oprcode::oid::int8 as fn from pg_operator o join pg_namespace s on s.oid = o.oprnamespace "
            "where s.nspname not in ('pg_catalog', 'information_schema')"
        )
        types = await conn.fetch(_USER_TYPES_SQL)
        casts = [c for c in await conn.fetch(_USER_CASTS_SQL) if c["fn"] not in safe_funcs]
        fields = await conn.fetch(_TYPE_FIELDS_SQL)
        ranges = await conn.fetch(_RANGES_SQL)
        foreign = await conn.fetch(_FOREIGN_SQL)
        inherits = await conn.fetch(_INHERITS_SQL)
        policies = await conn.fetch(_POLICIES_SQL)
        risky_by_oid = _risky_types(types, casts, fields, ranges, safe_types)
        typed = await conn.fetch(_TYPED_COLUMNS_SQL, list(risky_by_oid))
        notes: dict[str, tuple[str, str, str]] = {}
        for r in typed:
            if r["typ"] in risky_by_oid:
                notes.setdefault(
                    r["tbl"],
                    (
                        "ask",
                        "custom_type_column",
                        f"Колонка {r['col']} таблицы {r['tbl']} имеет тип {risky_by_oid[r['typ']].lstrip('_')}: для него в базе заданы "
                        "проверка или приведение через функцию, и она выполняется при чтении и сравнении.",
                    ),
                )
        foreign_oids: dict[int, str] = {}
        for r in foreign:
            foreign_oids[r["oid"]] = r["tbl"]
            program = any(str(o).lower().startswith("program=") for o in r["opts"])
            if program:
                notes[r["tbl"]] = ("deny", "foreign_program", f"Внешняя таблица {r['tbl']} запускает программу на сервере: чтение отклонено.")
            else:
                notes[r["tbl"]] = (
                    "ask",
                    "foreign_table",
                    f"{r['tbl']} — внешняя таблица ({r['fdw']}, сервер {r['server']}): данные лежат на другом сервере, "
                    "и наш режим «только чтение» там не действует.",
                )
        # таблица с внешней секцией или внешним потомком: чтение родителя читает и их
        parents: dict[int, list[tuple[int, str]]] = {}
        for r in inherits:
            parents.setdefault(r["child"], []).append((r["parent"], r["parent_name"]))
        for oid in list(foreign_oids):
            stack, seen = [oid], {oid}
            while stack:
                for pid, pname in parents.get(stack.pop(), ()):
                    if pid not in seen:
                        seen.add(pid)
                        stack.append(pid)
                        notes.setdefault(
                            pname,
                            (
                                "ask",
                                "foreign_partition",
                                f"У {pname} есть внешняя секция или потомок ({foreign_oids[oid]}): данные лежат на другом сервере, "
                                "и наш режим «только чтение» там не действует.",
                            ),
                        )
        pol: dict[str, list[str]] = {}
        for r in policies:
            pol.setdefault(r["tbl"], []).append(r["expr"])
        self._guard = self._guard.with_catalog(
            {v["name"]: v["definition"] for v in views},
            schema,
            user_functions=[r["n"] for r in ufuncs if r["oid"] not in safe_funcs],
            user_operators=[r["n"] for r in uops if r["fn"] not in safe_funcs],
            extension_functions=set(safe_funcs.values()),
            risky_types=set(risky_by_oid.values()),
            table_notes=notes,
            policies=pol,
        )
        self._signature = signature
        self.catalog_reloads += 1

    async def _lock_relations(self, conn: asyncpg.Connection, rels: tuple[tuple[str | None, str], ...]) -> None:
        """LOCK TABLE … IN ACCESS SHARE MODE на таблицы и представления запроса, включая вложенные. Несуществующее имя
        (псевдоним WITH) пропускается, системные схемы тоже."""
        if not rels:
            return
        names = list(dict.fromkeys(f'"{sc.replace(chr(34), chr(34) * 2)}"."{rl.replace(chr(34), chr(34) * 2)}"' if sc else f'"{rl.replace(chr(34), chr(34) * 2)}"' for sc, rl in rels))
        found = await conn.fetchval(
            "select string_agg(c.oid::regclass::text, ', ') from unnest($1::text[]) n "
            "join pg_catalog.pg_class c on c.oid = pg_catalog.to_regclass(n) "
            "join pg_catalog.pg_namespace s on s.oid = c.relnamespace "
            "where c.relkind in ('r', 'p', 'v') and s.nspname not in ('pg_catalog', 'information_schema') and s.nspname !~ '^pg_' "
            "and pg_catalog.has_table_privilege(c.oid, 'SELECT')",  # право только на колонки блокировку не даёт: такую таблицу не блокируем, сам запрос скажет, чего не хватает
            names,
        )
        if found:
            await conn.execute(f"lock table {found} in access share mode")

    async def _refresh_for_refusal(self, decision: Any, decide: Callable[[], Any]) -> Any:
        """Отказ по кэшу мог остаться от прежнего состояния базы (объект исправили): перед отказом сверяем подпись."""
        if not self._ready or decision.code not in _CATALOG_DEPENDENT_CODES:
            return decision
        try:
            conn = await self._connect(_CATALOG_SECONDS)
        except Exception:  # noqa: BLE001 - нет связи: остаётся прежний отказ
            return decision
        try:
            changed = await self._fresh_catalog(conn)
        except Exception:  # noqa: BLE001
            return decision
        finally:
            await _safe_close(conn)
        return decide() if changed else decision

    async def _fresh_catalog(self, conn: asyncpg.Connection) -> bool:
        """Сверка подписи каталога в том же соединении и той же транзакции, что и сам запрос. True — каталог перечитан."""
        signature = await conn.fetchval(_SIGNATURE_SQL)
        if signature == self._signature:
            return False
        async with self._catalog_lock:
            if signature != self._signature:  # другой запрос мог уже перечитать
                await self._load_catalog(conn)
        return True

    # --- Executor ----------------------------------------------------------------

    async def run(self, query: Query, limits: Limits) -> Result:
        return await self._run(query, limits, None)

    async def run_catalog(self, name: str, limits: Limits = Limits()) -> Result:
        """Готовый запрос к каталогу из закрытого набора (``sources/catalog.py``); текст со стороны не принимается."""
        sql = CATALOG_QUERIES.get(name)
        if sql is None:
            raise AnalystError(ErrorCode.DENIED, f"Нет готового запроса «{name}».", "Допустимые: " + ", ".join(CATALOG_QUERIES))
        return await self._run(Query(sql, self._source, Author.CHECK), limits, CATALOG_FUNCTIONS)

    async def _run(self, query: Query, limits: Limits, extra_functions: tuple[str, ...] | None) -> Result:
        started = time.monotonic()
        try:
            return await self._run_counted(query, limits, extra_functions)
        finally:
            telemetry.note(time.monotonic() - started)  # для технического журнала: число запросов и время, без текста

    async def _run_counted(self, query: Query, limits: Limits, extra_functions: tuple[str, ...] | None) -> Result:
        if query.source != self._source:
            raise AnalystError(ErrorCode.DENIED, "Запрос адресован другому источнику.", "Укажите источник этого подключения.")

        def decide() -> Any:
            g = self._guard
            for f in extra_functions or ():
                g = g.allow_function(f)
            return g.decide(query)

        # Первый проход без каталога: отказ окончателен, сеть не нужна, если он не зависит от каталога базы.
        first = decide()
        if first.verdict is not Verdict.ALLOW:
            first = await self._refresh_for_refusal(first, decide)
        self._raise_if_not_allowed(first)
        await self._ensure_ready()
        decision = decide()  # теперь с представлениями
        self._raise_if_not_allowed(decision)
        assert self._write_access is not None
        if query.author is Author.AGENT and self._write_access.can_write:
            raise SourceError(
                ErrorCode.PERMISSION,
                "Учётная запись этого подключения умеет писать в базу; агент на таком подключении не работает.",
                "Подключите учётную запись только для чтения. Что именно разрешено: "
                + "; ".join(self._write_access.reasons[:5]),
                reason=Reason.PRIVILEGE,
            )
        bound = bind(query.sql, query.params)

        async def recheck(conn: asyncpg.Connection) -> str:
            """Порядок внутри транзакции: блокировка таблиц и представлений запроса, затем подпись каталога, затем запрос.
            Замена представления требует более сильной блокировки и ждёт, пока запрос не закончится. Функции и типы так
            не удержать: после запроса подпись сверяется ещё раз (см. _stream)."""
            for _ in range(3):
                g = self._guard
                for f in extra_functions or ():
                    g = g.allow_function(f)
                await self._lock_relations(conn, g.touched_relations(query))
                if not await self._fresh_catalog(conn):
                    return self._signature or ""
                self._raise_if_not_allowed(decide())  # каталог перечитан: решение по свежему, затем блокировки заново
            return self._signature or ""

        async with self._sem:
            return await self._stream(query, bound.text, bound.args, limits, tuple(decision.tables), recheck)

    @staticmethod
    def _raise_if_not_allowed(decision) -> None:
        if decision.verdict is Verdict.DENY:
            raise AnalystError(ErrorCode.DENIED, decision.message, decision.fix)
        if decision.verdict is Verdict.ASK:
            raise AnalystError(ErrorCode.NEEDS_HUMAN, decision.message, decision.fix)

    async def read(self, ref: str, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        if not _REF.fullmatch(ref):
            raise AnalystError(ErrorCode.DENIED, "Неверная ссылка на результат.", "Ссылка выглядит как r-0001.")
        path = (self._service_dir if ref.startswith("c-") else self._dir) / f"{ref}.parquet"
        if not path.is_file():
            raise AnalystError(ErrorCode.SQL, f"Результата {ref} нет.", "Выполните запрос заново.")
        if offset < 0 or limit < 0:
            raise AnalystError(ErrorCode.DENIED, "Смещение и число строк не могут быть отрицательными.")
        return await asyncio.to_thread(read_rows, path, offset, limit)

    def result(self, ref: str) -> Result | None:
        return self._results.get(ref)

    # --- выполнение --------------------------------------------------------------

    async def _stream(
        self,
        query: Query,
        text: str,
        args: tuple[Any, ...],
        limits: Limits,
        tables: tuple[str, ...],
        recheck: Callable[[asyncpg.Connection], Awaitable[str]] | None = None,
    ) -> Result:
        started = time.monotonic()
        executed_at = datetime.now(UTC)
        conn = await self._connect(limits.seconds)
        pid = conn.get_server_pid()
        sink: ParquetSink | None = None
        tmp_path = self._dir / f".{id(conn):x}-{time.monotonic_ns():x}.parquet"
        clean = False
        truncated = False
        try:
            async with asyncio.timeout(limits.seconds):
                # read committed: сверка после запроса должна видеть свежий каталог, а не снимок начала транзакции
                async with conn.transaction(readonly=True):
                    used_signature = ""
                    if recheck is not None:
                        used_signature = await recheck(conn)
                    stmt = await conn.prepare(text)
                    attrs = stmt.get_attributes()
                    names = [a.name for a in attrs]
                    pg_types = [_type_name(a.type) for a in attrs]
                    sink = ParquetSink(tmp_path, names, pg_types)
                    cur = await stmt.cursor(*args)
                    used_bytes = 0
                    while True:
                        want = min(_BATCH, limits.rows + 1 - sink.rows)
                        if want <= 0:
                            break
                        batch = await cur.fetch(want)
                        if not batch:
                            break
                        if sink.rows + len(batch) > limits.rows:
                            batch = batch[: limits.rows - sink.rows]
                            truncated = True
                        keep, used_bytes, over = _within_bytes(batch, used_bytes, self._cfg.max_result_bytes)
                        if over:
                            if keep == 0 and sink.rows == 0:
                                raise AnalystError(
                                    ErrorCode.SQL,
                                    f"Одна строка результата больше {self._cfg.max_result_bytes // (1024 * 1024)} МБ.",
                                    "Возьмите меньше колонок или обрежьте длинный текст, например left(колонка, 1000).",
                                )
                            batch = batch[:keep]
                            truncated = True
                        await asyncio.to_thread(sink.write, batch)
                        if truncated:
                            break
                    if recheck is not None:
                        # объект запроса мог измениться, пока он выполнялся: отдаём ошибку, а не результат; откат
                        # транзакции отменяет и уведомления (NOTIFY уходит только при фиксации)
                        if await conn.fetchval(_SIGNATURE_SQL) != used_signature:
                            raise AnalystError(
                                ErrorCode.SQL,
                                "Пока шёл запрос, в базе изменили функцию, тип, представление или таблицу из его цепочки: результат не выдан.",
                                "Повторите запрос.",
                                retryable=True,
                            )
            path = await asyncio.to_thread(sink.close)
            sink = None
            clean = True
        except TimeoutError:
            await self._abort(conn, pid)
            raise AnalystError(
                ErrorCode.TIMEOUT,
                f"Запрос не уложился в {limits.seconds:g} с и остановлен на сервере.",
                "Сузьте период или условие, добавьте отбор.",
                retryable=True,
            ) from None
        except asyncio.CancelledError:
            await self._abort(conn, pid)
            raise
        except AnalystError:
            raise
        except Exception as e:
            err = classify_query_error(e)
            raise err from None
        finally:
            if sink is not None:
                with contextlib.suppress(Exception):
                    sink.abort()
            if not clean:
                tmp_path.unlink(missing_ok=True)
            await _safe_close(conn)
        duration_ms = int((time.monotonic() - started) * 1000)
        ref, final = await self._claim_ref(path, "c" if query.author is Author.CHECK else "r")
        columns = tuple(Column(name=n, type=t) for n, t in zip(names, pg_types, strict=True))
        fingerprint = _fingerprint(query, final)
        result = Result(
            ref=ref,
            query=query,
            columns=columns,
            rows=_count_rows(final),
            truncated=truncated,
            executed_at=executed_at,
            duration_ms=duration_ms,
            fingerprint=fingerprint,
            path=final,
        )
        self._results[ref] = result
        return result

    async def _claim_ref(self, tmp: Path, prefix: str = "r") -> tuple[str, Path]:
        folder = self._service_dir if prefix == "c" else self._dir
        async with self._ref_lock:
            folder.mkdir(parents=True, exist_ok=True)
            taken = [
                int(m.group(1)) for p in folder.glob(f"{prefix}-*.parquet") if (m := re.fullmatch(rf"{prefix}-(\d+)\.parquet", p.name))
            ]
            # номера служебного ряда не переиспользуем в одном процессе, чтобы ссылка не указала на чужой файл
            n = max([*taken, self._service_last if prefix == "c" else 0], default=0) + 1
            if prefix == "c":
                self._service_last = n
            ref = f"{prefix}-{n:04d}"
            final = folder / f"{ref}.parquet"
            tmp.replace(final)
            return ref, final

    def release(self, ref: str) -> None:
        """Удаляет служебный результат (``c-…``) после чтения. Результаты агента (``r-…``) не трогает."""
        if ref.startswith("c-") and _REF.fullmatch(ref):
            self._results.pop(ref, None)
            (self._service_dir / f"{ref}.parquet").unlink(missing_ok=True)

    def purge_service(self) -> int:
        """Удаляет все служебные результаты; возвращает, сколько файлов удалено."""
        n = 0
        if self._service_dir.is_dir():
            for p in self._service_dir.glob("c-*.parquet"):
                p.unlink(missing_ok=True)
                n += 1
        for ref in [r for r in self._results if r.startswith("c-")]:
            self._results.pop(ref, None)
        return n

    async def _abort(self, conn: asyncpg.Connection, pid: int) -> None:
        """Отмена доходит до сервера: сначала просим остановить запрос, потом закрываем соединение."""
        with contextlib.suppress(BaseException):
            # asyncpg шлёт отмену сам, но без гарантии срока; страхуемся отдельным коротким соединением
            await asyncio.shield(self._cancel_backend(pid))

    async def _cancel_backend(self, pid: int) -> None:
        try:
            other = await asyncio.wait_for(self._connect(), 5)
        except Exception:
            return
        try:
            await asyncio.wait_for(other.fetchval("select pg_terminate_backend($1)", pid), 5)
        except Exception:
            pass
        finally:
            await _safe_close(other)


def _within_bytes(batch: list[Any], used: int, limit: int) -> tuple[int, int, bool]:
    """Сколько строк пачки помещается в предел по размеру. Размер оцениваем по тексту и байтам; число — 16 байт."""
    for i, row in enumerate(batch):
        size = 0
        for v in row.values() if hasattr(row, "values") else row:
            size += len(v) if isinstance(v, (str, bytes, bytearray)) else 16
        if used + size > limit:
            return i, used, True
        used += size
    return len(batch), used, False


_UBIQUITOUS_TYPES = frozenset(
    "text varchar bpchar int2 int4 int8 numeric float4 float8 bool date timestamp timestamptz time interval bytea name oid uuid json jsonb".split()
)


def _ext_function_ok(r: Any) -> bool:
    """Функция из расширения безвредна, если её содержимое то, что ожидается, а не подменено.

    C: библиотека из каталога расширений ($libdir/…). internal: встроенная функция PostgreSQL, не из запрещённых.
    sql: тело совпадает с эталоном (sha256 без лишних пробелов) для этого расширения; незнакомое тело — только эта функция
    остаётся недоверенной, остальное расширение работает."""
    lang = r["lang"]
    if lang == "c":
        return str(r["bin"] or "").startswith("$libdir/")
    if lang == "internal":
        from analyst.guard.functions import is_forbidden_function

        return not is_forbidden_function(str(r["src"]).lower())
    if lang == "sql":
        digest = hashlib.sha256(" ".join(str(r["src"]).split()).encode()).hexdigest()
        return digest in SQL_BODY_HASHES.get(r["ext"], frozenset())
    return False


def _risky_types(
    types: list[Any], casts: list[Any], fields: list[Any], ranges: list[Any], safe_ext_types: set[int]
) -> dict[int, str]:
    """Типы, чьи функции запускаются при вводе, приведении или проверке: oid -> имя (нижний регистр).

    - домен с проверкой, базовый тип не из проверенного расширения, диапазон;
    - оба конца пользовательского приведения через функцию, в том числе встроенные типы (обычные text, int4 … — только
      если обе стороны обычные: иначе рискованным считается необычный конец, без него приведение не сработает);
    - рекурсивно: составной тип и тип строки таблицы с рискованным полем, массив, диапазон и домен над рискованным.
    Перечисления и домены без проверок — обычны, их пропускаем."""
    by_oid = {r["oid"]: r for r in types}
    risky: dict[int, str] = {}
    for r in types:
        if r["kind"] == "d" and r["has_check"]:
            risky[r["oid"]] = r["name"].lower()
        elif r["kind"] in ("b", "r", "m") and r["oid"] not in safe_ext_types and not r["elem"]:
            risky[r["oid"]] = r["name"].lower()
    for c in casts:
        ends = [(c["src"], c["src_name"]), (c["dst"], c["dst_name"])]
        unusual = [e for e in ends if e[1].lstrip("_") not in _UBIQUITOUS_TYPES]  # text[] — тот же обычный text
        for oid, name in unusual or ends:
            risky[oid] = name
    changed = True
    while changed:
        changed = False
        for r in types:
            if r["oid"] in risky:
                continue
            under = r["base"] if r["kind"] == "d" else r["elem"] if r["elem"] else 0
            if under in risky:
                risky[r["oid"]] = r["name"].lower()
                changed = True
        for f in fields:  # составной тип и тип строки таблицы
            if f["field_oid"] in risky and f["type_oid"] not in risky and f["type_oid"] in by_oid:
                risky[f["type_oid"]] = by_oid[f["type_oid"]]["name"].lower()
                changed = True
        for rg in ranges:  # диапазон над рискованным типом и мультидиапазон над диапазоном
            if rg["sub_oid"] in risky and rg["range_oid"] not in risky and rg["range_oid"] in by_oid:
                risky[rg["range_oid"]] = by_oid[rg["range_oid"]]["name"].lower()
                changed = True
            if rg["range_oid"] in risky and rg["multi_oid"] not in risky and rg["multi_oid"] in by_oid:
                risky[rg["multi_oid"]] = by_oid[rg["multi_oid"]]["name"].lower()
                changed = True
    return risky


def _type_name(t: Any) -> str:
    name = t.name
    if getattr(t, "kind", "") == "array" and not name.endswith("[]"):
        name = name.lstrip("_") + "[]"
    return name


def _write_access(row: asyncpg.Record) -> WriteAccess:
    reasons: list[str] = []
    if row["superuser"]:
        reasons.append("суперпользователь")
    if row["createrole"]:
        reasons.append("может создавать и менять роли (CREATEROLE)")
    if row["createdb"]:
        reasons.append("может создавать базы (CREATEDB)")
    if row["replication"]:
        reasons.append("право репликации (REPLICATION)")
    for r in row["roles"] or []:
        reasons.append(f"член роли {r}")
    if row["db_create"]:
        reasons.append("может создавать схемы в базе")
    for s in (row["schemas"] or [])[:10]:
        reasons.append(f"может создавать объекты в схеме {s}")
    for t in (row["tables"] or [])[:10]:
        reasons.append(f"может менять {t}")
    n_tables = len(row["tables"] or [])
    if n_tables > 10:
        reasons.append(f"… и ещё {n_tables - 10} таблиц")
    # BYPASSRLS не пишет, а читает мимо политик строк: это не право записи, но читать «чужие» строки агенту
    # на таком подключении тоже не стоит, поэтому человеку показываем предупреждение.
    warnings = ("читает мимо политик строк (BYPASSRLS)",) if row["bypassrls"] else ()
    return WriteAccess(bool(reasons), tuple(reasons), warnings)


def _ssl_arg(v: str | bool) -> Any:
    if isinstance(v, bool):
        return v
    if v in ("disable", "prefer", "allow", "require", "verify-ca", "verify-full"):
        return v
    raise ValueError(f"неизвестный режим SSL: {v}")


async def _safe_close(conn: asyncpg.Connection) -> None:
    try:
        await asyncio.wait_for(conn.close(), 3)
    except BaseException:
        with contextlib.suppress(Exception):
            conn.terminate()


def _fingerprint(query: Query, path: Path) -> str:
    h = hashlib.sha256()
    h.update(query.sql.encode())
    h.update(repr(sorted((k, repr(v)) for k, v in query.params.items())).encode())
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _count_rows(path: Path) -> int:
    import pyarrow.parquet as pq

    return pq.ParquetFile(path).metadata.num_rows
