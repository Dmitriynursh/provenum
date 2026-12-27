# Служба Provenum (`python -m analyst.service`)

Договор с окном: `app/src/api/types.ts`. Одна строка UTF-8 — одно сообщение JSON-RPC 2.0,
в stdout только сообщения, в stderr только имена команд, коды отказов и время (ни параметров, ни паролей, ни текстов из данных).

| Файл | Что |
|---|---|
| `rpc.py` | цикл чтения, проверка по схеме, коды отказов, повтор `opId` (и после перезапуска), события, задания с отменой |
| `schema.py`, `errors.py` | схемы параметров, постоянные коды `RpcError.code` |
| `files.py` | запись проекта одной транзакцией (`.local/pending.json`), история «было → стало», восстановление после снятия процесса |
| `projects.py`, `trust.py`, `paths.py`, `secrets.py` | проекты, доверие вне проекта (путь → отпечаток), `%APPDATA%\Provenum`, keyring |
| `sources.py` | источники PostgreSQL: проверка, предупреждения, пароль в хранилище, исполнитель источника |
| `learn_svc.py` | изучение по требованию: какие таблицы изучены (`.local/learned.json`), изучение таблиц запроса перед проверками, состояние для окна, каталог базы без чтения данных |
| `knowledge_svc.py` | список знаний, вопросы и ответы, решения человека (через историю проекта), отпечаток знаний по таблицам запроса |
| `analyses.py`, `results.py`, `hidden.py` | анализы, шаги, параметры, граф, устаревание, выполнение, находки, страницы, паспорт, наследование скрытых колонок |
| `look.py`, `compare.py`, `presets.py` | 0.4.0: строгая проверка вида графика (`Chart.look`), сравнение (с периодом, годом, планом), быстрые периоды по поясу проекта |
| `dfilter.py`, `filter_svc.py`, `live.py` | 0.4.0: фильтры дашборда (условие на чтение таблицы подзапросом, правила внешних соединений), `filter.columns/values`, отбор щелчком и провал (`Live`), временные результаты `.local/runs/_live` |
| `rows_svc.py`, `pivot_svc.py` | 0.4.0: `result.rows` (строки за числом со сверкой), `result.pivot`, `result.bins`, `result.waterfall` |
| `m_*.py` | команды по группам |

Коды отказов: bad_request, unknown_method, not_found, not_trusted, exists, conflict, canceled, not_implemented, level_not_ready, pg_network,
pg_auth, pg_ssl, pg_privilege, pg_timeout, pg_other, bad_sql, sql_denied, needs_human, timeout, warnings_not_accepted, needs_password,
bad_param, format_newer, local_unavailable, too_large, bad_path, model_error, internal; 0.4.0: cannot_pick, cannot_drill, cannot_open_rows.

Переменные окружения только для тестов: `PROVENUM_APPDATA`, `PROVENUM_DOCUMENTS`, `PROVENUM_TEST_SECRETS` (файл вместо keyring),
`PROVENUM_CRASH` (снять процесс на этапе записи), `PROVENUM_LOCAL_DATA`, `PROVENUM_LOCAL_REQUIRE_FULL` (по умолчанию 1: нужна полная изоляция).
`PROVENUM_TEST_TODAY` (ГГГГ-ММ-ДД) — «сегодня» для быстрых периодов в тестах.
