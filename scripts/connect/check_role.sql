-- ============================================================================================================
-- check_role.sql: ТОЛЬКО ЧИТАЕТ. Проверяет роль для программы-аналитика и показывает опасное в самой базе.
-- Проверено на PostgreSQL 16. Для 13-15 и 17 написано по документации (запросы используют только каталоги, общие для 13-17).
-- Запускать подключившись к проверяемой базе, под любой ролью, которая видит каталоги (обычному пользователю достаточно;
-- суперпользователь не нужен). Измените имя роли и схемы в первой строке (одно место) и выполните запрос целиком.
-- Результат: таблица. «да» — требование выполнено. «НЕТ» — не выполнено, в последнем столбце чем это грозит.
-- Раздел «Б» ниже — не требования, а то, что нашли в базе: решает администратор.
-- ============================================================================================================
WITH p AS (SELECT 'analyst_ro'::name AS role_name, ARRAY['public']::name[] AS schemas),  -- ← менять только здесь
r AS (
  SELECT o.oid AS roid, o.rolname, o.rolcanlogin, o.rolsuper, o.rolcreaterole, o.rolcreatedb, o.rolreplication, o.rolbypassrls,
         o.rolconnlimit, o.rolconfig
  FROM pg_roles o JOIN p ON o.rolname = p.role_name
),
db AS (SELECT d.oid AS doid, d.datname FROM pg_database d WHERE d.datname = current_database()),
rels AS (
  SELECT c.oid, n.nspname, c.relname, c.relkind, n.nspname = ANY (SELECT unnest(schemas) FROM p) AS in_scope
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
),
schemas AS (SELECT n.oid, n.nspname, n.nspname = ANY (SELECT unnest(schemas) FROM p) AS in_scope
            FROM pg_namespace n WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'),
funcs AS (   -- функции пользователя: не системные и не из расширений
  SELECT f.oid, n.nspname, f.proname, f.prosecdef, f.prolang,
         n.nspname || '.' || f.proname || '(' || pg_get_function_identity_arguments(f.oid) || ')' AS sig
  FROM pg_proc f JOIN pg_namespace n ON n.oid = f.pronamespace
  WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
    AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_proc'::regclass AND d.objid = f.oid AND d.deptype = 'e')
),
checks(n, title, ok, risk) AS (
  SELECT 1, 'Роль существует и может входить', rolcanlogin, 'Роль не может входить: программа не подключится.' FROM r
  UNION ALL SELECT 2, 'Нет суперпользователя, CREATEROLE, CREATEDB, REPLICATION, BYPASSRLS',
     NOT (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls),
     'У роли есть: ' || concat_ws(', ', CASE WHEN rolsuper THEN 'SUPERUSER (обходит все проверки прав)' END,
       CASE WHEN rolcreaterole THEN 'CREATEROLE (может создавать роли)' END, CASE WHEN rolcreatedb THEN 'CREATEDB' END,
       CASE WHEN rolreplication THEN 'REPLICATION (читает весь журнал изменений)' END,
       CASE WHEN rolbypassrls THEN 'BYPASSRLS (видит строки в обход политик построчной защиты)' END) FROM r
  UNION ALL SELECT 3, 'Роль не состоит ни в каких группах (pg_read_all_data, pg_monitor и т. п.)',
     NOT EXISTS (SELECT 1 FROM pg_auth_members m WHERE m.member = r.roid),
     'Состоит в: ' || coalesce((SELECT string_agg(g.rolname, ', ') FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid WHERE m.member = r.roid), '')
     || '. Права этих групп действуют на роль (например, чтение всех таблиц или запуск программ на сервере).' FROM r
  UNION ALL SELECT 4, 'Роль ничем не владеет',
     NOT EXISTS (SELECT 1 FROM pg_shdepend s WHERE s.refclassid = 'pg_authid'::regclass AND s.refobjid = r.roid AND s.deptype = 'o'
                 AND s.dbid IN (0, (SELECT doid FROM db))),
     'Роль владелец объектов: владелец обходит выданные ограничения для своих объектов.' FROM r
  UNION ALL SELECT 5, 'Нет прав записи ни на одну таблицу, представление или колонку (INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER)',
     NOT EXISTS (SELECT 1 FROM rels x WHERE x.relkind <> 'S' AND
        (has_table_privilege(r.roid, x.oid, 'INSERT') OR has_table_privilege(r.roid, x.oid, 'UPDATE') OR has_table_privilege(r.roid, x.oid, 'DELETE')
         OR has_table_privilege(r.roid, x.oid, 'TRUNCATE') OR has_table_privilege(r.roid, x.oid, 'REFERENCES') OR has_table_privilege(r.roid, x.oid, 'TRIGGER')
         OR has_any_column_privilege(r.roid, x.oid, 'INSERT') OR has_any_column_privilege(r.roid, x.oid, 'UPDATE')
         OR CASE WHEN current_setting('server_version_num')::int >= 170000 THEN has_table_privilege(r.roid, x.oid, 'MAINTAIN') ELSE false END)),
     'Роль может менять данные таблиц: ' || coalesce((SELECT string_agg(x.nspname || '.' || x.relname, ', ') FROM (SELECT * FROM rels x WHERE x.relkind <> 'S' AND
        (has_table_privilege(r.roid, x.oid, 'INSERT') OR has_table_privilege(r.roid, x.oid, 'UPDATE') OR has_table_privilege(r.roid, x.oid, 'DELETE')
         OR has_table_privilege(r.roid, x.oid, 'TRUNCATE') OR has_table_privilege(r.roid, x.oid, 'REFERENCES') OR has_table_privilege(r.roid, x.oid, 'TRIGGER')
         OR has_any_column_privilege(r.roid, x.oid, 'INSERT') OR has_any_column_privilege(r.roid, x.oid, 'UPDATE')) LIMIT 8) x), '') FROM r
  UNION ALL SELECT 6, 'Нет права менять последовательности (USAGE, UPDATE: nextval, setval)',
     NOT EXISTS (SELECT 1 FROM rels x WHERE x.relkind = 'S' AND (has_sequence_privilege(r.roid, x.oid, 'USAGE') OR has_sequence_privilege(r.roid, x.oid, 'UPDATE'))),
     'Роль может сдвигать счётчики номеров (nextval, setval). Это не пишет в таблицы, но портит нумерацию у остальных.' FROM r
  UNION ALL SELECT 7, 'Нет права создавать объекты (CREATE) ни в одной схеме и в базе',
     NOT EXISTS (SELECT 1 FROM schemas s WHERE has_schema_privilege(r.roid, s.oid, 'CREATE')) AND NOT has_database_privilege(r.roid, (SELECT doid FROM db), 'CREATE'),
     'Роль может создавать объекты в: ' || coalesce((SELECT string_agg(s.nspname, ', ') FROM schemas s WHERE has_schema_privilege(r.roid, s.oid, 'CREATE')), '(схемы нет)')
     || CASE WHEN has_database_privilege(r.roid, (SELECT doid FROM db), 'CREATE') THEN ', а также схемы в базе' ELSE '' END
     || '. В PostgreSQL 13 и 14 у схемы public это право по умолчанию есть у ВСЕХ (PUBLIC), отнять его у одной роли нельзя, только у всех сразу: REVOKE CREATE ON SCHEMA public FROM PUBLIC (может сломать чужие программы, решает администратор). Программа CREATE не использует и её защита такие команды отклоняет.' FROM r
  UNION ALL SELECT 8, 'Нет права создавать временные таблицы (TEMP)',
     NOT has_database_privilege(r.roid, (SELECT doid FROM db), 'TEMPORARY'),
     'Роль может создавать временные таблицы (это право по умолчанию у PUBLIC; у одной роли его отнять нельзя). Риск малый: временные таблицы живут в сеансе, программа и режим «только чтение» такие команды останавливают.' FROM r
  UNION ALL SELECT 9, 'Видит только названные схемы (USAGE больше нигде нет)',
     NOT EXISTS (SELECT 1 FROM schemas s WHERE NOT s.in_scope AND has_schema_privilege(r.roid, s.oid, 'USAGE')),
     'Роль имеет доступ в схемы: ' || coalesce((SELECT string_agg(s.nspname, ', ') FROM schemas s WHERE NOT s.in_scope AND has_schema_privilege(r.roid, s.oid, 'USAGE')), '')
     || ' (обычно через PUBLIC). Объекты там будут доступны, если на них есть права.' FROM r
  UNION ALL SELECT 10, 'SELECT есть только на объекты названных схем',
     NOT EXISTS (SELECT 1 FROM rels x WHERE NOT x.in_scope AND x.relkind <> 'S' AND has_table_privilege(r.roid, x.oid, 'SELECT')),
     'Роль читает таблицы вне названных схем: ' || coalesce((SELECT string_agg(x.nspname || '.' || x.relname, ', ') FROM (SELECT * FROM rels x WHERE NOT x.in_scope AND x.relkind <> 'S' AND has_table_privilege(r.roid, x.oid, 'SELECT') LIMIT 8) x), '') FROM r
  UNION ALL SELECT 11, 'Роль не может выполнять функции пользователя с правами владельца (SECURITY DEFINER)',
     NOT EXISTS (SELECT 1 FROM funcs f WHERE f.prosecdef AND has_function_privilege(r.roid, f.oid, 'EXECUTE')),
     'Роль может вызвать такие функции (они выполняются с правами владельца и могут писать): ' || coalesce((SELECT string_agg(f.sig, '; ') FROM (SELECT * FROM funcs f WHERE f.prosecdef AND has_function_privilege(r.roid, f.oid, 'EXECUTE') LIMIT 8) f), '')
     || '. Режим «только чтение» не останавливает запись файла, уведомление и работу через другое соединение. Решение администратора: раздел 5 документа.' FROM r
  UNION ALL SELECT 12, 'Роль не может выполнять остальные функции пользователя',
     NOT EXISTS (SELECT 1 FROM funcs f WHERE NOT f.prosecdef AND has_function_privilege(r.roid, f.oid, 'EXECUTE')),
     'Роль может выполнять ' || (SELECT count(*) FROM funcs f WHERE NOT f.prosecdef AND has_function_privilege(r.roid, f.oid, 'EXECUTE'))
     || ' функций пользователя (по умолчанию право EXECUTE есть у PUBLIC). Программа вызывает только свои проверенные функции, но функции могут вызываться неявно (операторы, приведения, политики строк). Отнять у одной роли нельзя, только у всех: раздел 5 документа.' FROM r
  UNION ALL SELECT 13, 'Нет доступа к внешним серверам (USAGE на FOREIGN SERVER)',
     NOT EXISTS (SELECT 1 FROM pg_foreign_server s WHERE has_server_privilege(r.roid, s.oid, 'USAGE')),
     'Роль может пользоваться внешними серверами: ' || coalesce((SELECT string_agg(s.srvname, ', ') FROM pg_foreign_server s WHERE has_server_privilege(r.roid, s.oid, 'USAGE')), '')
     || '. Внешние таблицы читают данные другого сервера; режим «только чтение» там не действует.' FROM r
  UNION ALL SELECT 14, 'Нет доступа к небезопасным языкам (plpython3u, plperlu и т. п.)',
     NOT EXISTS (SELECT 1 FROM pg_language l WHERE NOT l.lanpltrusted AND l.lanname NOT IN ('c', 'internal') AND has_language_privilege(r.roid, l.oid, 'USAGE')),
     'Роль может писать функции на языке без ограничений.' FROM r
  UNION ALL SELECT 15, 'Пределы заданы у роли: только чтение, время запроса, ожидание блокировки, зависшая транзакция',
     coalesce(array_to_string(r.rolconfig, ',') ~ 'default_transaction_read_only=on' AND array_to_string(r.rolconfig, ',') ~ 'statement_timeout='
       AND array_to_string(r.rolconfig, ',') ~ 'lock_timeout=' AND array_to_string(r.rolconfig, ',') ~ 'idle_in_transaction_session_timeout=', false),
     'Не заданы: ' || concat_ws(', ', CASE WHEN NOT coalesce(array_to_string(r.rolconfig, ',') ~ 'default_transaction_read_only=on', false) THEN 'default_transaction_read_only' END,
       CASE WHEN NOT coalesce(array_to_string(r.rolconfig, ',') ~ 'statement_timeout=', false) THEN 'statement_timeout' END,
       CASE WHEN NOT coalesce(array_to_string(r.rolconfig, ',') ~ 'lock_timeout=', false) THEN 'lock_timeout' END,
       CASE WHEN NOT coalesce(array_to_string(r.rolconfig, ',') ~ 'idle_in_transaction_session_timeout=', false) THEN 'idle_in_transaction_session_timeout' END)
     || '. Это умолчания, роль может изменить их у себя в сеансе; программа задаёт свои пределы сама.' FROM r
  UNION ALL SELECT 16, 'Число соединений роли ограничено (1-20)', rolconnlimit BETWEEN 1 AND 20,
     'Предел соединений: ' || rolconnlimit || ' (-1 значит без предела: клиент сможет занять все соединения сервера).' FROM r
)
SELECT 'А. Требования к роли' AS "Раздел", lpad(n::text, 2, '0') AS "№", title AS "Что проверяем", CASE WHEN ok THEN 'да' ELSE 'НЕТ' END AS "Ответ",
       CASE WHEN ok THEN '' ELSE risk END AS "Чем грозит / что найдено"
FROM checks
UNION ALL
SELECT 'А. Требования к роли', '00', 'Роль найдена', 'НЕТ', 'Роли ' || (SELECT role_name FROM p) || ' нет. Запустите create_role.sql или поправьте имя в первой строке.' WHERE NOT EXISTS (SELECT 1 FROM r)
UNION ALL
-- ---- Раздел Б: что опасного в самой базе (находки, не требования) ----
SELECT 'Б. Что в базе опасно', 'Б01', 'Функции SECURITY DEFINER (выполняются с правами владельца)', CASE WHEN count(*) = 0 THEN 'нет' ELSE 'найдено ' || count(*) END,
       coalesce(string_agg(f.sig || CASE WHEN EXISTS (SELECT 1 FROM r) AND has_function_privilege((SELECT roid FROM r), f.oid, 'EXECUTE') THEN ' [роль может вызвать]' ELSE '' END, '; ' ORDER BY f.sig), '')
FROM funcs f WHERE f.prosecdef
UNION ALL
SELECT 'Б. Что в базе опасно', 'Б02', 'Внешние серверы и внешние таблицы (данные на другом сервере, режим «только чтение» там не действует)',
       CASE WHEN (SELECT count(*) FROM pg_foreign_server) = 0 THEN 'нет' ELSE 'найдено ' || (SELECT count(*) FROM pg_foreign_server) END,
       coalesce((SELECT string_agg(s.srvname || ' (' || w.fdwname || ')', '; ') FROM pg_foreign_server s JOIN pg_foreign_data_wrapper w ON w.oid = s.srvfdw), '')
       || (SELECT CASE WHEN count(*) > 0 THEN '. Внешних таблиц: ' || count(*) ELSE '' END FROM pg_foreign_table)
       || (SELECT CASE WHEN count(*) > 0 THEN '. ВНИМАНИЕ: таблицы с запуском программы на сервере (program): ' || count(*) ELSE '' END FROM pg_foreign_table t WHERE array_to_string(t.ftoptions, ',') ~* '(^|,)program=')
UNION ALL
SELECT 'Б. Что в базе опасно', 'Б03', 'Свои операторы (вызывают функции при обычном сравнении и сортировке)', CASE WHEN count(*) = 0 THEN 'нет' ELSE 'найдено ' || count(*) END,
       coalesce(string_agg(n.nspname || '.' || o.oprname || '(' || coalesce(format_type(o.oprleft, NULL), '-') || ',' || coalesce(format_type(o.oprright, NULL), '-') || ')', '; '), '')
FROM pg_operator o JOIN pg_namespace n ON n.oid = o.oprnamespace
WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
  AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_operator'::regclass AND d.objid = o.oid AND d.deptype = 'e')
UNION ALL
SELECT 'Б. Что в базе опасно', 'Б04', 'Свои приведения типов через функцию (CREATE CAST … WITH FUNCTION)', CASE WHEN count(*) = 0 THEN 'нет' ELSE 'найдено ' || count(*) END,
       coalesce(string_agg(format_type(c.castsource, NULL) || ' -> ' || format_type(c.casttarget, NULL), '; '), '')
FROM pg_cast c WHERE c.oid >= 16384 AND c.castfunc <> 0
  AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_cast'::regclass AND d.objid = c.oid AND d.deptype = 'e')
UNION ALL
SELECT 'Б. Что в базе опасно', 'Б05', 'Домены с проверкой CHECK и свои типы (проверки и функции ввода запускаются при чтении и сравнении)',
       CASE WHEN count(*) = 0 THEN 'нет' ELSE 'найдено ' || count(*) END,
       coalesce(string_agg(n.nspname || '.' || t.typname || ' (' || CASE t.typtype WHEN 'd' THEN 'домен' WHEN 'r' THEN 'диапазон' WHEN 'b' THEN 'базовый' ELSE t.typtype::text END || ')', '; '), '')
FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
WHERE t.oid >= 16384 AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' AND t.typcategory <> 'A'
  AND ((t.typtype = 'd' AND EXISTS (SELECT 1 FROM pg_constraint k WHERE k.contypid = t.oid AND k.contype = 'c')) OR t.typtype IN ('b', 'r'))
  AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e')
UNION ALL
SELECT 'Б. Что в базе опасно', 'Б06', 'Свои классы операторов (функция сравнения вызывается при ORDER BY … USING; отзыв EXECUTE её не останавливает)',
       CASE WHEN count(*) = 0 THEN 'нет' ELSE 'найдено ' || count(*) END,
       coalesce(string_agg(n.nspname || '.' || oc.opcname, '; '), '')
FROM pg_opclass oc JOIN pg_namespace n ON n.oid = oc.opcnamespace
WHERE oc.oid >= 16384 AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_opclass'::regclass AND d.objid = oc.oid AND d.deptype = 'e')
UNION ALL
SELECT 'Б. Что в базе опасно', 'Б07', 'Политики построчной защиты (в них бывают вызовы функций)', CASE WHEN count(*) = 0 THEN 'нет' ELSE 'найдено ' || count(*) END,
       coalesce(string_agg(c.relname || '.' || pol.polname, '; '), '')
FROM pg_policy pol JOIN pg_class c ON c.oid = pol.polrelid
UNION ALL
SELECT 'Б. Что в базе опасно', 'Б08', 'Расширения с доступом к файлам, программам и чужим серверам (dblink, file_fdw, postgres_fdw, adminpack, небезопасные языки)',
       CASE WHEN count(*) = 0 THEN 'нет' ELSE 'найдено ' || count(*) END, coalesce(string_agg(e.extname, '; '), '')
FROM pg_extension e WHERE e.extname IN ('dblink', 'file_fdw', 'postgres_fdw', 'adminpack', 'plpython3u', 'plpythonu', 'plperlu', 'pltclu', 'plsh')
UNION ALL
SELECT 'Б. Что в базе опасно', 'Б09', 'Триггеры на события (event trigger) и правила замены (RULE) на таблицах', CASE WHEN a.n + b.n = 0 THEN 'нет' ELSE 'найдено ' || (a.n + b.n) END,
       'событийных триггеров: ' || a.n || ', правил на таблицах: ' || b.n
FROM (SELECT count(*) AS n FROM pg_event_trigger) a,
     (SELECT count(*) AS n FROM pg_rewrite rw JOIN pg_class c ON c.oid = rw.ev_class WHERE c.relkind = 'r' AND c.oid >= 16384 AND rw.rulename <> '_RETURN') b
UNION ALL
SELECT 'Б. Что в базе опасно', 'Б10', 'Пароли и секреты в тексте функций (роль и программа могут читать pg_proc.prosrc)',
       CASE WHEN count(*) = 0 THEN 'нет' ELSE 'найдено ' || count(*) END, coalesce(string_agg(f.sig, '; '), '')
FROM funcs f JOIN pg_proc pp ON pp.oid = f.oid WHERE pp.prosrc ~* '(password|passwd|pwd|secret|token|apikey)'
UNION ALL
-- ---- Раздел В: готовые команды (только текст, не выполняются) ----
SELECT 'В. Готовые команды (не выполняются; выполнить или нет решает администратор)', 'В01',
       'Отозвать EXECUTE у PUBLIC на функцию SECURITY DEFINER (затронет всех, у кого нет своего права!)', 'команда',
       'REVOKE EXECUTE ON FUNCTION ' || f.sig || ' FROM PUBLIC;  -- затем GRANT EXECUTE ON FUNCTION ' || f.sig || ' TO <роли, которым она нужна>;'
FROM funcs f WHERE f.prosecdef AND EXISTS (SELECT 1 FROM pg_proc pp WHERE pp.oid = f.oid AND (pp.proacl IS NULL OR EXISTS (SELECT 1 FROM aclexplode(pp.proacl) a WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')))
ORDER BY 1, 2;
