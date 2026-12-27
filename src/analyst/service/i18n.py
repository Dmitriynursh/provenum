"""Тексты службы: ключ и параметры в каталоге `analyst.text`, слова подставляются по языку из настроек в момент ответа окну.

`T("ключ", параметр=…)` возвращает `Msg`: строку на нынешнем языке с ключом и параметрами. Отказы и всё, что сохраняется в файлы
(ошибка шага, пометка проекта), хранят `Msg.to_json()`, а при показе `render_stored` подставляет слова по языку на тот момент:
смена языка меняет тексты без пересчёта.
"""

from __future__ import annotations

from typing import Any

from analyst.text import DEFAULT, LANGS, UNIT_WORDS, M, from_json, render

_lang = DEFAULT


def set_lang(lang: str) -> None:
    global _lang
    _lang = lang if lang in LANGS else DEFAULT


def lang() -> str:
    return _lang


class Msg(M):
    """M, значение которого — текст на нынешнем языке службы (а не всегда русский)."""

    def __new__(cls, key: str, **params: Any) -> Msg:
        obj = str.__new__(cls, render(key, _lang, params))
        obj.key = key
        obj.params = params
        return obj


def T(key: str, **params: Any) -> Msg:  # noqa: N802
    return Msg(key, **params)


def text(value: Any) -> str:
    """Строка для показа: Msg/M — на нынешнем языке, остальное как есть."""
    if isinstance(value, M):
        return value.render(_lang)
    return str(value)


def unit_name(unit: str | None) -> str | None:
    """Единица хранится канонически (по-русски), показывается словом языка; чужие слова и знаки валют — как есть."""
    return UNIT_WORDS.get(unit, unit) if unit and _lang == "en" else unit


def stored(value: Any) -> Any:
    """Для записи в файл: Msg как {key, params}, строка как есть."""
    return value.to_json() if isinstance(value, M) else value


def render_stored(value: Any) -> str:
    return from_json(value, _lang) if isinstance(value, dict) else str(value)


_seen: tuple[str, float] | None = None


def sync(settings_path: Any) -> None:
    """Язык берётся из настроек программы (файл читается заново только при изменении). Нет настройки — язык системы."""
    global _seen
    import json
    from pathlib import Path

    path = Path(settings_path)
    try:
        stamp = (str(path), path.stat().st_mtime_ns) if path.is_file() else (str(path), 0)
    except OSError:
        stamp = (str(path), 0)
    if _seen == stamp:
        return
    _seen = stamp
    language = None
    if stamp[1]:
        try:
            language = json.loads(path.read_text(encoding="utf-8")).get("language")
        except (ValueError, OSError):
            language = None
    if language not in LANGS:
        from analyst.service.m_app import _system_language

        language = _system_language()
    set_lang(language)
