"""Списки функций, операторов и таблиц для защиты.

Правило: что в списке разрешённых — проходит; что в списке запрещённых — отказ; остальное — вопрос человеку
(для агента вопрос равен отказу). Имена приведены к нижнему регистру, схема ``pg_catalog`` отброшена.
"""

from __future__ import annotations

ALLOWED_FUNCTIONS: frozenset[str] = frozenset(
    """
    count sum avg min max array_agg string_agg bool_and bool_or every json_agg jsonb_agg json_object_agg
    jsonb_object_agg stddev stddev_pop stddev_samp variance var_pop var_samp corr covar_pop covar_samp
    regr_slope regr_intercept regr_r2 regr_count regr_avgx regr_avgy percentile_cont percentile_disc mode
    rank dense_rank percent_rank cume_dist row_number ntile lag lead first_value last_value nth_value
    bit_and bit_or bit_xor any_value
    abs ceil ceiling floor round trunc sqrt cbrt power pow exp ln log log10 mod sign div degrees radians pi
    width_bucket random scale min_scale trim_scale sin cos tan asin acos atan atan2 sinh cosh tanh gcd lcm
    lower upper initcap length char_length character_length octet_length bit_length substr substring left right
    btrim ltrim rtrim trim lpad rpad replace translate split_part concat concat_ws format repeat reverse
    position strpos starts_with regexp_replace regexp_match regexp_matches regexp_split_to_array
    regexp_split_to_table regexp_count regexp_like regexp_instr regexp_substr md5 sha256 ascii chr overlay
    to_char to_number to_date to_timestamp string_to_array string_to_table array_to_string encode decode
    quote_literal quote_ident
    now date_trunc date_part extract age make_date make_time make_timestamp make_timestamptz make_interval
    date_bin date_add date_subtract justify_days justify_hours justify_interval isfinite timezone
    clock_timestamp statement_timestamp transaction_timestamp timeofday generate_series
    array_length array_upper array_lower array_ndims array_dims cardinality array_append array_prepend
    array_cat array_remove array_replace array_position array_positions array_fill unnest
    json_build_object jsonb_build_object json_build_array jsonb_build_array json_extract_path
    jsonb_extract_path json_extract_path_text jsonb_extract_path_text jsonb_array_elements
    jsonb_array_elements_text json_array_elements json_array_elements_text jsonb_each jsonb_each_text
    json_each json_each_text jsonb_object_keys json_object_keys jsonb_typeof json_typeof jsonb_array_length
    json_array_length to_json to_jsonb row_to_json jsonb_pretty jsonb_set jsonb_strip_nulls json_strip_nulls
    jsonb_path_exists jsonb_path_query jsonb_path_query_array jsonb_path_query_first jsonb_path_match
    jsonb_insert jsonb_concat
    pg_typeof pg_size_pretty pg_relation_size pg_total_relation_size pg_table_size pg_database_size
    current_database current_schema version like_escape similar_to_escape similar_escape
    lower_inc upper_inc isempty bit_count
    """.split()
)

# Известно, что опасны (запись, файлы, сервер, блокировки, выполнение чужого текста запроса).
FORBIDDEN_FUNCTIONS: frozenset[str] = frozenset(
    """
    set_config nextval setval currval lastval pg_notify pg_sleep pg_sleep_for pg_sleep_until
    pg_terminate_backend pg_cancel_backend pg_reload_conf pg_rotate_logfile pg_switch_wal
    pg_export_snapshot pg_import_system_collations pg_stat_file pg_ls_dir pg_current_logfile
    query_to_xml query_to_xml_and_xmlschema query_to_xmlschema table_to_xml table_to_xml_and_xmlschema
    table_to_xmlschema schema_to_xml schema_to_xml_and_xmlschema schema_to_xmlschema database_to_xml
    database_to_xml_and_xmlschema database_to_xmlschema cursor_to_xml
    dblink dblink_exec dblink_connect dblink_send_query dblink_open dblink_fetch
    lo_import lo_export lo_create lo_unlink lo_open lo_get lo_put lo_from_bytea loread lowrite
    uuid_generate_v1 uuid_generate_v1mc
    pg_read_file pg_read_binary_file pg_logical_emit_message pg_promote pg_start_backup pg_stop_backup
    pg_backup_start pg_backup_stop pg_create_restore_point pg_drop_replication_slot
    pg_create_physical_replication_slot pg_create_logical_replication_slot copy_from_program
    """.split()
)

FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "lo_",
    "dblink",
    "pg_advisory",
    "pg_read_",
    "pg_ls_",
    "pg_logical",
    "pg_replication",
    "pg_create_",
    "pg_drop_",
    "pg_stat_reset",
    "pg_wal_replay",
    "pg_file_",
    "pg_try_advisory",
    "pg_terminate",
    "pg_cancel",
)

# Операторы, которые не вызывают чужих функций. Остальные — вопрос человеку; с указанием схемы — отказ.
ALLOWED_OPERATORS: frozenset[str] = frozenset(
    """
    + - * / % ^ = <> != < > <= >= || ~~ !~~ ~~* !~~* ~ ~* !~ !~* @> <@ && -> ->> #> #>> ? ?| ?& @? @@ #-
    << >> &< &> -|- @ |/ ||/ & | # <<= >>=
    <-> <<-> <->> <<->> <% %> <<% %>> #= %% %# ^@ ^<@ ^@> @? ^~
    """.split()
)

# Таблицы и представления, из которых читать нельзя никому: хэши паролей, настройки доступа, большие объекты.
FORBIDDEN_RELATIONS: frozenset[str] = frozenset(
    """
    pg_authid pg_shadow pg_user_mapping pg_largeobject pg_subscription pg_file_settings pg_hba_file_rules
    pg_ident_file_mappings pg_user_mappings pg_largeobject_metadata
    """.split()
)


def normalize_function(parts: list[str]) -> tuple[str, str | None]:
    """Возвращает (имя, схема). Схему ``pg_catalog`` отбрасываем: так её пишет сам разбор для extract, trim и т. п."""
    if len(parts) == 1:
        return parts[0], None
    schema, name = parts[-2], parts[-1]
    if len(parts) == 2 and schema == "pg_catalog":
        return name, None
    return name, schema


def is_forbidden_function(name: str) -> bool:
    return name in FORBIDDEN_FUNCTIONS or name.startswith(FORBIDDEN_PREFIXES)


# Системные таблицы, которые читает агент. Остальное (pg_proc с текстами функций, pg_views, pg_foreign_server …) — только
# человек и готовые запросы изучения (sources/catalog.py): в телах функций и параметрах серверов лежат пароли.
AGENT_SYSTEM_TABLES: frozenset[str] = frozenset(
    f"information_schema.{t}"
    for t in ("columns", "tables", "table_constraints", "key_column_usage", "referential_constraints", "constraint_column_usage")
)
