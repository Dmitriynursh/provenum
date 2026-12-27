"""Ключи моделей: только в хранилище Windows (keyring). В журнал, ошибки и repr не попадают."""

from __future__ import annotations

from analyst.models.base import ModelConfigError

SERVICE = "Provenum"  # служба в хранилище Windows; ключ, положенный окном, лежит тут
LEGACY_SERVICE = "analyst-desktop/model-key"


class Secret:
    """Обёртка: repr и str скрыты, значение берётся только явно через reveal()."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret(***)"

    __str__ = __repr__


def get_key(name: str) -> Secret:
    import keyring

    try:
        value = keyring.get_password(SERVICE, name) or keyring.get_password(LEGACY_SERVICE, name)
    except Exception as exc:  # noqa: BLE001 - хранилище недоступно
        raise ModelConfigError(f"хранилище ключей недоступно: {type(exc).__name__}") from None
    if not value:
        raise ModelConfigError(
            f"ключ «{name}» не задан: выполните python -m analyst.models.set_key {name}"
        )
    return Secret(value)


def redact(text: str, *secrets: Secret | str | None) -> str:
    """Убирает ключ из текста, если он туда попал."""
    for secret in secrets:
        value = secret.reveal() if isinstance(secret, Secret) else secret
        if value and len(value) >= 6:
            text = text.replace(value, "***")
    return text
