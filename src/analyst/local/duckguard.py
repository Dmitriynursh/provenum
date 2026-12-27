"""Защита для диалекта DuckDB (местные запросы по файлам, ТЗ 3.6 и 3.8).

Разбирает запрос разборщиком самой DuckDB (``json_serialize_sql``): дерево то же, по которому DuckDB будет выполнять.
Один оператор, только SELECT, список разрешённых функций и операторов, таблицы только из списка загруженных (или имена WITH),
любой незнакомый узел дерева — отказ. Чтение файлов и сеть закрыты по списку и независимо от него: любая функция,
которой нет в списке разрешённых, получает отказ; путь в FROM, ``COPY``, ``ATTACH``, ``INSTALL``, ``LOAD``, ``PRAGMA``, ``SET``,
``getenv`` и подобное отклоняются. Коды отказов те же, что у защиты PostgreSQL.

Парсинг идёт в этом процессе (только разбор, выполнения нет) через отдельное соединение с закрытым внешним доступом.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterable, Mapping
from typing import Any

from analyst.contracts import GuardDecision, Query, Verdict
from analyst.guard.params import BindError, bind

MAX_SQL_CHARS = 500_000
MAX_DEPTH = 200

_ALLOWED_CLASSES = frozenset(
    "CONSTANT COLUMN_REF FUNCTION COMPARISON CONJUNCTION CASE CAST BETWEEN OPERATOR SUBQUERY WINDOW STAR PARAMETER COLLATE LAMBDA TYPE "
    "POSITIONAL_REFERENCE LAMBDA_REF".split()
)
_ALLOWED_STRUCT = frozenset(
    "SELECT_NODE SET_OPERATION_NODE RECURSIVE_CTE_NODE CTE_NODE BASE_TABLE SUBQUERY JOIN EMPTY EXPRESSION_LIST TABLE_FUNCTION "
    "LIMIT_MODIFIER LIMIT_PERCENT_MODIFIER ORDER_MODIFIER DISTINCT_MODIFIER".split()
)
_DENIED_STRUCT = {
    "PIVOT": "PIVOT и UNPIVOT",
    "SHOW_REF": "SHOW",
    "COLUMN_DATA": "готовые данные в запросе",
    "DELIM_GET": "внутренний узел",
}

# Функции, которые никогда не разрешаются (чтение файлов и сети, настройки, каталог, выполнение чужого текста).
_FORBIDDEN_PREFIX = (
    "read_", "parquet_", "csv_", "json_read", "iceberg", "delta_", "glob", "sniff_", "duckdb_", "pragma_", "getenv", "current_setting",
    "query", "load_", "install", "which_secret", "write_log", "checkpoint", "force_", "getvariable", "current_query", "list_files",
    "http", "httpfs", "s3_", "azure", "gcs", "st_read", "excel", "spatial", "sqlite_", "postgres_", "mysql_", "arrow_scan", "pandas_scan", "py_",
    "from_json_strict_file", "disable_", "enable_", "stats", "approx_database", "vss_", "hnsw",
)
_FORBIDDEN_EXACT = frozenset(
    "getenv setenv current_setting query query_table read_text read_blob glob parquet_scan parquet_metadata parquet_schema parquet_file_metadata "
    "parquet_kv_metadata parquet_bloom_probe sniff_csv which_secret write_log checkpoint force_checkpoint current_query getvariable "
    "duckdb_settings duckdb_tables duckdb_views duckdb_columns duckdb_functions duckdb_extensions duckdb_secrets duckdb_databases "
    "load install read_csv read_csv_auto read_json read_ndjson read_json_auto read_parquet current_schemas current_schema current_database "
    "txid_current pg_sleep sleep_ms".split()
)

_AGG = "count sum avg min max first last any_value arg_min arg_max argmin argmax max_by min_by bool_and bool_or bit_and bit_or bit_xor " \
       "string_agg group_concat listagg list array_agg median mode quantile quantile_cont quantile_disc percentile_cont percentile_disc " \
       "stddev stddev_pop stddev_samp var_pop var_samp variance covar_pop covar_samp corr regr_slope regr_intercept regr_r2 regr_count " \
       "regr_avgx regr_avgy regr_sxx regr_syy regr_sxy approx_count_distinct approx_quantile histogram entropy kurtosis skewness product " \
       "fsum favg kahan_sum sumkahan mad count_star countif sum_no_overflow bitstring_agg first_value last_value nth_value".split()
_WIN = "row_number rank dense_rank percent_rank cume_dist ntile lag lead".split()
_MATH = "abs ceil ceiling floor round round_even trunc truncate sign sqrt cbrt pow power exp ln log log2 log10 mod fmod sin cos tan asin acos " \
        "atan atan2 sinh cosh tanh asinh acosh atanh cot pi degrees radians gcd lcm factorial isnan isinf isfinite bit_count random greatest least " \
        "nextafter even signbit trunc xor".split()
_STR = "lower upper lcase ucase length strlen len char_length character_length octet_length bit_length substr substring left right trim ltrim rtrim " \
       "lpad rpad replace translate split_part string_split str_split string_split_regex split regexp_matches regexp_replace regexp_extract " \
       "regexp_extract_all regexp_full_match regexp_split_to_array regexp_split_to_table contains starts_with ends_with prefix suffix concat " \
       "concat_ws format printf repeat reverse strpos position instr initcap ascii chr md5 sha256 sha1 hash levenshtein jaccard jaro_winkler " \
       "jaro_similarity damerau_levenshtein hamming mismatches editdist3 unicode ord nfc_normalize strip_accents to_base from_base format_bytes " \
       "formatreadablesize format_readable_size array_to_string like_escape not_like_escape ilike_escape not_ilike_escape glob_match " \
       "text_contains rtrim ltrim bin hex unhex from_hex to_hex base64 from_base64 url_encode url_decode ".split()
_TIME = "date_trunc datetrunc date_part datepart extract date_diff datediff date_add date_sub datesub age make_date make_time make_timestamp " \
        "make_timestamptz now current_date current_time current_timestamp today get_current_timestamp get_current_time epoch epoch_ms epoch_us " \
        "epoch_ns strftime strptime to_timestamp last_day dayofweek dayofmonth dayofyear month year quarter week weekday isodow isoyear yearweek " \
        "monthname dayname century decade millennium hour minute second millisecond microsecond to_days to_years to_months to_hours to_minutes " \
        "to_seconds to_milliseconds to_microseconds to_decades to_centuries to_weeks time_bucket timezone timezone_hour timezone_minute " \
        "date_trunc greatest least julian era ceil floor try_strptime isfinite isinf".split()
_LIST = "list_value list_pack unnest generate_series range flatten list_distinct list_unique list_sort list_reverse_sort list_contains list_has " \
        "list_has_any list_has_all list_position list_indexof list_aggregate list_aggr list_filter list_transform list_apply list_reduce list_zip " \
        "list_concat list_cat list_append list_prepend list_resize list_select list_where list_slice list_extract list_element list_first list_last " \
        "list_min list_max list_sum list_avg list_count list_median list_mode list_stddev_samp list_var_samp list_product list_bool_and list_bool_or " \
        "list_string_agg list_intersect list_cosine_similarity list_distance list_dot_product list_inner_product array_length array_contains " \
        "array_position array_slice array_extract array_distinct array_sort array_reverse_sort array_concat array_cat array_append array_prepend " \
        "array_has array_has_any array_has_all array_zip array_transform array_filter array_reduce array_aggregate array_resize array_unique " \
        "array_to_string array_value array_cosine_similarity array_distance array_dot_product array_cross_product array_inner_product " \
        "cardinality element_at len map_from_entries range repeat_row".split()
_STRUCT = "struct_pack struct_extract struct_insert row map map_keys map_values map_extract map_entries map_contains map_concat map_from_entries " \
          "map_extract_value union_value union_extract union_tag union_pack variant_extract".split()
_JSON = "json_extract json_extract_string json_extract_path json_extract_path_text json_array_length json_type json_valid json_keys json_contains " \
        "json_object json_array json_merge_patch json_quote json_structure json_transform json_group_array json_group_object to_json " \
        "from_json json_serialize_sql".split()
_COND = "coalesce nullif ifnull nvl if iif typeof try error_if constant_or_null isnull".split()
_MISC = "uuid gen_random_uuid uuidv4 uuid_extract_version version current_user session_user md5_number md5_number_lower md5_number_upper " \
        "bit_length bitstring get_bit set_bit bit_position txid".split()
_ALLOWED_FUNCTIONS = frozenset((_AGG + _WIN + _MATH + _STR + _TIME + _LIST + _STRUCT + _JSON + _COND + _MISC)) - _FORBIDDEN_EXACT - {"json_serialize_sql", "version", "current_user", "session_user", "txid"}
_TABLE_FUNCTIONS = frozenset("range generate_series unnest json_each json_tree regexp_split_to_table list_unnest".split())

_OPERATORS = frozenset(
    "+ - * / % ^ ** // || & | # ~ << >> = == <> != < > <= >= !~~ ~~ ~~* !~~* ~~~ !~ ~* !~* @> <@ && -> ->> ?| ?& @@ @? !__postfix "
    "like_escape not_like_escape ilike_escape not_ilike_escape <-> <=> <#> array_extract struct_extract not and or is_null is_not_null IS_DISTINCT_FROM IS_NOT_DISTINCT_FROM @ ^@ || COMPARE_IN COMPARE_NOT_IN "
    "OPERATOR_NOT OPERATOR_IS_NULL OPERATOR_IS_NOT_NULL ARRAY_EXTRACT STRUCT_EXTRACT ARRAY_SLICE ARRAY_CONSTRUCTOR ROW".split()
)
_BAD_OPERATOR_HINT = "OPERATOR(схема.знак) в диалекте DuckDB не поддерживается"

_STATEMENT_NAMES = {
    "copy": "COPY", "attach": "ATTACH", "detach": "DETACH", "install": "INSTALL", "load": "LOAD", "pragma": "PRAGMA", "set": "SET", "reset": "RESET",
    "call": "CALL", "create": "CREATE", "drop": "DROP", "alter": "ALTER", "insert": "INSERT", "update": "UPDATE", "delete": "DELETE", "export": "EXPORT",
    "import": "IMPORT", "explain": "EXPLAIN", "describe": "DESCRIBE", "show": "SHOW", "summarize": "SUMMARIZE", "vacuum": "VACUUM", "analyze": "ANALYZE",
    "checkpoint": "CHECKPOINT", "begin": "управление транзакцией", "commit": "управление транзакцией", "rollback": "управление транзакцией",
    "prepare": "PREPARE", "execute": "EXECUTE", "use": "USE", "merge": "MERGE", "truncate": "TRUNCATE", "comment": "COMMENT", "grant": "GRANT",
}

_PATHLIKE = re.compile(r"[\\/:.*?]")
_PARSE_LOCK = threading.Lock()
_PARSER: Any = None


def _parser():
    """Соединение только для разбора: внешний доступ закрыт, настройки заперты, расширения не загружаются."""
    global _PARSER
    if _PARSER is None:
        import duckdb

        con = duckdb.connect(":memory:", config={"autoinstall_known_extensions": False, "autoload_known_extensions": False,
                                                 "allow_community_extensions": False, "allow_unsigned_extensions": False})
        con.execute("SET enable_external_access=false")
        con.execute("SET lock_configuration=true")
        _PARSER = con
    return _PARSER


def parse_sql(sql: str) -> dict:
    with _PARSE_LOCK:
        raw = _parser().execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0]
    return json.loads(raw)


class _Deny(Exception):
    def __init__(self, verdict: Verdict, code: str, message: str, fix: str = "") -> None:
        self.verdict, self.code, self.message, self.fix = verdict, code, message, fix


def _deny(code: str, message: str, fix: str = "Перепишите запрос обычным SELECT по загруженным таблицам.") -> _Deny:
    return _Deny(Verdict.DENY, code, message, fix)


def _ask(code: str, message: str, fix: str = "Попросите человека разрешить или используйте другую функцию.") -> _Deny:
    return _Deny(Verdict.ASK, code, message, fix)


class DuckGuard:
    """``tables`` — имена загруженных таблиц (файлы, результаты шагов, снимки базы). ``extra_functions`` — разрешённые человеком."""

    def __init__(self, tables: Iterable[str] = (), extra_functions: Iterable[str] = ()) -> None:
        self._tables = frozenset(t.lower() for t in tables)
        self._extra = frozenset(f.lower() for f in extra_functions)

    def with_tables(self, tables: Iterable[str]) -> DuckGuard:
        return DuckGuard(tables, self._extra)

    def allow_function(self, name: str) -> DuckGuard:
        if name.lower() in _FORBIDDEN_EXACT or name.lower().startswith(_FORBIDDEN_PREFIX):
            return self  # запрещённое человек не разрешит
        return DuckGuard(self._tables, self._extra | {name.lower()})

    # --- вход -----------------------------------------------------------------------------------------------------

    def decide(self, query: Query) -> GuardDecision:
        try:
            return self._decide(query)
        except _Deny as d:
            return GuardDecision(d.verdict, d.code, d.message, d.fix)
        except RecursionError:
            return GuardDecision(Verdict.DENY, "too_deep", "Запрос слишком глубоко вложен.", "Упростите запрос.")
        except Exception as e:  # noqa: BLE001 - сомнение — отказ
            return GuardDecision(Verdict.DENY, "guard_error", f"Защита не смогла разобрать запрос ({type(e).__name__}).", "Перепишите запрос проще.")

    def _decide(self, query: Query) -> GuardDecision:
        sql = query.sql
        if not isinstance(sql, str) or not sql.strip():
            raise _deny("empty", "Пустой запрос.", "Напишите SELECT.")
        if len(sql) > MAX_SQL_CHARS:
            raise _deny("too_long", "Запрос слишком длинный.", "Сократите запрос.")
        if "\x00" in sql:
            raise _deny("parse_error", "В запросе нулевой символ.", "Уберите его.")
        try:
            bound = bind(sql, query.params)
        except BindError as e:
            raise _deny(e.code, e.message, e.fix) from None
        tree = parse_sql(bound.text)
        if tree.get("error"):
            msg = str(tree.get("error_message", ""))
            if tree.get("error_type") == "not implemented" or "Only SELECT" in msg:
                kind = _first_word(bound.text)
                name = _STATEMENT_NAMES.get(kind, kind.upper() or "другая команда")
                raise _deny("not_select", f"Разрешён только SELECT, а здесь {name}.", "Перепишите как SELECT или попросите человека выполнить это самому.")
            raise _deny("parse_error", "Запрос не разобран: " + msg.splitlines()[0][:200], "Исправьте синтаксис.")
        stmts = tree.get("statements") or []
        if not stmts:
            raise _deny("empty", "В запросе нет оператора.", "Напишите SELECT.")
        if len(stmts) > 1:
            raise _deny("multi_statement", "В запросе несколько операторов.", "Отправьте один SELECT без «;» посередине.")
        scan = _Scan(nparams=len(bound.args))
        self._node(stmts[0]["node"], frozenset(), scan, 0)
        return GuardDecision(Verdict.ALLOW, "ok", tables=tuple(sorted(scan.tables)), functions=tuple(sorted(scan.functions)))

    # --- обход дерева --------------------------------------------------------------------------------------------------

    def _node(self, n: Mapping, ctes: frozenset[str], scan: _Scan, depth: int) -> None:
        """Видимость имён WITH как у самой DuckDB (проверено по её поведению): тело WITH видит внешние имена и объявленные РАНЬШЕ;
        своё имя и объявленные позже не видит (там берётся настоящая таблица или файл); своё имя видит только рекурсивная часть
        настоящего RECURSIVE_CTE_NODE. Основной запрос видит все имена своего WITH."""
        if depth > MAX_DEPTH:
            raise _deny("too_deep", "Запрос слишком глубоко вложен.", "Упростите запрос.")
        t = n.get("type")
        if t not in ("SELECT_NODE", "SET_OPERATION_NODE", "RECURSIVE_CTE_NODE", "CTE_NODE"):
            raise _deny("not_allowed_construct", f"Узел запроса {t} не разрешён.")
        visible = set(ctes)
        for ent in (n.get("cte_map") or {}).get("map", []):
            name = str(ent["key"]).lower()
            if _PATHLIKE.search(name) or "'" in name:
                raise _deny("forbidden_relation", "Имя в WITH похоже на путь к файлу.", "Назовите WITH обычным именем из латиницы, цифр и _.")
            self._node(ent["value"]["query_node"], frozenset(visible), scan, depth + 1)
            visible.add(name)
        inner = frozenset(visible)
        own = str(n.get("cte_name", "")).lower() if t == "RECURSIVE_CTE_NODE" else ""
        for k, v in n.items():
            if k == "cte_map":
                continue
            self._walk(v, inner | {own} if own and k == "right" else inner, scan, depth + 1, key=k)

    def _walk(self, o: Any, ctes: frozenset[str], scan: _Scan, depth: int, key: str = "") -> None:
        if depth > MAX_DEPTH:
            raise _deny("too_deep", "Запрос слишком глубоко вложен.", "Упростите запрос.")
        if isinstance(o, list):
            for x in o:
                self._walk(x, ctes, scan, depth + 1, key)
            return
        if not isinstance(o, dict):
            return
        cls, typ = o.get("class"), o.get("type")
        if cls is None and typ in ("SELECT_NODE", "SET_OPERATION_NODE", "RECURSIVE_CTE_NODE", "CTE_NODE"):
            self._node(o, ctes, scan, depth + 1)
            return
        if key == "sample" and o:
            raise _deny("not_allowed_construct", "TABLESAMPLE и SAMPLE не разрешены.")
        if key == "at_clause" and o:
            raise _deny("not_allowed_construct", "Запрос по версии (AT) не разрешён.")
        if cls is not None:
            if cls not in _ALLOWED_CLASSES:
                raise _deny("not_allowed_construct", f"В запросе есть конструкция, которой нет в списке разрешённых: {cls}.")
            if cls == "FUNCTION":
                self._function(o, scan)
            elif cls == "OPERATOR":
                self._operator(o)
            elif cls == "PARAMETER":
                if not 1 <= _param_number(o) <= scan.nparams:
                    raise _deny("raw_param", "Параметр без привязки.", "Пишите параметры как {{имя}}.")
            elif cls == "SUBQUERY":
                sub = o.get("subquery") or {}
                self._node(sub["node"], ctes, scan, depth + 1)
                for k, v in o.items():
                    if k != "subquery":
                        self._walk(v, ctes, scan, depth + 1, k)
                return
            elif cls == "WINDOW":
                pass
        elif typ is not None:
            if typ in _DENIED_STRUCT:
                raise _deny("not_allowed_construct", f"{_DENIED_STRUCT[typ]} в запросе не разрешены.")
            if typ in _ALLOWED_STRUCT:
                if typ == "BASE_TABLE":
                    self._base_table(o, ctes, scan)
                elif typ == "TABLE_FUNCTION":
                    self._table_function(o, scan)
                elif typ == "SUBQUERY":
                    sub = o.get("subquery") or {}
                    self._node(sub["node"], ctes, scan, depth + 1)
                    for k, v in o.items():
                        if k != "subquery":
                            self._walk(v, ctes, scan, depth + 1, k)
                    return
            elif key in ("from_table", "left", "right", "child", "node") or typ.endswith("_NODE") or typ.endswith("_TABLE") or typ in ("PIVOT", "SHOW_REF"):
                raise _deny("not_allowed_construct", f"В запросе есть конструкция, которой нет в списке разрешённых: {typ}.")
        for k, v in o.items():
            self._walk(v, ctes, scan, depth + 1, k)

    def _base_table(self, o: Mapping, ctes: frozenset[str], scan: _Scan) -> None:
        name = str(o.get("table_name", ""))
        schema, catalog = str(o.get("schema_name", "")), str(o.get("catalog_name", ""))
        if catalog and catalog.lower() not in ("memory", "temp"):
            raise _deny("cross_database", "Обращение к другой базе.", "Используйте таблицы проекта.")
        if schema and schema.lower() not in ("main",):
            if schema.lower() == "information_schema" and name.lower() in ("columns", "tables"):
                scan.tables.add(f"information_schema.{name.lower()}")
                return
            raise _deny("forbidden_relation", f"Схема {schema} закрыта.", "Используйте таблицы проекта.")
        low = name.lower()
        if not schema and low in ctes:
            return
        if low in self._tables:
            scan.tables.add(low)
            return
        if re.search(r"[\\/.:*?]|^\s*$", name) or "'" in name:
            raise _deny("forbidden_relation", "Путь к файлу в FROM не разрешён: файлы читает только загрузка.", "Загрузите файл и обращайтесь к таблице по имени.")
        raise _deny("unknown_relation", f"Нет такой таблицы: «{name}».", "Используйте загруженные таблицы проекта.")

    def _table_function(self, o: Mapping, scan: _Scan) -> None:
        f = o.get("function") or {}
        name = str(f.get("function_name", "")).lower()
        if f.get("schema") or f.get("catalog"):
            raise _deny("forbidden_function", f"Табличная функция {name} с указанием схемы не разрешена.")
        if name not in _TABLE_FUNCTIONS and name not in self._extra:
            if _is_forbidden(name):
                raise _deny("forbidden_function", f"Табличная функция {name} запрещена: она читает файлы, сеть или настройки.", "Уберите её из запроса.")
            raise _deny("forbidden_function", f"Табличная функция {name} не разрешена.", "Используйте загруженные таблицы.")
        scan.functions.add(name)

    def _function(self, o: Mapping, scan: _Scan) -> None:
        name = str(o.get("function_name", ""))
        low = name.lower()
        if o.get("is_operator"):
            self._operator(o)
            return
        if o.get("schema") or o.get("catalog"):
            raise _deny("forbidden_function", f"Функция {name} с указанием схемы не разрешена.", "Вызывайте функции по имени.")
        if _is_forbidden(low):
            raise _deny("forbidden_function", f"Функция {name} запрещена: она читает файлы, сеть, настройки или выполняет чужой текст.", "Уберите её из запроса.")
        if low not in _ALLOWED_FUNCTIONS and low not in self._extra:
            raise _ask("unknown_function", f"Функции {name} нет в списке разрешённых.", "Попросите человека разрешить функцию или используйте разрешённую.")
        scan.functions.add(low)

    def _operator(self, o: Mapping) -> None:
        name = str(o.get("function_name") or o.get("type") or "")
        if o.get("class") == "OPERATOR":
            return  # IN, ARRAY_EXTRACT, STRUCT_EXTRACT, NOT и подобные: разобраны как узлы, функции внутри проверятся при обходе
        if name not in _OPERATORS:
            raise _ask("unknown_operator", f"Оператора {name} нет в списке разрешённых.", "Используйте функцию или обычный оператор.")


def _is_forbidden(low: str) -> bool:
    return low in _FORBIDDEN_EXACT or low.startswith(_FORBIDDEN_PREFIX)


def _first_word(sql: str) -> str:
    m = re.match(r"\s*(?:/\*.*?\*/\s*|--[^\n]*\n\s*)*([A-Za-z_]+)", sql, re.S)
    return m.group(1).lower() if m else ""


def _param_number(o: Mapping) -> int:
    ident = o.get("identifier")
    try:
        return int(ident)
    except (TypeError, ValueError):
        return 0


class _Scan:
    def __init__(self, nparams: int) -> None:
        self.nparams = nparams
        self.tables: set[str] = set()
        self.functions: set[str] = set()
