"""Замена пакета certifi (MPL-2.0): в продукт он не входит.

Библиотека httpcore импортирует certifi при загрузке, но набор берёт, только если ей не передали готовый контекст TLS. Программа всегда
передаёт свой (`wire.new_client`, хранилище сертификатов Windows). Поэтому на месте certifi стоит пустой модуль: импорт проходит, а
попытка взять чужой набор сертификатов — ошибка, а не тихая подмена. Модуль ставится всегда, и при разработке тоже: проверяется то же,
что уходит к человеку.
"""

from __future__ import annotations

import sys
import types


def _refuse(*_a: object, **_k: object) -> str:
    raise RuntimeError("certifi не входит в программу: сертификаты берутся из хранилища Windows, передайте готовый контекст TLS")


def install() -> None:
    m = types.ModuleType("certifi", "Заглушка Provenum: см. analyst.models.nocertifi")
    m.where = _refuse  # type: ignore[attr-defined]
    m.contents = _refuse  # type: ignore[attr-defined]
    sys.modules["certifi"] = m
