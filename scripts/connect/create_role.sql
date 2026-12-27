-- ============================================================================================================
-- create_role.sql: роль «только чтение» для программы-аналитика.
-- Проверено на PostgreSQL 16. Для 13-15 и 17 написано по документации, на сервере не запускалось.
--
-- Что делает: создаёт ОДНУ новую роль и выдаёт ей права на чтение названных схем. Больше ничего.
-- Чего НЕ делает: не трогает права PUBLIC и других ролей, не меняет владельцев, не создаёт и не меняет таблицы, функции,
--                 схемы. Не задаёт пароль (задайте его сами, см. конец файла).
-- Запускать: под владельцем таблиц или суперпользователем, подключившись К НУЖНОЙ БАЗЕ (права выдаются внутри одной базы;
--            для второй базы запустите скрипт ещё раз с v_reuse = true).
-- Если ту же роль надо привести в порядок повторно (новые таблицы, исправить права), поставьте v_reuse := true.
-- ============================================================================================================
DO $$
DECLARE
  -- ===== ЧТО ИЗМЕНИТЬ ======================================================================================
  v_role          text    := 'analyst_ro';        -- имя новой роли
  v_schemas       text[]  := ARRAY['public'];      -- схемы, которые аналитик может читать (только эти)
  v_conn_limit    int     := 6;                    -- сколько соединений может держать роль (программе нужно до 4)
  v_statement_to  text    := '120s';               -- предел одного запроса по умолчанию для этой роли
  v_lock_to       text    := '5s';                 -- сколько ждать блокировку по умолчанию
  v_idle_tx_to    text    := '3min';               -- закрыть соединение, если транзакция «зависла» без дела
  v_reuse         boolean := false;                -- true: роль уже есть, обновить её права
  -- ===== дальше не менять ==================================================================================
  s        text;
  r        record;
  n_grant  int := 0;
  n_skip   int := 0;
BEGIN
  IF v_role !~ '^[a-z_][a-z0-9_]*$' THEN
    RAISE EXCEPTION 'Имя роли % не подходит: латиница в нижнем регистре, цифры, _', v_role;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_role) AND NOT v_reuse THEN
    RAISE EXCEPTION 'Роль % уже существует. Скрипт не трогает чужие роли. Выберите другое имя или поставьте v_reuse := true, если это ваша прежняя роль для программы.', v_role;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_role) AND v_reuse THEN
    RAISE EXCEPTION 'v_reuse = true, но роли % нет.', v_role;
  END IF;
  FOREACH s IN ARRAY v_schemas LOOP
    IF s ~ '^pg_' OR s = 'information_schema' THEN
      RAISE EXCEPTION 'Системную схему % выдавать нельзя.', s;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = s) THEN
      RAISE EXCEPTION 'Схемы % нет в базе %.', s, current_database();
    END IF;
  END LOOP;

  -- 1. Роль: вход есть, особых прав нет, не наследует ничьих прав
  IF NOT v_reuse THEN
    EXECUTE format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT %s',
                   v_role, v_conn_limit);
  ELSE
    EXECUTE format('ALTER ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT %s',
                   v_role, v_conn_limit);
  END IF;

  -- 2. Пределы и режим «только чтение» как настройки по умолчанию (роль может их сменить сама: это не замок, а умолчание)
  EXECUTE format('ALTER ROLE %I SET default_transaction_read_only = on', v_role);
  EXECUTE format('ALTER ROLE %I SET statement_timeout = %L', v_role, v_statement_to);
  EXECUTE format('ALTER ROLE %I SET lock_timeout = %L', v_role, v_lock_to);
  EXECUTE format('ALTER ROLE %I SET idle_in_transaction_session_timeout = %L', v_role, v_idle_tx_to);

  -- 3. Вход в эту базу (CONNECT у PUBLIC обычно уже есть; выдаём явно на случай, если вы его отозвали)
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), v_role);

  -- 4. При повторном запуске сначала снимаем всё, что роль имела на названных схемах
  IF v_reuse THEN
    FOREACH s IN ARRAY v_schemas LOOP
      EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM %I', s, v_role);
      EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA %I FROM %I', s, v_role);
      EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA %I FROM %I', s, v_role);
      EXECUTE format('REVOKE ALL ON SCHEMA %I FROM %I', s, v_role);
    END LOOP;
  END IF;

  -- 5. Чтение названных схем: USAGE на схему и SELECT на каждую таблицу, представление, материализованное представление.
  --    Внешние таблицы (relkind f) и последовательности не выдаются. Будущие таблицы автоматически не выдаются.
  FOREACH s IN ARRAY v_schemas LOOP
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', s, v_role);
    FOR r IN
      SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE n.nspname = s AND c.relkind IN ('r', 'p', 'v', 'm')
    LOOP
      BEGIN
        EXECUTE format('GRANT SELECT ON TABLE %I.%I TO %I', s, r.relname, v_role);
        n_grant := n_grant + 1;
      EXCEPTION WHEN insufficient_privilege THEN
        n_skip := n_skip + 1;
        RAISE NOTICE 'Пропущено (вы не владелец и не имеете права выдавать): %.%', s, r.relname;
      END;
    END LOOP;
  END LOOP;

  RAISE NOTICE 'Роль % готова в базе %. Выдано SELECT: %, пропущено: %.', v_role, current_database(), n_grant, n_skip;
  RAISE NOTICE 'Дальше: 1) задайте пароль (ниже); 2) запустите check_role.sql; 3) решите про EXECUTE для PUBLIC (docs/guide/connect-postgres.ru.md, раздел 5).';
END
$$;

-- Пароль задайте отдельно и не храните в этом файле. В psql: \password analyst_ro
-- В другом клиенте: ALTER ROLE analyst_ro PASSWORD '...';  (длинный случайный; шифрование scram-sha-256 включено по умолчанию с версии 14,
-- для 13: SET password_encryption = 'scram-sha-256'; перед командой).
-- Доступ по сети разрешает pg_hba.conf: добавьте строку ТОЛЬКО для этой роли и адреса компьютера аналитика, например
--   host  имя_базы  analyst_ro  203.0.113.10/32  scram-sha-256
-- и перечитайте настройки (SELECT pg_reload_conf();). Скрипт файл pg_hba.conf не меняет.
