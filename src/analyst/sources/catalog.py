"""Закрытый набор готовых запросов к каталогу базы.

Защита не пускает ``format_type``, ``obj_description`` и им подобные: они не нужны ни агенту, ни аналитику. Для
изучения базы они нужны, но ослаблять защиту ради этого нельзя. Поэтому тексты ниже написаны здесь, не принимают
параметров, и ``PostgresExecutor.run_catalog`` выполняет только их по имени. Они всё равно проходят ``Guard`` (с
добавкой трёх функций, действующей только для этого набора) и идут в сеансе на чтение, с пределами и автором CHECK.
"""

from __future__ import annotations

# Функции, которые нужны только запросам этого набора. Пишем их с pg_catalog, чтобы одноимённая функция из
# пользовательской схемы не подменила встроенную.
CATALOG_FUNCTIONS: tuple[str, ...] = (
    "format_type", "obj_description", "col_description",
    "has_schema_privilege", "has_table_privilege", "has_any_column_privilege", "has_column_privilege",  # только для признака «роль может читать»
)

_SYSTEM = "n.nspname !~ '^pg_' and n.nspname <> 'information_schema'"

CATALOG_QUERIES: dict[str, str] = {
    "columns": f"""
select n.nspname as schema_name, c.relname as table_name, c.relkind::text as kind,
       c.reltuples::bigint as rows_estimate,
       pg_catalog.obj_description(c.oid, 'pg_class') as table_comment,
       a.attnum::int as ordinal, a.attname::text as column_name,
       pg_catalog.format_type(a.atttypid, a.atttypmod) as column_type,
       a.attnotnull as not_null,
       pg_catalog.col_description(c.oid, a.attnum::int) as column_comment,
       (pg_catalog.has_schema_privilege(n.oid, 'USAGE')
        and (pg_catalog.has_table_privilege(c.oid, 'SELECT') or pg_catalog.has_any_column_privilege(c.oid, 'SELECT'))) as can_read,
       (pg_catalog.has_schema_privilege(n.oid, 'USAGE') and pg_catalog.has_column_privilege(c.oid, a.attnum, 'SELECT')) as column_can_read
from pg_class c
join pg_namespace n on n.oid = c.relnamespace
join pg_attribute a on a.attrelid = c.oid
where c.relkind in ('r', 'p', 'v', 'm') and a.attnum > 0 and not a.attisdropped and {_SYSTEM}
order by n.nspname, c.relname, a.attnum
""",
    "constraints": f"""
select n.nspname as schema_name, c.relname as table_name, con.conname::text as constraint_name,
       con.contype::text as kind,
       (select array_agg(a.attname::text order by k.ord)
          from unnest(con.conkey) with ordinality as k(attnum, ord)
          join pg_attribute a on a.attrelid = con.conrelid and a.attnum = k.attnum) as columns,
       fn.nspname as ref_schema, fc.relname as ref_table,
       (select array_agg(a.attname::text order by k.ord)
          from unnest(con.confkey) with ordinality as k(attnum, ord)
          join pg_attribute a on a.attrelid = con.confrelid and a.attnum = k.attnum) as ref_columns
from pg_constraint con
join pg_class c on c.oid = con.conrelid
join pg_namespace n on n.oid = c.relnamespace
left join pg_class fc on fc.oid = con.confrelid
left join pg_namespace fn on fn.oid = fc.relnamespace
where con.contype in ('p', 'u', 'f') and {_SYSTEM}
order by n.nspname, c.relname, con.conname
""",
}
