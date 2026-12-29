"""Ошибки службы. `code` постоянный: по нему окно выбирает перевод и следующее действие (RpcError в types.ts)."""

from __future__ import annotations

import asyncio
from typing import Any

from analyst.contracts import AnalystError, ErrorCode
from analyst.service import i18n
from analyst.text import M
from analyst.service.i18n import T

CODES = (
    "bad_request", "unknown_method", "not_found", "not_trusted", "exists", "conflict", "canceled", "not_implemented",
    "level_not_ready", "pg_network", "pg_auth", "pg_ssl", "pg_privilege", "pg_timeout", "pg_other", "bad_sql",
    "sql_denied", "needs_human", "timeout", "warnings_not_accepted", "needs_password", "bad_param", "format_newer",
    "local_unavailable", "too_large", "bad_path", "model_error", "model_not_ready", "mcp_error", "month_limit", "interrupted", "needs_answer", "bad_file", "file_missing", "turn_limit", "no_access", "internal",
)


class ServiceError(Exception):
    """Отказ службы. `message` и `hint` — `Msg` (ключ каталога и параметры) или готовая строка; окну они отдаются на языке настроек."""

    def __init__(self, code: str, message: Any, hint: Any = None, position: int | None = None, detail: str | None = None) -> None:
        super().__init__(str(message))
        self.code = code
        self._message = message
        self._hint = hint
        self.position = position
        self.detail = detail

    @property
    def message(self) -> str:
        return i18n.text(self._message)

    @property
    def hint(self) -> str | None:
        return i18n.text(self._hint) if self._hint else None

    def to_rpc(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        if self.position is not None:
            out["position"] = self.position
        if self.detail:
            out["detail"] = self.detail
        return out

    def to_stored(self) -> dict[str, Any]:
        """Для записи в файл (ошибка шага): вместе с ключом и параметрами, чтобы показать на другом языке без пересчёта."""
        out = self.to_rpc()
        if isinstance(self._message, M):
            out["msg"] = self._message.to_json()
        if isinstance(self._hint, M):
            out["hintMsg"] = self._hint.to_json()
        return out


MODEL_CODES = ("auth", "rate_limit", "connection", "server", "request", "protocol", "config", "refusal", "no_credit", "no_model", "bad_url", "too_long", "no_tools",
               "no_price", "spend_limit", "no_usage")


def model_error(code: str) -> ServiceError:
    """Отказ модели понятными словами на языке программы; код причины постоянный (detail), текст поставщика окну не уходит."""
    key = f"s_model_err_{code}" if code in MODEL_CODES else "s_model_err_other"
    return ServiceError("model_error", T(key), T(f"s_model_hint_{code}" if code in MODEL_CODES else "s_model_err_hint"), detail=code)


def model_reason(code: str) -> Any:
    """Причина конца хода из-за модели: что случилось и что сделать, одним сообщением (язык меняется без повторного хода)."""
    hint = f"s_model_hint_{code}" if code in MODEL_CODES else "s_model_err_hint"
    return T("s_model_reason", what=T(f"s_model_err_{code}" if code in MODEL_CODES else "s_model_err_other"), todo=T(hint))


def render_error(stored: dict[str, Any] | None) -> dict[str, Any] | None:
    """Сохранённая ошибка на нынешнем языке: ключ и параметры, если они были записаны, иначе готовые слова."""
    if not stored:
        return stored
    out = {k: v for k, v in stored.items() if k not in ("msg", "hintMsg")}
    if stored.get("msg"):
        out["message"] = i18n.render_stored(stored["msg"])
    if stored.get("hintMsg"):
        out["hint"] = i18n.render_stored(stored["hintMsg"])
    return out


_REASON = {
    "network": "pg_network", "auth": "pg_auth", "ssl": "pg_ssl", "privilege": "pg_privilege", "timeout": "pg_timeout",
    "other": "pg_other",
}
_ANALYST = {
    ErrorCode.DENIED: "sql_denied",
    ErrorCode.NEEDS_HUMAN: "needs_human",
    ErrorCode.TIMEOUT: "timeout",
    ErrorCode.CANCELLED: "canceled",
    ErrorCode.CONNECTION: "pg_network",
    ErrorCode.PERMISSION: "pg_privilege",
    ErrorCode.SQL: "bad_sql",
    ErrorCode.INTERNAL: "internal",
}


def from_exception(exc: BaseException) -> ServiceError:
    """Любое исключение в отказ для окна. Тексты берутся только из наших ошибок: значения из данных в них не входят."""
    if isinstance(exc, ServiceError):
        return exc
    if isinstance(exc, asyncio.CancelledError):
        return ServiceError("canceled", T("s_errors_001"))
    from analyst.guard.params import BindError  # тяжёлый разбор SQL подключается, только когда ошибка действительно случилась

    if isinstance(exc, BindError):
        return ServiceError("bad_param", exc.message, exc.fix or None)
    if isinstance(exc, AnalystError):
        reason = getattr(exc, "reason", None)
        if reason == "needs_answer":  # вопрос по файлу без ответа: окно показывает его человеку, ответ подставляется только им
            return ServiceError("needs_answer", exc.message, exc.fix or None, detail=getattr(exc, "detail", None))
        if isinstance(reason, str) and reason in ("bad_file", "file_missing", "conflict"):  # коды чтения файлов проходят как есть
            return ServiceError(reason, exc.message, exc.fix or None, detail=getattr(exc, "detail", None))
        code = _REASON.get(getattr(reason, "value", ""), None) or _ANALYST.get(exc.code, "internal")
        return ServiceError(code, exc.message, exc.fix or None)
    from analyst.models import ModelError

    if isinstance(exc, ModelError):
        return model_error(exc.code)
    return ServiceError("internal", T("s_errors_002"), type(exc).__name__)
