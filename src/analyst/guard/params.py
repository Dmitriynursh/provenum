"""Привязка ``{{имя}}`` к ``$1``. Значение никогда не попадает в текст запроса."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from analyst.contracts import DateRange, ParamValue

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?")
_DOLLAR_TAG = re.compile(r"\$(?:[A-Za-z_\u0080-\U0010ffff][A-Za-z_0-9\u0080-\U0010ffff]*)?\$")


class BindError(ValueError):
    """Параметр не привязан: нет значения, чужой тип или сырой ``$1`` в тексте."""

    def __init__(self, code: str, message: str, fix: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.fix = fix


@dataclass(frozen=True, slots=True)
class BoundSql:
    text: str  # с $1, $2 ...
    args: tuple[Any, ...]
    names: tuple[str, ...]  # какие {{имена}} стоят за $1, $2 ...


def _value(name: str, params: Mapping[str, ParamValue]) -> Any:
    if name in params:
        v = params[name]
        if isinstance(v, DateRange):
            raise BindError(
                "bad_param",
                f"Параметр {{{{{name}}}}} — период; в запросе нужна его часть.",
                f"Напишите {{{{{name}.start}}}} или {{{{{name}.end}}}}.",
            )
        return _check(name, v)
    head, _, tail = name.partition(".")
    if tail and head in params and isinstance(params[head], DateRange):
        r = params[head]
        assert isinstance(r, DateRange)
        if tail == "start":
            return r.start
        if tail == "end":
            return r.end
        raise BindError("bad_param", f"У периода {head} нет части «{tail}».", "Используйте start или end.")
    raise BindError(
        "missing_param",
        f"Для {{{{{name}}}}} не передано значение.",
        f"Передайте параметр «{name}» или уберите его из запроса.",
    )


def _check(name: str, v: Any) -> Any:
    # bool раньше int: bool — подкласс int, но для базы это другой тип
    if isinstance(v, (bool, int, str, Decimal, date, datetime)):
        return v
    if isinstance(v, tuple) and all(isinstance(x, str) for x in v):
        return list(v)
    raise BindError("bad_param", f"Параметр «{name}» имеет неподдерживаемый тип {type(v).__name__}.")


def _cast(value: Any) -> str:
    """Тип даты и времени называем явно: иначе asyncpg переводит date в timestamptz по поясу компьютера,
    а не сеанса, и граница периода молча сдвигается. С явным ``::date`` сравнение делает сервер в поясе сеанса,
    ровно как с ``date '2024-03-01'``."""
    if isinstance(value, datetime):
        return "::timestamptz" if value.tzinfo is not None else "::timestamp"
    if isinstance(value, date):
        return "::date"
    return ""


def bind(sql: str, params: Mapping[str, ParamValue]) -> BoundSql:
    """Заменяет ``{{…}}`` вне строк, кавычек и комментариев на ``$n``. Сырой ``$n`` в тексте — ошибка."""
    sql = sql.lstrip("\ufeff")  # метка порядка байтов в начале (файл из Блокнота): сервер её не принимает, а смысла в ней нет
    out: list[str] = []
    args: list[Any] = []
    names: list[str] = []
    index: dict[str, int] = {}
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "'" or c == '"':
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                if c == "'" and sql[j] == "\\" and i > 0 and sql[i - 1] in "eE":
                    j += 1  # E'...\'...' — экранирование обратной чертой
                j += 1
            out.append(sql[i : j + 1])
            i = j + 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            out.append(sql[i:j])
            i = j
        elif sql.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if sql.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif sql.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            out.append(sql[i:j])
            i = j
        elif c == "$":
            m = _DOLLAR_TAG.match(sql, i)
            if m:
                end = sql.find(m.group(0), m.end())
                j = n if end < 0 else end + len(m.group(0))
                out.append(sql[i:j])
                i = j
            elif i + 1 < n and sql[i + 1].isdigit():
                raise BindError(
                    "raw_param",
                    "В тексте запроса стоит готовый $n.",
                    "Пишите параметры как {{имя}}: приложение привяжет их само.",
                )
            else:
                out.append(c)
                i += 1
        elif sql.startswith("{{", i):
            end = sql.find("}}", i + 2)
            if end < 0:
                raise BindError("bad_param", "Не закрыт {{.", "Закройте параметр: {{имя}}.")
            name = sql[i + 2 : end].strip()
            if not _NAME.fullmatch(name):
                raise BindError("bad_param", f"Недопустимое имя параметра «{name}».", "Имя — латиница, цифры, _ и одна точка.")
            if name not in index:
                args.append(_value(name, params))
                names.append(name)
                index[name] = len(args)
            out.append(f"${index[name]}{_cast(args[index[name] - 1])}")
            i = end + 2
        else:
            out.append(c)
            i += 1
    return BoundSql("".join(out), tuple(args), tuple(names))
