"""Вывод в терминал: шаги хода по мере появления записей журнала и итог с паспортом каждого числа."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from analyst.contracts import AnswerValue, CheckState, Passport, TurnResult, TurnStatus

_STATE = {
    CheckState.CLEAN: "чисто",
    CheckState.NOT_CHECKED: "не проверено",
    CheckState.WARNING: "предупреждение",
    CheckState.BLOCKED: "запрет",
}


def format_value(value: Any) -> str:
    if isinstance(value, Decimal):
        text = f"{value:,.2f}".replace(",", " ").replace(".", ",")
        return text.removesuffix(",00")
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, int):
        return f"{value:,}".replace(",", " ")
    if isinstance(value, float):
        return format_value(Decimal(str(value)))
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _key(ref: Any) -> str:
    return json.dumps([ref.result, ref.column, dict(ref.key)], sort_keys=True, ensure_ascii=False, default=str)


def _passport_lines(v: AnswerValue, label: str) -> list[str]:
    p: Passport = v.passport
    lines = [f"{label} {p.result}.{p.column} = {format_value(v.value)}" + (f" {p.unit}" if p.unit else "")]
    lines.append(f"    источник: {p.source}, выполнено {p.executed_at:%Y-%m-%d %H:%M:%S}")
    if p.period:
        lines.append(f"    период: {p.period.start} — {p.period.end} (конец не входит), колонка {p.period_column or '?'}")
    else:
        lines.append("    период: не определён")
    if p.filters:
        lines.append("    условия: " + "; ".join(p.filters))
    if p.tables:
        lines.append("    таблицы: " + ", ".join(p.tables))
    if p.knowledge:
        lines.append("    знания: " + ", ".join(f"{k} ({s.value})" for k, s in p.knowledge))
    for a in p.assumptions:
        lines.append(f"    допущение: {a}")
    lines.append(f"    проверки: {_STATE[p.state]} ({sum(1 for f in p.checks if f.result is CheckState.CLEAN)} из {len(p.checks)} чисто)")
    for f in p.checks:
        if f.result is not CheckState.CLEAN:
            lines.append(f"      {f.id} {_STATE[f.result]}: {f.message}" + (f" Что сделать: {f.fix}" if f.fix else ""))
    if p.truncated:
        lines.append("    ВНИМАНИЕ: результат обрезан по пределу строк")
    return lines


def format_turn(result: TurnResult) -> str:
    out: list[str] = []
    if result.status is TurnStatus.ANSWERED and result.answer is not None:
        by_ref = {_key(v.ref): v for v in result.answer.values}
        labels: dict[str, str] = {}
        out.append("ОТВЕТ")
        for block in result.answer.blocks:
            text = block.text
            for name, ref in block.refs.items():
                v = by_ref.get(_key(ref))
                labels.setdefault(_key(ref), f"[{len(labels) + 1}]")
                shown = format_value(v.value) + (f" {v.passport.unit}" if v and v.passport.unit else "") if v else "?"
                text = re.sub(r"\{\{\s*" + re.escape(name) + r"\s*\}\}", f"{shown} {labels[_key(ref)]}", text)
            out.append("  " + text)
        for a in result.answer.assumptions:
            out.append(f"  Допущение: {a}")
        for n in result.answer.not_done:
            out.append(f"  Не сделано: {n}")
        out.append("")
        out.append("ПАСПОРТ ЧИСЕЛ")
        for v in result.answer.values:
            out.extend(_passport_lines(v, labels.get(_key(v.ref), "[?]")))
    elif result.status is TurnStatus.DECLINED:
        out.append(f"ОТКАЗ (честно не сделано): {result.reason}")
    elif result.status is TurnStatus.LIMIT:
        out.append(f"ПРЕДЕЛ: {result.reason}")
        if result.answer is not None:
            out.extend(f"  {line}" for line in result.answer.not_done)
    else:
        out.append(f"ОШИБКА: {result.reason}")
    u = result.usage
    out.append("")
    out.append(
        f"Шагов {u.steps}; токенов {u.input_tokens} на входе (из кеша {u.cached_tokens}), {u.output_tokens} на выходе; "
        f"цена ${u.money:.4f}; время {u.seconds:.1f} с"
    )
    out.append(f"Журнал: {result.journal}")
    return "\n".join(out)


class Reporter:
    """Печатает шаги хода по записям журнала. Всё, что печатается, взято из журнала: модели ушло то же."""

    def __init__(self, write: Callable[[str], None] = print) -> None:
        self._write = write
        self._steps = 0
        self._shape_reason = ""
        self._pending: list[str] = []  # проверки печатаются после строки о результате

    def __call__(self, rec: Mapping[str, Any]) -> None:
        kind = rec["kind"]
        if kind == "turn.start":
            self._write(f"Вопрос: {rec['task']}")
            self._write(f"Источник {rec['source']}, знания: {rec['knowledge']}, уровень отправки {rec['level']}")
        elif kind == "notice":
            self._write(f"  ВНИМАНИЕ: {rec['text']}")
        elif kind == "model.sent":
            self._steps += 1
            self._write(f"\nШаг {self._steps}. Жду ответ модели…")
        elif kind == "model.response":
            if rec.get("text") and not rec.get("calls"):
                self._write("  модель выдала окончательный ответ, проверяю")
            for c in rec.get("calls", ()):
                self._write(f"  модель вызывает {c['name']}")
        elif kind == "tool.call":
            args = rec["arguments"]
            if rec["name"] == "query_run":
                self._write("  Запрос к базе:")
                for line in str(args.get("sql", "")).splitlines():
                    self._write(f"    {line}")
                if args.get("params"):
                    self._write(f"    параметры: {json.dumps(args['params'], ensure_ascii=False)}")
                self._write("  Выполняется…")
            else:
                self._write(f"  {rec['name']}: {json.dumps(args, ensure_ascii=False)[:200]}")
        elif kind == "tool.result":
            self._tool_result(rec)
        elif kind == "check":
            bad = [f for f in rec["findings"] if f["result"] != "clean"]
            why = rec.get("shape_reason")
            self._shape_reason = f"    почему строки: {why}" if why and rec.get("shape") != "aggregate" else ""
            self._pending = [f"  Проверки: {rec['state']} ({len(rec['findings']) - len(bad)} из {len(rec['findings'])} чисто)"]
            for f in bad:
                self._pending.append(
                    f"    {f['id']} {f['result']}: {f['message']}" + (f" Что сделать: {f['fix']}" if f.get("fix") else "")
                )
        elif kind == "question":
            pass  # вопрос показывает сам терминальный Human
        elif kind == "answer.check":
            if rec.get("outcome") == "rejected":
                self._write(f"  Ответ возвращён агенту: {str(rec.get('remark', ''))[:400]}")
        elif kind == "error":
            self._write(f"  Ошибка ({rec.get('where', '?')}): {rec.get('code', rec.get('type', ''))} {rec.get('message', '')}".rstrip())

    def _tool_result(self, rec: Mapping[str, Any]) -> None:
        head = str(rec["content"]).split("\n", 1)[0]
        try:
            data = json.loads(head)
        except ValueError:
            self._write("  результат не разобран")
            return
        if data.get("ok") is False:
            err = data.get("error", {})
            self._write(f"  Ошибка {err.get('code', '')}: {err.get('message', '')}" + (f" Что сделать: {err['fix']}" if err.get("fix") else ""))
            return
        if rec["name"] != "query_run":
            return
        shape = "итоги" if data.get("shape") == "aggregate" else "строки (не доказано, что итоги)"
        self._write(f"  Результат {data.get('ref')}: строк {data.get('rows')}, {shape}")
        if self._shape_reason:
            self._write(self._shape_reason)
        self._shape_reason = ""
        for line in self._pending:
            self._write(line)
        self._pending = []
