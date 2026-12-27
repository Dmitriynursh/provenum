"""Общее для шлюзов моделей: ошибки и протоколы, которых нет в contracts.py."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from analyst.contracts import ModelReply, ToolSpec


class ModelError(Exception):
    """Ошибка шлюза. Секретов (ключей) в тексте быть не должно."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.retry_after = retry_after  # секунды из Retry-After, если сервер назвал


class ModelConnectionError(ModelError):
    """Обрыв связи, тайм-аут, 5xx: повтор разумен."""

    def __init__(self, message: str = "обрыв связи с моделью", *, retry_after: float | None = None) -> None:
        super().__init__("connection", message, retryable=True, retry_after=retry_after)


class ModelRateLimitError(ModelError):
    def __init__(self, message: str = "поставщик просит подождать", *, retry_after: float | None = None) -> None:
        super().__init__("rate_limit", message, retryable=True, retry_after=retry_after)


class ModelConfigError(ModelError):
    """Не настроено: нет цены, ключа, адреса. Повтор не поможет, правит человек."""

    def __init__(self, message: str, *, code: str = "config") -> None:
        super().__init__(code, message, retryable=False)


class ModelAuthError(ModelError):
    """Ключ отклонён (401, 403). Повтор не поможет."""

    def __init__(self, message: str = "ключ модели отклонён сервером") -> None:
        super().__init__("auth", message, retryable=False)


class ModelProtocolError(ModelError):
    """Ответ нельзя разобрать, запись кончилась и т. п.: повтор не поможет."""

    def __init__(self, message: str) -> None:
        super().__init__("protocol", message, retryable=False)


class RecordSink(Protocol):
    """Куда шлюз пишет model.sent. Агент передаёт журнал хода."""

    def append(self, kind: str, **data: Any) -> int: ...


@runtime_checkable
class JournaledGateway(Protocol):
    """ModelGateway, который пишет в журнал хода всё, что ушло модели."""

    def bind(self, sink: RecordSink) -> None: ...

    async def complete(
        self,
        system: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[ToolSpec],
    ) -> ModelReply: ...
