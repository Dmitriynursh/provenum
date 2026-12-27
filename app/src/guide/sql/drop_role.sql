-- ============================================================================================================
-- drop_role.sql: полностью убирает роль программы-аналитика и все выданные ей права.
-- Проверено на PostgreSQL 16. Для 13-15 и 17 написано по документации, на сервере не запускалось.
-- Запускать: под суперпользователем или под тем, кто создал роль, подключившись к КАЖДОЙ базе, где роли выдавались права
-- (create_role.sql выдаёт права внутри одной базы). Роль как таковая удаляется, когда права убраны во всех базах:
-- в последней базе команда DROP ROLE пройдёт; в остальных скрипт только снимет права и скажет об этом.
-- Скрипт ОСТАНАВЛИВАЕТСЯ, если роль чем-то владеет (чужие данные он не удаляет).
-- ============================================================================================================
DO $$
DECLARE
  v_role  text := 'analyst_ro';   -- ← имя роли, которую создавали
  r       record;
  n_own   int;
  n_kill  int := 0;
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_role) THEN
    RAISE NOTICE 'Роли % нет: убирать нечего.', v_role;
    RETURN;
  END IF;

  -- Роль не должна владеть объектами: DROP OWNED удалил бы их вместе с данными
  SELECT count(*) INTO n_own FROM pg_shdepend s
   WHERE s.refclassid = 'pg_authid'::regclass AND s.deptype = 'o'
     AND s.refobjid = (SELECT oid FROM pg_roles WHERE rolname = v_role)
     AND s.dbid IN (0, (SELECT oid FROM pg_database WHERE datname = current_database()));
  IF n_own > 0 THEN
    RAISE EXCEPTION 'Роль % владеет % объектами. Скрипт их не удаляет: передайте владение (REASSIGN OWNED) или удалите вручную.', v_role, n_own;
  END IF;

  -- Закрыть открытые сеансы роли (если не хватает прав — пропустить, DROP ROLE тогда сообщит)
  FOR r IN SELECT pid FROM pg_stat_activity WHERE usename = v_role AND pid <> pg_backend_pid() LOOP
    BEGIN
      PERFORM pg_terminate_backend(r.pid);
      n_kill := n_kill + 1;
    EXCEPTION WHEN insufficient_privilege THEN
      RAISE NOTICE 'Не удалось закрыть сеанс %: недостаточно прав.', r.pid;
    END;
  END LOOP;

  -- Снять ВСЕ права роли в этой базе (таблицы, схемы, функции, вход в базу, права по умолчанию)
  EXECUTE format('DROP OWNED BY %I', v_role);
  RAISE NOTICE 'Права роли % в базе % сняты. Закрыто сеансов: %.', v_role, current_database(), n_kill;

  BEGIN
    EXECUTE format('DROP ROLE %I', v_role);
    RAISE NOTICE 'Роль % удалена полностью (вместе с её настройками).', v_role;
  EXCEPTION WHEN dependent_objects_still_exist THEN
    RAISE NOTICE 'Роль % ещё имеет права в других базах кластера. Подключитесь к каждой и запустите этот скрипт; на последней роль будет удалена. Подробности: %', v_role, SQLERRM;
  END;
END
$$;
-- Не забудьте убрать строку роли из pg_hba.conf и перечитать настройки: SELECT pg_reload_conf();
