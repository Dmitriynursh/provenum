"""Пароли и ключ модели: сразу в хранилище Windows (keyring, служба «Provenum»). Обратно окну не отдаются.

`PROVENUM_TEST_SECRETS=<файл>` подменяет хранилище файлом: только для тестов службы (в тестах он исключён из поиска секретов).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

SERVICE = "Provenum"


class SecretStore:
    def __init__(self) -> None:
        self._file = Path(os.environ["PROVENUM_TEST_SECRETS"]) if os.environ.get("PROVENUM_TEST_SECRETS") else None

    def _read(self) -> dict[str, str]:
        if self._file and self._file.exists():
            return json.loads(self._file.read_text(encoding="utf-8"))
        return {}

    def get(self, name: str) -> str | None:
        if self._file:
            return self._read().get(name)
        import keyring

        return keyring.get_password(SERVICE, name) or None

    def set(self, name: str, value: str) -> None:
        if self._file:
            data = self._read()
            data[name] = value
            self._file.parent.mkdir(parents=True, exist_ok=True)
            self._file.write_text(json.dumps(data), encoding="utf-8")
            return
        import keyring

        keyring.set_password(SERVICE, name, value)

    def delete(self, name: str) -> None:
        if self._file:
            data = self._read()
            data.pop(name, None)
            if self._file.exists():
                self._file.write_text(json.dumps(data), encoding="utf-8")
            return
        import keyring

        try:
            keyring.delete_password(SERVICE, name)
        except Exception:  # noqa: BLE001 - нет записи
            pass

    def has(self, name: str) -> bool:
        return bool(self.get(name))
