"""Многострочные шаблоны, которые записываются в файлы проекта или отдаются как готовый текст (переводы целиком, без подстановки слов)."""

PROJECT_NOTES = {
    "ru": "# Указания для агента\n\nЗдесь своими словами: что значат таблицы, какие правила считать обязательными.\n",
    "en": "# Instructions for the agent\n\nWrite in your own words what the tables mean and which rules are mandatory.\n",
}

SAFE_ROLE_SQL = {
    "ru": """-- Выполните от имени администратора базы. Роль умеет только читать.
CREATE ROLE provenum_reader LOGIN PASSWORD '<придумайте пароль>' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
GRANT CONNECT ON DATABASE {database} TO provenum_reader;
GRANT USAGE ON SCHEMA public TO provenum_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO provenum_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO provenum_reader;
ALTER ROLE provenum_reader SET default_transaction_read_only = on;""",
    "en": """-- Run as the database administrator. The role can only read.
CREATE ROLE provenum_reader LOGIN PASSWORD '<choose a password>' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
GRANT CONNECT ON DATABASE {database} TO provenum_reader;
GRANT USAGE ON SCHEMA public TO provenum_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO provenum_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO provenum_reader;
ALTER ROLE provenum_reader SET default_transaction_read_only = on;""",
}
