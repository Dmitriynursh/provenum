"""Имена полей ``Fact.data`` и допустимые значения: единый список для ядра (пишет) и проверок (читают).

Имя поля или значение здесь — договор: меняется только вместе с проверками. Тест ``tests/knowledge/test_fields.py`` проверяет, что в
знаниях, которые находит ядро, нет полей и значений вне этого списка. Читать так::

    from analyst.knowledge import fields as F
    if fact.kind is FactKind.TABLE and fact.data.get(F.ROLE) == F.ROLE_SIBLING and fact.data.get(F.OVERLAP_ROWS):
        ...

Вид вопроса (``OpenQuestion.kind``, например ``table_sibling``) — не поле факта: у факта части набора ``role == "часть набора"`` и
поле ``sibling`` (имя таблицы-соседа).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from analyst.contracts import FactKind

# --- общие -----------------------------------------------------------------------------------------------------------------
COLUMN = "column"  # одна колонка (date, code, unit, table «дубли записей»)
COLUMNS = "columns"  # набор колонок (grain, key)
ROLE = "role"
NAME = "name"  # имя меры
SQL = "sql"  # выражение меры
TABLE = "table"  # таблица меры
UNIQUE = "unique"
SAMPLE = "sample"  # знание получено по выборке
ENTITY = "entity"  # колонки объекта (периоды, версии)
DATE = "date"  # колонка даты меры или остатков
DATE_COLUMN = "date_column"
PERSON_CONFIRMED = "person_confirmed"

# --- даты ------------------------------------------------------------------------------------------------------------------
FORMAT = "format"
MIN = "min"
MAX = "max"
TIMEZONE = "timezone"
PAIR = "pair"  # вторая колонка пары «начало — конец»
OPEN_END = "open_end"
END_INCLUSIVE = "end_inclusive"
ROLE_MAIN, ROLE_OTHER, ROLE_VALID_FROM, ROLE_VALID_TO = "main", "other", "valid_from", "valid_to"
DATE_ROLES = frozenset({ROLE_MAIN, ROLE_OTHER, ROLE_VALID_FROM, ROLE_VALID_TO})

# --- коды и единицы --------------------------------------------------------------------------------------------------------
VALUES = "values"
COUNTS = "counts"
DISTINCT = "distinct"
DICTIONARY = "dictionary"
RARE_VALUES = "rare_values"
UNIT = "unit"
UNIT_COLUMN = "unit_column"
UNIT_LOOKUP = "unit_lookup"
FACTOR = "factor"
UNIT_POLICY = "unit_policy"  # у строк одной величины разные единицы
UNIT_POLICIES = frozenset({"separate", "convert", "as_is"})
CURRENCY_POLICY = "currency_policy"
CURRENCY_POLICIES = frozenset({"separate", "convert", "as_is"})

# --- меры ------------------------------------------------------------------------------------------------------------------
ADDITIVE = "additive"
ADDITIVE_YES, ADDITIVE_NO, ADDITIVE_NOT_BY_TIME = "да", "нет", "не по времени"
ADDITIVE_VALUES = frozenset({ADDITIVE_YES, ADDITIVE_NO, ADDITIVE_NOT_BY_TIME})
KIND = "kind"
DERIVED = "derived"

# --- ключи и версии --------------------------------------------------------------------------------------------------------
NEAR_UNIQUE = "near_unique"
DUPLICATE_ROWS_IN_KEY = "duplicate_rows"
NULL_ROWS = "null_rows"
VERSION = "version"
MULTI_SHARE = "multi_share"
VERSION_PICK = "version_pick"
VERSION_PICKS = frozenset({"last", "first", "all", "by_question"})

# --- связи -----------------------------------------------------------------------------------------------------------------
FROM = "from"
TO = "to"
TO_COLUMNS = "to_columns"
TYPE = "type"
RELATION_TYPES = frozenset({"many_to_one", "one_to_one", "many_to_many"})
MATCHED_SHARE = "matched_share"
DANGLING_ROWS = "dangling_rows"
ONLY_WITH_DATE = "only_with_date"
VERSIONED_BY = "versioned_by"
VERSIONS_PER_CODE = "versions_per_code"
NORMALIZE = "normalize"  # "pad_zeros": совпадает после нулей слева
PAD_TO = "pad_to"
JOIN_HINT = "join_hint"
VERSION_CHOICE = "version_choice"
VERSION_CHOICES = frozenset({"latest", "at_date"})
DANGLING_POLICY = "dangling_policy"
DANGLING_POLICIES = frozenset({"exclude", "keep", "data_error", "data_gap", "intended"})

# --- правила из .sql -------------------------------------------------------------------------------------------------------
SQL_CONDITION = "sql_condition"
APPLIES_TO = "applies_to"
ALWAYS = "always"
VALUES_CHANGED = "values_changed"
INTENDED = "intended"

# --- таблицы ---------------------------------------------------------------------------------------------------------------
ROWS_ESTIMATE = "rows_estimate"
ROWS = "rows"
ROLE_PERIODS = "периоды"  # entity, overlap, from, to
ROLE_SIBLING = "часть набора"  # sibling, date_column, period, sibling_period, overlap_rows, union_policy
ROLE_COPY = "копия"  # copy_of, key, key_share, equal_share, overlap_rows, rows, of_rows
ROLE_STOCK = "остатки"  # date
ROLE_RATES = "курсы"  # date
ROLE_DUPLICATES_NOTE = "дубли записей"  # column (ответ человека: повторы в колонке — дубли)
ROLE_REPEATS_OK = "повторы допустимы"  # column
ROLE_STEP = "шаг"  # создаётся проверками для результата шага; ядро его не пишет
TABLE_ROLES = frozenset({ROLE_PERIODS, ROLE_SIBLING, ROLE_COPY, ROLE_STOCK, ROLE_RATES, ROLE_DUPLICATES_NOTE, ROLE_REPEATS_OK, ROLE_STEP})
FROM_PERIOD, TO_PERIOD, OVERLAP = "from", "to", "overlap"
SIBLING = "sibling"  # имя таблицы-соседа
PERIOD, SIBLING_PERIOD = "period", "sibling_period"
OVERLAP_ROWS = "overlap_rows"  # строк целиком в обеих таблицах (части набора) или в копии и оригинале
UNION_POLICY = "union_policy"
UNION_POLICIES = frozenset({"distinct", "all"})
COPY_OF = "copy_of"
KEY = "key"
KEY_SHARE = "key_share"
EQUAL_SHARE = "equal_share"
OF_ROWS = "of_rows"
EMPTY_COLUMNS = "empty_columns"
DUPLICATE_ROWS = "duplicate_rows"  # на факте table: сколько строк повторяется целиком
DISTINCT_ROWS = "distinct_rows"
KEY_AFTER_DEDUP = "key_after_dedup"  # [["rental_id"], ["a", "b"]]: наборы колонок, однозначные среди различных строк
KEY_AFTER_DEDUP_STATUS = "key_after_dedup_status"  # verified | assumed
KEY_AFTER_DEDUP_DOUBTS = "key_after_dedup_doubts"  # {"колонка,колонка": код сомнения}
KEY_DOUBTS = frozenset({"key_doubt_small", "key_doubt_measure", "key_doubt_spelling", "key_doubt_name", "key_doubt_combo"})
DUPLICATES_POLICY = "duplicates_policy"
DUPLICATES_POLICIES = frozenset({"count_once", "count_all"})

_COMMON = {COLUMN, COLUMNS, ROLE, SAMPLE, PERSON_CONFIRMED}
ALLOWED: dict[FactKind, frozenset[str]] = {
    FactKind.GRAIN: frozenset({COLUMNS, UNIQUE, NEAR_UNIQUE, DUPLICATE_ROWS_IN_KEY, NULL_ROWS, ENTITY, VERSION, MULTI_SHARE, VERSION_PICK, PERSON_CONFIRMED}),
    FactKind.KEY: frozenset({COLUMNS, UNIQUE, NEAR_UNIQUE, DUPLICATE_ROWS_IN_KEY, NULL_ROWS, ENTITY, VERSION, MULTI_SHARE, VERSION_PICK, PERSON_CONFIRMED}),
    FactKind.CODE: frozenset({COLUMN, VALUES, COUNTS, DISTINCT, DICTIONARY, RARE_VALUES, PERSON_CONFIRMED}),
    FactKind.DATE: frozenset({COLUMN, ROLE, FORMAT, MIN, MAX, TIMEZONE, PAIR, OPEN_END, END_INCLUSIVE, PERSON_CONFIRMED}),
    FactKind.MEASURE: frozenset({NAME, SQL, TABLE, ADDITIVE, DATE, KIND, DERIVED, UNIT_COLUMN, PERSON_CONFIRMED}),
    FactKind.UNIT: frozenset({COLUMN, UNIT, UNIT_COLUMN, UNIT_LOOKUP, VALUES, FACTOR, CURRENCY_POLICY, UNIT_POLICY, PERSON_CONFIRMED}),
    FactKind.RELATION: frozenset({
        FROM, TO, TO_COLUMNS, TYPE, MATCHED_SHARE, DANGLING_ROWS, ONLY_WITH_DATE, VERSIONED_BY, VERSIONS_PER_CODE, NORMALIZE, PAD_TO,
        JOIN_HINT, VERSION_CHOICE, DATE_COLUMN, DANGLING_POLICY, PERSON_CONFIRMED,
    }),
    FactKind.RULE: frozenset({SQL_CONDITION, APPLIES_TO, ALWAYS, VALUES_CHANGED, INTENDED, PERSON_CONFIRMED}),
    FactKind.TABLE: frozenset({
        ROLE, ROWS_ESTIMATE, SAMPLE, ROWS, ENTITY, OVERLAP, FROM, TO, DATE, SIBLING, DATE_COLUMN, PERIOD, SIBLING_PERIOD, OVERLAP_ROWS,
        UNION_POLICY, COPY_OF, KEY, KEY_SHARE, EQUAL_SHARE, OF_ROWS, EMPTY_COLUMNS, DUPLICATE_ROWS, DISTINCT_ROWS, KEY_AFTER_DEDUP,
        KEY_AFTER_DEDUP_STATUS, KEY_AFTER_DEDUP_DOUBTS, DUPLICATES_POLICY, COLUMN, PERSON_CONFIRMED,
    }),
}

_ENUMS: dict[tuple[FactKind, str], frozenset[str]] = {
    (FactKind.DATE, ROLE): DATE_ROLES,
    (FactKind.TABLE, ROLE): TABLE_ROLES,
    (FactKind.MEASURE, ADDITIVE): ADDITIVE_VALUES,
    (FactKind.UNIT, CURRENCY_POLICY): CURRENCY_POLICIES,
    (FactKind.UNIT, UNIT_POLICY): UNIT_POLICIES,
    (FactKind.RELATION, TYPE): RELATION_TYPES,
    (FactKind.RELATION, VERSION_CHOICE): VERSION_CHOICES,
    (FactKind.RELATION, DANGLING_POLICY): DANGLING_POLICIES,
    (FactKind.TABLE, UNION_POLICY): UNION_POLICIES,
    (FactKind.TABLE, DUPLICATES_POLICY): DUPLICATES_POLICIES,
    (FactKind.TABLE, KEY_AFTER_DEDUP_STATUS): frozenset({"verified", "assumed"}),
    (FactKind.KEY, VERSION_PICK): VERSION_PICKS,
    (FactKind.GRAIN, VERSION_PICK): VERSION_PICKS,
}


def check_data(kind: FactKind, data: Mapping[str, Any]) -> list[str]:
    """Что в ``data`` вне договора: неизвестные поля и недопустимые значения (пустой список — всё в порядке)."""
    allowed = ALLOWED.get(kind)
    problems = []
    for k, v in data.items():
        if allowed is not None and k not in allowed:
            problems.append(f"{kind.value}: поле «{k}» вне списка")
            continue
        enum = _ENUMS.get((kind, k))
        if enum is not None and v is not None and v not in enum:
            problems.append(f"{kind.value}.{k}: значение «{v}» вне списка {sorted(enum)}")
    return problems
