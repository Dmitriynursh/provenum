"""Урезание того, что уходит модели. Единственное место (ТЗ 3.8, уровни отправки).

Всё, что код агента отдаёт модели из базы, проходит здесь. Уровень 2 (по умолчанию):
- результат, для которого не доказано «итоги» (Shape.AGGREGATE), — только число строк, имена и типы колонок;
- итоги — до 50 строк;
- ошибка базы — код и текст без значений;
- итоги проверок — с числами, но без списков значений.
Уровень 1 строже (нет значений, итогов, примеров, числа строк и комментариев). Уровень 3 показывает до 50 строк любого результата без скрытых колонок.
Скрытые колонки в contracts.py не описаны: пока их нет, правило не применяется (см. README).
"""

from __future__ import annotations

from analyst.agent.words import W
from analyst.agent.words import lang as words_lang

import re
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from analyst.contracts import (
    AnalystError,
    ErrorCode,
    Finding,
    Result,
    SendLevel,
    Shape,
)

DESCRIBE_LEVELS = (SendLevel.AGGREGATES,)


def ensure_level_supported(level: SendLevel) -> None:
    """Ход агента (вопрос по данным) поддерживает все три уровня отправки: проверять нечего. Оставлено, чтобы вызывающий код не менялся."""
    SendLevel(level)


def ensure_describe_level(level: SendLevel) -> None:
    """Описание таблиц (`describe`) работает только на уровне 2: отказ до первого вызова модели, а не молчаливая подмена другим уровнем."""
    if level not in DESCRIBE_LEVELS:
        raise AnalystError(
            ErrorCode.DENIED,
            f"Уровень отправки {int(level)} ({'строгий' if level < SendLevel.AGGREGATES else 'со строками'}) для описания таблиц ещё не готов: "
            "описание работает только на уровне 2.",
            "Запустите с уровнем 2 (--level 2).",
        )


HIDDEN = W("pol_0")
MAX_PREVIEW_ROWS = 50

_SINGLE = re.compile(r"'(?:[^']|'')*'")
_DOUBLE = re.compile(r'"([^"]*)"')
_PAIR = re.compile(r"\(([^()]*)\)=\(([^()]*)\)")
_ROW = re.compile(r"(?i)(contains|row|строка)\s*\([^()]*\)")
_QUOTED = re.compile(r"[«“\"'][^»”\"']*[»”\"']")
_NUMBER = re.compile(r"(?<![\w])\d+(?:[.,]\d+)*(?![\w])")


def scrub_text(text: str, known_names: frozenset[str], *, keep_numbers: bool) -> str:
    """Убирает значения из текста ошибки или находки.

    Строки в одинарных кавычках скрыты всегда. Слово в двойных кавычках остаётся, только если это
    имя таблицы или колонки из схемы. Числа скрыты, если keep_numbers=False.
    """
    text = _PAIR.sub(lambda m: f"({m.group(1)})=({HIDDEN})", text)
    text = _ROW.sub(lambda m: f"{m.group(1)} ({HIDDEN})", text)
    text = _SINGLE.sub(HIDDEN, text)
    text = _DOUBLE.sub(lambda m: m.group(0) if m.group(1) in known_names else HIDDEN, text)
    if not keep_numbers:
        text = _NUMBER.sub("<n>", text)
    return text.replace(HIDDEN, W("pol_0"))  # метка скрытого значения на языке хода


_IDENT = re.compile(r"[A-Za-zА-Яа-яЁё_]\w*(?:\.[A-Za-zА-Яа-яЁё_]\w*)*")


def sql_names(sql: str) -> frozenset[str]:
    """Имена из текста запроса, без строк в кавычках: в них могут быть значения."""
    return frozenset(_IDENT.findall(_SINGLE.sub(" ", sql))) if sql else frozenset()


def _txt(value: Any) -> str:
    """Текст из каталога (M) выдаётся на языке хода, а не на языке по умолчанию; обычная строка как есть."""
    from analyst.text import M

    return value.render(words_lang()) if isinstance(value, M) else str(value)


_GENERIC_EN = {
    "denied": ("The query was refused by the protection: only a plain SELECT over the loaded tables is allowed.", "Rewrite the query as a plain SELECT over the loaded tables."),
    "needs_human": ("The query needs a decision of the person.", "Ask the person through ask_user or change the query."),
}
_GENERIC_EN_OTHER = ("The query could not be run.", "Check the query and repeat the call.")


def _error_texts(err: Any) -> tuple[str, str]:
    """Сообщение и совет ошибки на языке хода. Тексты защиты и исполнителей, написанные только по-русски, в английском ходе заменяются общими."""
    message, fix = _txt(err.message), _txt(err.fix)
    if words_lang() == "en" and any("\u0400" <= ch <= "\u04ff" for ch in message + fix):
        return _GENERIC_EN.get(err.code.value, _GENERIC_EN_OTHER)
    return message, fix


def _check_id(check_id: str) -> str:
    """Номер проверки модели английского хода без кириллицы: «Ч-02» -> «C-02»; в программе номер прежний."""
    return check_id.replace("Ч-", "C-") if words_lang() == "en" else check_id


class SendPolicy:
    def __init__(self, level: SendLevel, known_names: Iterable[str] = ()) -> None:
        self.requested_level = level
        self.level = level
        self.known_names = frozenset(known_names)

    # --- результат запроса --------------------------------------------------------------

    def allows_rows(self, shape: Shape) -> bool:
        """Уровень 1: строк нет никогда. Уровень 2: только доказанные итоги. Уровень 3: любые строки (до 50), скрытые колонки убирает вызывающий."""
        if self.level is SendLevel.ROWS:
            return True
        return self.level is SendLevel.AGGREGATES and shape is Shape.AGGREGATE

    def result_view(
        self,
        result: Result,
        shape: Shape,
        preview: list[dict[str, Any]] | None,
        reason: str = "",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """(доверенная часть, чужие данные). Строки только если allows_rows."""
        columns = [{"name": c.name, "type": c.type} for c in result.columns]
        trusted: dict[str, Any] = {"ref": result.ref}
        if self.level is not SendLevel.SCHEMA:
            trusted["rows"] = result.rows
            trusted["truncated"] = result.truncated
        if self.level is not SendLevel.SCHEMA:
            trusted["shape"] = shape.value
        else:
            trusted["note"] = W("pol_4")
        if shape is not Shape.AGGREGATE and self.level is SendLevel.AGGREGATES:
            # Короткий общий текст. Полная причина (имена ключей, условия) показывается человеку, модели не уходит. Если дело в форме
            # запроса, модель узнаёт, какая форма годится: запрос она писала сама, о данных это ничего не говорит.
            trusted["shape_note"] = W("pol_5")
            trusted["shape_fix"] = W("pol_6" if reason.startswith(("[form]", "[parse]")) else "pol_7")
        data: dict[str, Any] = {"columns": columns}
        if self.allows_rows(shape) and preview is not None:
            data["preview"] = preview[:MAX_PREVIEW_ROWS]
        return trusted, data

    # --- ошибки и проверки ----------------------------------------------------------------

    def error_view(self, err: AnalystError, sql: str = "") -> dict[str, Any]:
        """`sql` — запрос, который модель написала сама: его имена («m.mon») в ошибке базы не скрываются, иначе её не исправить."""
        message, fix = _error_texts(err)
        names = self.known_names | sql_names(sql)
        if self.level is SendLevel.SCHEMA:  # текст базы может повторять значения из данных: от неё остаётся только код; свои отказы защиты безопасны
            own = err.code is ErrorCode.DENIED
            return {"code": err.code.value, "message": scrub_text(message, self.known_names, keep_numbers=False) if own else "",
                    "fix": scrub_text(fix, self.known_names, keep_numbers=False) if own else "", "retryable": err.retryable}
        return {
            "code": err.code.value,
            "message": scrub_text(message, names, keep_numbers=False),
            "fix": scrub_text(fix, names, keep_numbers=False),
            "retryable": err.retryable,
        }

    def text_view(self, text: str, *, aggregate: bool = False) -> str:
        """Сообщение нашего же кода (не базы), без значений. Числа остаются, только если результат доказан как итоги:
        иначе в тексте проверки (например, «считает 2864603406.90») может оказаться сумма одной записи."""
        keep = self.level is not SendLevel.SCHEMA and aggregate
        return scrub_text(_txt(text), self.known_names, keep_numbers=keep)

    def finding_view(self, finding: Finding, *, aggregate: bool = False) -> dict[str, Any]:
        if self.level is SendLevel.SCHEMA:  # текст находки может перечислять значения из данных: остаются номер, итог и общий совет без чисел и кавычек
            fix = _QUOTED.sub(HIDDEN, scrub_text(_txt(finding.fix), self.known_names, keep_numbers=False))
            return {"id": _check_id(finding.id), "result": finding.result.value, "message": "", "fix": fix}
        view: dict[str, Any] = {
            "id": _check_id(finding.id),
            "result": finding.result.value,
            "message": self.text_view(finding.message, aggregate=aggregate),
            "fix": self.text_view(finding.fix, aggregate=aggregate),
        }
        if self.level is not SendLevel.SCHEMA and aggregate:
            numbers = {
                key: value
                for key, value in finding.evidence.items()
                if isinstance(value, bool | int | float | Decimal)
            }
            if numbers:
                view["numbers"] = numbers
        return view

    def findings_view(self, findings: Iterable[Finding], *, aggregate: bool = False) -> list[dict[str, Any]]:
        return [self.finding_view(f, aggregate=aggregate) for f in findings]

