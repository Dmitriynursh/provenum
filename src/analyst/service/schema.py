"""Проверка параметров команды по схеме до выполнения. Лишнее поле — отказ `bad_request`.

Схема — Python-значение: `str`, `int`, `bool`, `float`, `any`; `("enum", a, b)`; `("list", схема)`; `("map", схема)` (ключи — строки);
`obj({поле: схема}, optional={...})`; `("opt", схема)` — допускает отсутствие и null.
"""

from __future__ import annotations

from typing import Any

from analyst.service.errors import ServiceError
from analyst.service.i18n import T

any_ = "any"


def obj(required: dict[str, Any] | None = None, optional: dict[str, Any] | None = None) -> tuple[str, dict[str, Any], dict[str, Any]]:
    return ("obj", required or {}, optional or {})


def enum(*values: Any) -> tuple[Any, ...]:
    return ("enum", *values)


def list_of(spec: Any) -> tuple[str, Any]:
    return ("list", spec)


def map_of(spec: Any) -> tuple[str, Any]:
    return ("map", spec)


def opt(spec: Any) -> tuple[str, Any]:
    return ("opt", spec)


def _bad(path: str, text: str) -> ServiceError:
    return ServiceError("bad_request", T("s_schema_001", p1=path or 'params', text=text))


def validate(value: Any, spec: Any, path: str = "") -> None:
    if spec == "any":
        return
    if isinstance(spec, tuple):
        kind = spec[0]
        if kind == "opt":
            if value is not None:
                validate(value, spec[1], path)
            return
        if kind == "enum":
            if value not in spec[1:] or type(value) not in {type(v) for v in spec[1:]}:
                raise _bad(path, T("s_schema_allowed") + " " + ", ".join(map(str, spec[1:])))
            return
        if kind == "list":
            if not isinstance(value, list):
                raise _bad(path, T("s_schema_002"))
            for i, item in enumerate(value):
                validate(item, spec[1], f"{path}[{i}]")
            return
        if kind == "map":
            if not isinstance(value, dict):
                raise _bad(path, T("s_schema_003"))
            for k, v in value.items():
                validate(v, spec[1], f"{path}.{k}")
            return
        if kind == "obj":
            if not isinstance(value, dict):
                raise _bad(path, T("s_schema_004"))
            required, optional = spec[1], spec[2]
            for name in required:
                if name not in value:
                    raise _bad(f"{path}.{name}".lstrip("."), T("s_schema_005"))
            for name, v in value.items():
                sub = required.get(name, optional.get(name, _MISSING))
                if sub is _MISSING:
                    raise _bad(f"{path}.{name}".lstrip("."), T("s_schema_006"))
                validate(v, sub, f"{path}.{name}".lstrip("."))
            return
        raise AssertionError(T("s_schema_007", spec=repr(spec)))
    if spec is bool:
        if not isinstance(value, bool):
            raise _bad(path, T("s_schema_008"))
    elif spec is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise _bad(path, T("s_schema_009"))
    elif spec is float:
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise _bad(path, T("s_schema_010"))
    elif spec is str:
        if not isinstance(value, str):
            raise _bad(path, T("s_schema_011"))
    else:
        raise AssertionError(T("s_schema_012", spec=repr(spec)))


_MISSING = object()
