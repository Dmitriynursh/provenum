"""Доверие к проекту хранится вне папки проекта (3.8): путь -> отпечаток."""

from __future__ import annotations

import json
import os
from pathlib import Path

from analyst.service.files import ProjectFiles, write_json_atomic
from analyst.service.paths import AppPaths


def _key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


class TrustStore:
    def __init__(self, paths: AppPaths) -> None:
        self._path = paths.trust

    def _read(self) -> dict[str, str]:
        if self._path.is_file():
            try:
                return json.loads(self._path.read_text(encoding="utf-8"))
            except ValueError:
                return {}
        return {}

    def is_trusted(self, root: Path) -> bool:
        stored = self._read().get(_key(root))
        return bool(stored) and stored == ProjectFiles(root).fingerprint()

    def trust(self, root: Path) -> None:
        data = self._read()
        data[_key(root)] = ProjectFiles(root).fingerprint()
        write_json_atomic(self._path, data)

    def forget(self, root: Path) -> None:
        data = self._read()
        if data.pop(_key(root), None) is not None:
            write_json_atomic(self._path, data)

    def refresh_if(self, root: Path, was_trusted: bool) -> None:
        """Приложение само записало файлы проекта: доверие, которое было, остаётся (новый отпечаток)."""
        if was_trusted:
            self.trust(root)
