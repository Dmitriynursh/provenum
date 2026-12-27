"""Где лежат данные программы. Переменные окружения нужны тестам (и только им)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "Provenum"


@dataclass(frozen=True)
class AppPaths:
    appdata: Path  # настройки, список проектов, доверие, запомненные opId
    documents: Path  # проекты по умолчанию

    @property
    def settings(self) -> Path:
        return self.appdata / "settings.json"

    @property
    def projects(self) -> Path:
        return self.appdata / "projects.json"

    @property
    def trust(self) -> Path:
        return self.appdata / "trust.json"

    @property
    def ops(self) -> Path:
        return self.appdata / "ops.json"


def default_paths() -> AppPaths:
    appdata = os.environ.get("PROVENUM_APPDATA")
    if not appdata:
        appdata = str(Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_NAME)
    docs = os.environ.get("PROVENUM_DOCUMENTS")
    if not docs:
        docs = str(Path.home() / "Documents" / APP_NAME)
    return AppPaths(Path(appdata), Path(docs))
