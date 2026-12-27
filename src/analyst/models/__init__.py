"""Шлюзы моделей: записанные ответы (тесты, воспроизведение), Anthropic и сервер с протоколом OpenAI."""

from analyst.models.anthropic import AnthropicGateway
from analyst.models.base import (
    JournaledGateway,
    ModelAuthError,
    ModelConfigError,
    ModelConnectionError,
    ModelError,
    ModelProtocolError,
    ModelRateLimitError,
    RecordSink,
)
from analyst.models.keys import Secret, get_key
from analyst.models.openai_compat import OpenAICompatGateway
from analyst.models.pricing import PriceTable
from analyst.models.recorded import RecordedGateway

__all__ = [
    "AnthropicGateway",
    "JournaledGateway",
    "ModelAuthError",
    "ModelConfigError",
    "ModelConnectionError",
    "ModelError",
    "ModelProtocolError",
    "ModelRateLimitError",
    "OpenAICompatGateway",
    "PriceTable",
    "RecordSink",
    "RecordedGateway",
    "Secret",
    "get_key",
]
