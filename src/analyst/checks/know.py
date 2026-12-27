"""Индекс знаний для проверок по тексту: быстрый поиск фактов по таблице и виду."""

from __future__ import annotations

import re
from dataclasses import dataclass

from analyst.text import M
from analyst.contracts import Fact, FactKind, FactStatus, Knowledge

_MAIN_ROLES = {"main", "главная", "основная", "primary"}
_NOT_OVER_TIME = {
    "не по времени",
    "not_over_time",
    "not_by_time",
    "not over time",
    "snapshot",
    "balance",
    "stock",
    "остаток",
}
_DATE_TYPE = re.compile(r"date|time", re.IGNORECASE)
_VALIDITY_ROLES = {"valid_from", "valid_to"}
_AUDIT_NAME = re.compile(r"created|updated|modified|inserted|loaded|etl|load_|_load|row_|_ts$|audit", re.IGNORECASE)
_VALIDITY_NAME = re.compile(
    r"^(valid|effective|eff|actual)_?(from|to|until|till)$|^(date|dt)_(from|to)$|^(from|to)_(date|dt)$"
    r"|^действует_(с|по)$",
    re.IGNORECASE,
)
MIXED_UNITS_KIND = "разные единицы в строках"  # F.KIND меры, у которой в строках разные единицы (вопрос mixed_units)
_VERSION_NAME = re.compile(r"^(version|ver|rev|revision|attempt|attempt_no|attempt_number|версия|попытка)$", re.IGNORECASE)
_DELETE_NAME = re.compile(r"^(is_)?(deleted|removed|archived)$|^deleted_at$|^removed_at$", re.IGNORECASE)
_CURRENT_NAME = re.compile(r"^is_(current|actual|latest|last)$|^(current|actual)_flag$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class DateFact:
    fact: Fact
    column: str
    main: bool
    role: str = ""


@dataclass(frozen=True, slots=True)
class KeyFact:
    fact: Fact
    columns: frozenset[str]


def _lower_list(value: object) -> list[str]:
    if isinstance(value, str):
        return [value.lower()]
    if isinstance(value, (list, tuple)):
        return [str(v).lower() for v in value]
    return []


class KnowledgeIndex:
    """Читает знания один раз за вызов. Отклонённые факты не используются."""

    def __init__(self, knowledge: Knowledge) -> None:
        self.tables = {t.name.lower(): t for t in knowledge.tables()}
        self.columns = {
            name: {c.name.lower(): c for c in t.columns} for name, t in self.tables.items()
        }
        all_facts = [f for f in knowledge.facts() if f.status is not FactStatus.REJECTED]
        self.any_facts = bool(all_facts)
        self._rejected: dict[str, list[Fact]] = {}
        for f in knowledge.facts():
            if f.status is FactStatus.REJECTED:
                self._rejected.setdefault(f.table.lower(), []).append(f)
        zone = getattr(knowledge, "project_timezone", None)
        self.project_timezone: str | None = (zone() if callable(zone) else zone) or None
        titles = getattr(knowledge, "step_titles", None)
        self.step_titles: dict[str, str] = {k.lower(): v for k, v in (titles() if callable(titles) else {}).items()}
        self._by_table: dict[str, list[Fact]] = {}
        for fact in all_facts:
            self._by_table.setdefault(fact.table.lower(), []).append(fact)
        self._bare: dict[str, list[str]] = {}
        for name in self.tables:
            self._bare.setdefault(name.rsplit(".", 1)[-1], []).append(name)

    # --- имена -----------------------------------------------------------------------

    def table_name(self, schema: str, name: str) -> str:
        """Полное имя схема.таблица; без схемы — по единственному совпадению в знаниях."""
        schema, name = schema.lower(), name.lower()
        if schema:
            return f"{schema}.{name}"
        candidates = self._bare.get(name, [])
        if len(candidates) == 1:
            return candidates[0]
        return name

    def is_step(self, table: str) -> bool:
        return table in self.step_titles

    def label(self, table: str) -> str:
        """Имя таблицы для текста; у шага анализа — «шаг «название»» (служба может подставить своё название)."""
        title = self.step_titles.get(table)
        return M("step_label", title=title) if title is not None else table

    def is_unresolved(self, table: str, column: str) -> bool:
        """Колонка шага, свойства которой из его SQL вывести не удалось (факт `table`, `role: шаг`, `unresolved`)."""
        for fact in self.facts(table, FactKind.TABLE):
            if str(fact.data.get("role", "")).lower() == "шаг":
                return column in {str(c).lower() for c in fact.data.get("unresolved") or []}
        return False

    def known_table(self, table: str) -> bool:
        return table in self.tables

    def column_names(self, table: str) -> set[str] | None:
        cols = self.columns.get(table)
        return None if cols is None else set(cols)

    def column_type(self, table: str, column: str) -> str:
        col = self.columns.get(table, {}).get(column)
        return col.type if col else ""

    # --- факты -----------------------------------------------------------------------

    def facts(self, table: str, kind: FactKind | None = None) -> list[Fact]:
        facts = self._by_table.get(table, [])
        return [f for f in facts if kind is None or f.kind is kind]

    def rejected(self, table: str, kind: FactKind | None = None) -> list[Fact]:
        """Факты, которые человек отклонил (ответ «нет, это разные данные» и подобные): проверкам они не указание, но решение видно."""
        return [f for f in self._rejected.get(table.lower(), []) if kind is None or f.kind is kind]

    def has_facts(self, table: str) -> bool:
        return bool(self._by_table.get(table))

    def keys(self, table: str) -> list[KeyFact]:
        result = []
        for fact in self.facts(table):
            if fact.kind not in (FactKind.KEY, FactKind.GRAIN):
                continue
            if fact.data.get("unique") is False:
                continue
            cols = frozenset(_lower_list(fact.data.get("columns")))
            if cols:
                result.append(KeyFact(fact, cols))
        return result

    def relations_to(self, table: str) -> list[Fact]:
        """Связи, у которых `to` — эта таблица (факт может лежать у любой таблицы)."""
        result = []
        for facts in self._by_table.values():
            for fact in facts:
                if fact.kind is FactKind.RELATION and str(fact.data.get("to", "")).lower() == table:
                    result.append(fact)
        return result

    def dates(self, table: str) -> list[DateFact]:
        result = []
        for fact in self.facts(table, FactKind.DATE):
            col = str(fact.data.get("column", "")).lower()
            if not col:
                continue
            role = str(fact.data.get("role", "")).lower()
            result.append(DateFact(fact, col, role in _MAIN_ROLES, role))
        return result

    def validity_columns(self, table: str) -> set[str]:
        """Колонки «с … по …» из знаний (роль valid_from/valid_to). Они не соперники главной даты."""
        cols = {d.column for d in self.dates(table) if d.role in _VALIDITY_ROLES}
        for d in self.dates(table):
            if d.role in _VALIDITY_ROLES and d.fact.data.get("pair"):
                cols.add(str(d.fact.data["pair"]).lower())
        return cols

    def name_hints(self, table: str) -> dict[str, set[str]]:
        """Догадки по именам колонок (только усиливают, знанием не считаются): validity, version, deleted, current."""
        names = self.columns.get(table, {})
        return {
            "validity": {n for n in names if _VALIDITY_NAME.match(n)},
            "version": {n for n in names if _VERSION_NAME.match(n)},
            "deleted": {n for n in names if _DELETE_NAME.match(n)},
            "current": {n for n in names if _CURRENT_NAME.match(n)},
        }

    def competing_dates(self, table: str, column: str) -> set[str]:
        """Другие даты таблицы, которые могут оказаться «главной»: без пары «с … по …» и без служебных колонок."""
        known = {d.column for d in self.dates(table) if d.role not in _VALIDITY_ROLES}
        cols = (known | self.date_typed_columns(table)) - {column}
        skip = self.validity_columns(table) | {n for n in self.name_hints(table)["validity"]}
        # конец того же события: `role: other`, `pair` — колонка начала. При отборе по началу это не соперник.
        skip |= {
            d.column
            for d in self.dates(table)
            if d.role not in _VALIDITY_ROLES and str(d.fact.data.get("pair", "")).lower() == column
        }
        return {c for c in cols if c not in skip and not _AUDIT_NAME.search(c)}

    def date_typed_columns(self, table: str) -> set[str]:
        cols = self.columns.get(table, {})
        return {name for name, c in cols.items() if _DATE_TYPE.search(c.type)}

    def is_dateish(self, table: str, column: str) -> bool:
        if any(d.column == column for d in self.dates(table)):
            return True
        return column in self.date_typed_columns(table)

    def non_additive(self, table: str, column: str) -> list[Fact]:
        """Меры, помеченные `additive: нет` (балл, температура, доля, цена за единицу)."""
        return [
            f for f in self.measures(table, column)
            if str(f.data.get("additive", "")).lower() in ("нет", "no", "false", "none", "not_additive")
            and f.data.get("kind") != MIXED_UNITS_KIND  # разные единицы в строках: решает проверка единиц (ответ `unit_policy`), а не запрет суммы
        ]

    def column_unit(self, table: str, column: str) -> str | None:
        """Единица колонки: из знания `unit` или из описания колонки."""
        for fact in self.units(table, column):
            if fact.data.get("unit"):
                return str(fact.data["unit"])
        col = self.columns.get(table, {}).get(column)
        return col.unit if col is not None and col.unit else None

    def timezone_of(self, table: str, column: str) -> str | None:
        """utc_stored / unknown из знания `date.timezone`; None — знания нет."""
        for d in self.dates(table):
            if d.column == column and d.fact.data.get("timezone"):
                return str(d.fact.data["timezone"]).lower()
        return None

    def units(self, table: str, column: str) -> list[Fact]:
        found = [
            f
            for f in self.facts(table, FactKind.UNIT)
            if str(f.data.get("column", "")).lower() == column
        ]
        if not found:  # у меры с разными единицами в строках колонка единицы названа в самом факте меры
            found = [f for f in self.facts(table, FactKind.MEASURE)
                     if f.data.get("kind") == MIXED_UNITS_KIND and str(f.data.get("name", "")).lower() == column and f.data.get("unit_column")]
        return found

    def measures(self, table: str, column: str) -> list[Fact]:
        result = []
        for fact in self.facts(table, FactKind.MEASURE):
            name = str(fact.data.get("name", "")).lower()
            sql = str(fact.data.get("sql", "")).lower()
            if name == column or re.search(rf"\b{re.escape(column)}\b", sql):
                result.append(fact)
        return result


def is_not_over_time(fact: Fact) -> bool:
    return str(fact.data.get("additive", "")).lower() in _NOT_OVER_TIME
