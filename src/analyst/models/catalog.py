"""Список моделей поставщика: бесплатный запрос, в котором нет ничего, кроме ключа. Данные проекта сюда не попадают."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx

from analyst.models.anthropic import DEFAULT_VERSION
from analyst.models.base import ModelConnectionError, ModelProtocolError
from analyst.models.keys import Secret
from analyst.models.wire import http_error, new_client

LOCAL_SERVERS = (("Ollama", 11434), ("LM Studio", 1234), ("llama.cpp", 8080), ("vLLM", 8000))
MAX_MODELS = 500
# у OpenAI список общий: картинки, звук и поиск по смыслу разговаривать не умеют
_OPENAI_CHAT = re.compile(r"^(?:gpt-[4-9]|o\d|chatgpt-)")
_OPENAI_OTHER = re.compile(r"audio|realtime|image|tts|transcribe|search|embedding|moderation|instruct|codex")


async def list_models(kind: str, base_url: str, secret: Secret | None, *, client: httpx.AsyncClient | None = None, timeout: float = 20.0) -> list[dict[str, str]]:
    """[{id, name}] в порядке поставщика. Отказ — те же ошибки, что у хода: ключ, связь, адрес."""
    base = base_url.rstrip("/")
    headers: dict[str, str] = {}
    if kind == "anthropic":
        url = f"{base}/v1/models?limit=1000"
        headers["anthropic-version"] = DEFAULT_VERSION
        if secret:
            headers["x-api-key"] = secret.reveal()
    else:
        url = f"{base}/models"
        if secret:
            headers["authorization"] = f"Bearer {secret.reveal()}"
    own = client is None
    client = client or new_client(base)
    try:
        response = await client.get(url, headers=headers, timeout=httpx.Timeout(timeout))
    except httpx.TimeoutException:
        raise ModelConnectionError(f"сервер не ответил за {timeout:g} с") from None
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise ModelConnectionError(f"нет связи с сервером ({type(exc).__name__})") from None
    finally:
        if own:
            await client.aclose()
    if response.status_code != 200:
        raise http_error(response, secret)
    try:
        rows = response.json()["data"]
        found = [{"id": str(m["id"]), "name": str(m.get("display_name") or m.get("name") or m["id"])} for m in rows if isinstance(m, dict) and m.get("id")]
    except (ValueError, KeyError, TypeError):
        raise ModelProtocolError("сервер вернул не список моделей") from None
    if kind == "openai":
        found = [m for m in found if _OPENAI_CHAT.search(m["id"]) and not _OPENAI_OTHER.search(m["id"])]
    return found[:MAX_MODELS]


async def find_local() -> list[dict[str, Any]]:
    """Какие известные серверы моделей отвечают на этом компьютере. Спрашиваются только 127.0.0.1 и только список моделей."""

    async def ask(name: str, port: int) -> dict[str, Any] | None:
        url = f"http://127.0.0.1:{port}/v1"
        try:
            models = await list_models("local", url, None, timeout=2.0)
        except Exception:  # noqa: BLE001 - на этом порту другое или ничего
            return None
        return {"name": name, "baseUrl": url, "models": models}

    return [x for x in await asyncio.gather(*(ask(n, p) for n, p in LOCAL_SERVERS)) if x]
