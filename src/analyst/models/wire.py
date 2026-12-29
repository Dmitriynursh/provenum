"""Общая часть сетевых шлюзов: журнал отправленного, запрос по httpx, разбор ошибок, Retry-After."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import ssl
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from analyst.contracts import ModelReply, ToolSpec, Usage
from analyst.models import nocertifi
from analyst.models.base import (
    ModelAuthError,
    ModelConnectionError,
    ModelError,
    ModelProtocolError,
    ModelRateLimitError,
    RecordSink,
)
from analyst.models.keys import Secret, redact
from analyst.models.pricing import Price
from analyst.models.recorded import tools_to_dict
from analyst.models.stream import Collector, events

nocertifi.install()  # до первого клиента: httpcore загружается при его создании

MAX_RETRY_AFTER = 120.0
_RETRYABLE_STATUS = {408, 409, 500, 502, 503, 504, 529}


def is_loopback(url: str) -> bool:
    """Адрес этого компьютера: наружу запрос не уходит. Имя сверяется целиком, «localhost.example.com» сюда не попадает."""
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def new_client(url: str = "") -> httpx.AsyncClient:
    """Клиент для шлюзов: проверка по хранилищу сертификатов системы (на Windows `ssl.create_default_context()` читает его).

    Пакет certifi (MPL-2.0) не используется и в сборку не входит: вместо него стоит заглушка (`nocertifi`).
    Проверка сертификата и имени узла полная: `CERT_REQUIRED`, `check_hostname=True`.
    """
    # к модели на этом компьютере — напрямую: настройка прокси Windows или окружения не должна уводить запрос наружу
    return httpx.AsyncClient(verify=ssl.create_default_context(), trust_env=not is_loopback(url))


def dumps_body(payload: Any) -> bytes:
    """Одинаковое представление: порядок полей как в словаре, без пробелов."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def parse_retry_after(value: str | None, now: Callable[[], datetime] | None = None) -> float | None:
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        current = (now or (lambda: datetime.now(timezone.utc)))()
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - current).total_seconds()
    return max(0.0, min(seconds, MAX_RETRY_AFTER))


def _error_codes(data: Any) -> str:
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return " ".join(str(err.get(k, "")) for k in ("type", "code", "param")).lower()
    return ""


def classify_error(status: int, data: Any, detail: str) -> str | None:
    """Причина отказа поставщика по статусу и тексту: нет денег, нет модели, нет инструментов, слишком длинный запрос. Иначе None."""
    text = (detail + " " + _error_codes(data)).lower()
    if status == 402 or any(w in text for w in ("credit balance", "insufficient_quota", "insufficient funds", "insufficient_balance", "billing_hard_limit", "payment required", "out of credits")):
        return "no_credit"
    if status in (401, 403):
        return None
    if status in (400, 404, 422) and "model" in text and (status == 404 or any(w in text for w in ("not found", "does not exist", "not exist", "unknown model", "invalid model", "no such model", "model_not_found", "not available", "do not have access"))):
        return "no_model"
    if status == 413 or any(w in text for w in ("prompt is too long", "context_length_exceeded", "context length", "maximum context", "too many tokens", "request too large", "reduce the length", "input is too long")):
        return "too_long"
    if status in (400, 404, 422, 500) and "tool" in text and any(w in text for w in ("not support", "unsupported", "not supported", "does not support", "invalid parameter: tools", "extra inputs are not permitted")):
        return "no_tools"
    if status == 404:
        return "bad_url"
    return None


def error_text(data: Any) -> str:
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("message", ""))
    return err if isinstance(err, str) else ""  # часть локальных серверов присылает причину строкой


def http_error(response: httpx.Response, secret: Secret | None, *, spend_limit: Callable[[Any], bool] = lambda _data: False) -> ModelError:
    """Отказ сервера в ошибку с причиной. Ключ из текста поставщика вырезается."""
    status = response.status_code
    try:
        data: Any = response.json()
    except ValueError:
        data = None
    detail = redact(error_text(data)[:300], secret)
    label = f"HTTP {status}" + (f": {detail}" if detail else "")
    retry_after = parse_retry_after(response.headers.get("retry-after"))
    should_retry = response.headers.get("x-should-retry")
    kind = classify_error(status, data, detail)
    if kind is not None:  # понятные причины, при которых повтор не поможет
        return ModelError(kind, f"{kind} ({label})", retryable=False)
    if status in (401, 403):
        return ModelAuthError(f"ключ отклонён сервером ({label})")
    if status == 429:
        if spend_limit(data):
            return ModelError("spend_limit", f"достигнут предел расходов у поставщика ({label})", retryable=False)
        return ModelRateLimitError(label, retry_after=retry_after)
    if should_retry == "false":
        return ModelError("server", label, retryable=False)
    if status in _RETRYABLE_STATUS or status >= 500:
        return ModelConnectionError(label, retry_after=retry_after)
    return ModelError("request", f"запрос отклонён ({label})", retryable=False)


class HttpGateway:
    """Основа шлюза. Наследник строит запрос (`_build`) и разбирает ответ (`_parse`)."""

    provider = "http"

    def __init__(
        self,
        *,
        model: str,
        price: Price,
        base_url: str,
        key: Callable[[], Secret] | None,
        timeout: float = 600.0,
        client: httpx.AsyncClient | None = None,
        stream: bool = False,
    ) -> None:
        self.stream = stream  # поток гасится сам, если сервер его не умеет или не присылает в нём расход
        self._on_text: Callable[[str], None] | None = None
        self.model = model
        self._price = price
        self._base_url = base_url.rstrip("/")
        self._key = key
        self._timeout = timeout
        self._client = client
        self._sink: RecordSink | None = None

    def __repr__(self) -> str:  # ключа здесь нет и быть не должно
        return f"{type(self).__name__}(model={self.model!r}, base_url={self._base_url!r})"

    def bind(self, sink: RecordSink) -> None:
        self._sink = sink

    def show_text(self, callback: Callable[[str], None] | None) -> None:
        """Куда отдавать текст по мере написания (весь накопленный). Это черновик: ответом он становится только после проверок."""
        self._on_text = callback

    def ensure_ready(self) -> None:
        """Проверка настройки до начала хода: ключ есть. Бросает ModelConfigError с тем, что делать."""
        if self._key is not None:
            self._key()

    # --- для наследников ------------------------------------------------------------------------

    def _url(self) -> str:
        raise NotImplementedError

    def _headers(self, secret: Secret | None) -> dict[str, str]:
        raise NotImplementedError

    def _build(self, system: str, messages: Sequence[Mapping[str, Any]], tools: Sequence[ToolSpec]) -> dict[str, Any]:
        raise NotImplementedError

    def _parse(self, data: Mapping[str, Any]) -> ModelReply:
        raise NotImplementedError

    def _collector(self) -> Collector:
        raise NotImplementedError

    def _stream_fields(self) -> dict[str, Any]:
        """Что добавить в запрос, чтобы ответ шёл потоком."""
        return {"stream": True}

    def _is_unretryable_429(self, data: Any) -> bool:
        return False

    # --- вызов ---------------------------------------------------------------------------------

    def cost(self, *, uncached: int, cache_read: int, cache_write: int, output: int) -> Decimal:
        return self._price.cost(uncached=uncached, cache_read=cache_read, cache_write=cache_write, output=output)

    async def complete(
        self,
        system: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[ToolSpec],
    ) -> ModelReply:
        if self._sink is None:
            raise ModelProtocolError("шлюз не привязан к журналу: отправлять нельзя")
        secret = self._key() if self._key else None  # ошибка настройки поднимается до отправки
        payload = self._build(system, messages, tools)
        streaming = self.stream
        body = dumps_body({**payload, **self._stream_fields()} if streaming else payload)
        self._sink.append(
            "model.sent",
            provider=self.provider,
            model=self.model,
            system=system,
            messages=json.loads(json.dumps(list(messages), ensure_ascii=False, default=str)),
            tools=tools_to_dict(tools),
            wire_sha256=hashlib.sha256(body).hexdigest(),
            wire_bytes=len(body),
        )
        started = time.monotonic()
        client = self._client or new_client(self._base_url)
        try:
            try:
                response, data = await self._send(client, body, secret, streaming)
                if streaming and response.status_code in (400, 422) and "stream" in self._refusal(response).lower():
                    self.stream = streaming = False  # сервер потока не умеет: тот же запрос без него, отказ денег не стоил
                    response, data = await self._send(client, dumps_body(payload), secret, False)
            except httpx.TimeoutException:
                raise ModelConnectionError(f"сервер модели не ответил за {self._timeout:g} с") from None
            except httpx.HTTPError as exc:
                raise ModelConnectionError(f"обрыв связи с моделью ({type(exc).__name__})") from None
        finally:
            if self._client is None:
                await client.aclose()
        request_id = response.headers.get("request-id") or response.headers.get("x-request-id") or ""
        if response.status_code != 200:
            raise self._http_error(response, secret)
        if data is None:
            try:
                data = response.json()
            except ValueError:
                raise ModelProtocolError("сервер вернул не JSON") from None
        elif self._usage_missing(data):
            self.stream = False  # в потоке расход не пришёл: повтор пойдёт без потока, где он обязателен
            raise ModelError("no_usage", "сервер не прислал расход в потоке", retryable=True)
        if not isinstance(data, dict):
            raise ModelProtocolError("сервер вернул JSON не того вида")
        try:
            reply = self._parse(data)
        except ModelError:
            raise
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise ModelProtocolError("ответ сервера не разобран: нет ожидаемых полей") from None
        self._sink.append(
            "model.http",
            provider=self.provider,
            model=self.model,
            status=response.status_code,
            request_id=request_id,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        return reply

    async def _send(
        self, client: httpx.AsyncClient, body: bytes, secret: Secret | None, streaming: bool
    ) -> tuple[httpx.Response, dict[str, Any] | None]:
        """Запрос. Второе значение — ответ, собранный из потока; None — сервер ответил обычным телом (или отказом)."""
        timeout = httpx.Timeout(self._timeout)
        if not streaming:
            return await client.post(self._url(), content=body, headers=self._headers(secret), timeout=timeout), None
        async with client.stream("POST", self._url(), content=body, headers=self._headers(secret), timeout=timeout) as response:
            if response.status_code != 200 or "text/event-stream" not in response.headers.get("content-type", ""):
                await response.aread()
                return response, None
            collector, text = self._collector(), ""
            if self._on_text:
                self._on_text("")  # новая попытка пишет с чистого листа
            try:
                async for event in events(response.aiter_bytes()):
                    piece = collector.feed(event)
                    if piece and self._on_text:
                        text += piece
                        self._on_text(text)
                return response, collector.finish()
            except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                raise ModelProtocolError("поток ответа не разобран: нет ожидаемых полей") from None

    def _usage_missing(self, data: Mapping[str, Any]) -> bool:
        return not isinstance(data.get("usage"), Mapping)

    def _refusal(self, response: httpx.Response) -> str:
        try:
            return error_text(response.json())
        except ValueError:
            return ""

    def _http_error(self, response: httpx.Response, secret: Secret | None) -> ModelError:
        return http_error(response, secret, spend_limit=self._is_unretryable_429)


def usage_with_money(
    gateway: HttpGateway,
    *,
    uncached: int,
    cache_read: int,
    cache_write: int,
    output: int,
) -> Usage:
    """input_tokens — весь вход (обычный + из кеша + запись в кеш); cached_tokens — прочитанное из кеша."""
    return Usage(
        steps=0,
        input_tokens=uncached + cache_read + cache_write,
        cached_tokens=cache_read,
        output_tokens=output,
        money=gateway.cost(uncached=uncached, cache_read=cache_read, cache_write=cache_write, output=output),
    )
