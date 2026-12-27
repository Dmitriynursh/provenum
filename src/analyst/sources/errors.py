"""Ошибки подключения: разные причины — разные сообщения и свой ``reason``."""

from __future__ import annotations

import asyncio
import re
import socket
from enum import StrEnum

import asyncpg

from analyst.contracts import AnalystError, ErrorCode


class Reason(StrEnum):
    NETWORK = "network"  # сервер не найден или не отвечает
    AUTH = "auth"  # неверный пароль или учётной записи нет
    SSL = "ssl"  # сервер не умеет шифрование, а оно требуется (или наоборот)
    PRIVILEGE = "privilege"  # нет прав на базу или объект
    TIMEOUT = "timeout"
    OTHER = "other"


class SourceError(AnalystError):
    """``AnalystError`` с точной причиной в ``reason``. Код остаётся из контракта."""

    def __init__(
        self, code: ErrorCode, message: str, fix: str = "", *, reason: Reason = Reason.OTHER, retryable: bool = False
    ) -> None:
        super().__init__(code, message, fix, retryable=retryable)
        self.reason = reason


def classify_connect_error(e: BaseException, host: str, port: int) -> SourceError:
    where = f"{host}:{port}"
    if isinstance(e, asyncpg.InvalidPasswordError):
        return SourceError(
            ErrorCode.CONNECTION,
            f"Сервер {where} отклонил пароль или имя пользователя.",
            "Проверьте имя пользователя и пароль подключения.",
            reason=Reason.AUTH,
        )
    if isinstance(e, asyncpg.InvalidAuthorizationSpecificationError):
        text = str(e)
        if "encrypt" in text.lower() or "ssl" in text.lower():
            return SourceError(
                ErrorCode.CONNECTION,
                f"Сервер {where} не принимает соединение в таком виде шифрования.",
                "Смените режим SSL в настройках подключения.",
                reason=Reason.SSL,
            )
        return SourceError(
            ErrorCode.CONNECTION,
            f"Сервер {where} не пустил эту учётную запись (такого пользователя нет или адрес не разрешён).",
            "Проверьте имя пользователя и адрес, с которого вы подключаетесь.",
            reason=Reason.AUTH,
        )
    if isinstance(e, asyncpg.InsufficientPrivilegeError):
        return SourceError(
            ErrorCode.PERMISSION,
            "У учётной записи нет права подключаться к этой базе.",
            "Попросите владельца базы выдать право CONNECT.",
            reason=Reason.PRIVILEGE,
        )
    if isinstance(e, asyncpg.InvalidCatalogNameError):
        return SourceError(
            ErrorCode.CONNECTION, f"На сервере {where} нет такой базы.", "Проверьте имя базы.", reason=Reason.OTHER
        )
    if isinstance(e, ConnectionError) and "ssl" in str(e).lower():
        return SourceError(
            ErrorCode.CONNECTION,
            f"Сервер {where} не поддерживает SSL, а он требуется.",
            "Включите SSL на сервере или выберите режим «без шифрования» в настройках подключения.",
            reason=Reason.SSL,
        )
    if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
        return SourceError(
            ErrorCode.CONNECTION,
            f"Сервер {where} не ответил вовремя.",
            "Проверьте адрес, порт и сеть.",
            reason=Reason.NETWORK,
            retryable=True,
        )
    if isinstance(e, (socket.gaierror, ConnectionRefusedError, OSError)):
        return SourceError(
            ErrorCode.CONNECTION,
            f"Не удалось связаться с сервером {where}: адрес не найден или порт закрыт.",
            "Проверьте адрес и порт, запущен ли сервер и есть ли сеть.",
            reason=Reason.NETWORK,
            retryable=True,
        )
    if isinstance(e, asyncpg.PostgresError):
        return SourceError(
            ErrorCode.CONNECTION,
            f"Сервер {where} отклонил подключение: {type(e).__name__}.",
            "Проверьте настройки подключения.",
        )
    return SourceError(ErrorCode.INTERNAL, f"Подключиться не получилось: {type(e).__name__}.", "Сообщите ведущему.")


def _strip_values(text: str) -> str:
    """Сервер любит цитировать значения («invalid input syntax … "abc"»). Значения из данных наружу не идут."""
    text = re.sub(r'"[^"]*"', '"…"', text)
    text = re.sub(r"'[^']*'", "'…'", text)
    return text[:300]


def classify_query_error(e: BaseException) -> AnalystError:
    """Ошибки выполнения. Текст базы может содержать значения из данных — в сообщение идёт только имя ошибки."""
    if isinstance(e, asyncpg.exceptions.LockNotAvailableError):
        return AnalystError(
            ErrorCode.SQL,
            "Таблица или представление запроса сейчас меняется: блокировка не получена за 2 с.",
            "Повторите запрос через несколько секунд.",
            retryable=True,
        )
    if isinstance(e, asyncpg.exceptions.InternalClientError):
        return AnalystError(
            ErrorCode.SQL,
            "Клиент не умеет читать тип одной из колонок результата (например, anyarray из pg_stats).",
            "Приведите такие колонки к тексту: колонка::text.",
        )
    if isinstance(e, asyncpg.exceptions.DataError):
        return AnalystError(
            ErrorCode.SQL,
            "Значение параметра не подошло к типу, который вывел сервер для {{…}}.",
            "Укажите тип явно: {{имя}}::date, {{имя}}::numeric, {{имя}}::text или {{имя}}::boolean.",
        )
    if isinstance(e, asyncpg.exceptions.IndeterminateDatatypeError):
        return AnalystError(
            ErrorCode.SQL,
            "Сервер не смог определить тип параметра {{…}}.",
            "Укажите тип явно: {{имя}}::date, {{имя}}::numeric, {{имя}}::text или {{имя}}::boolean.",
        )
    if isinstance(e, asyncpg.QueryCanceledError):
        return AnalystError(ErrorCode.TIMEOUT, "Запрос остановлен по времени.", "Сузьте период или условие.", retryable=True)
    if isinstance(e, asyncpg.InsufficientPrivilegeError):
        return AnalystError(
            ErrorCode.PERMISSION,
            "У учётной записи нет прав на таблицу или функцию из запроса.",
            "Уберите эту таблицу или попросите выдать право на чтение.",
        )
    if isinstance(e, asyncpg.ReadOnlySQLTransactionError):
        return AnalystError(ErrorCode.DENIED, "Запрос пытался писать в сеансе только для чтения.", "Перепишите запрос как чтение.")
    if isinstance(e, asyncpg.PostgresSyntaxError | asyncpg.PostgresError):
        detail = _strip_values(getattr(e, "message", "") or type(e).__name__)
        return AnalystError(
            ErrorCode.SQL, f"Ошибка SQL ({type(e).__name__}): {detail}", "Исправьте запрос по тексту ошибки."
        )
    if isinstance(e, (asyncpg.InterfaceError, ConnectionError, OSError)):
        return AnalystError(
            ErrorCode.CONNECTION, "Соединение с базой оборвалось.", "Повторите запрос.", retryable=True
        )
    return AnalystError(ErrorCode.INTERNAL, f"Внутренняя ошибка: {type(e).__name__}.", "Сообщите ведущему.")
