"""Командная строка: `python -m analyst ask "вопрос" --source имя`."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from datetime import date
from decimal import Decimal

from analyst.agent.policy import ensure_describe_level, ensure_level_supported
from analyst.app import (
    DB_PASSWORD_SERVICE,
    DEFAULT_KEY_NAME,
    DEFAULT_MODEL,
    Application,
    SettingsError,
    build_gateway,
    default_paths,
    load_source_settings,
)
from analyst.contracts import AnalystError, KnowledgeMode, Question, SendLevel, TurnLimits
from analyst.describe import DescribeLimits
from analyst.models import ModelError
from analyst.report import Reporter, format_turn


class TerminalHuman:
    """Уточняющий вопрос агента задаётся в терминале."""

    def __init__(self, ask=input, write=print) -> None:
        self._ask = ask
        self._write = write

    async def answer(self, question: Question) -> str:
        self._write("")
        self._write(f"  ВОПРОС АГЕНТА: {question.text}")
        for i, option in enumerate(question.options, 1):
            self._write(f"    {i}) {option}")
        self._write(f"    (влияет на: {question.affects})")
        try:
            reply = await asyncio.to_thread(self._ask, "  Ваш ответ (номер или текст): ")
        except EOFError:
            return "Реши сам."
        reply = reply.strip()
        if reply.isdigit() and 1 <= int(reply) <= len(question.options):
            return question.options[int(reply) - 1]
        return reply or "Реши сам."


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m analyst", description="Агент-аналитик (этап 0)")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask", help="задать вопрос")
    a.add_argument("question")
    a.add_argument("--source", required=True, help="имя источника (см. .local/sources.json)")
    a.add_argument("--knowledge", choices=[m.value for m in KnowledgeMode], default="none")
    a.add_argument("--level", type=int, choices=[1, 2, 3], default=2, help="уровень отправки модели (3 действует как 2)")
    a.add_argument("--provider", choices=["anthropic", "openai_compat"], default="anthropic")
    a.add_argument("--model", default=DEFAULT_MODEL)
    a.add_argument("--key-name", default=DEFAULT_KEY_NAME, help="имя ключа в хранилище Windows")
    a.add_argument("--base-url", help="адрес сервера с протоколом OpenAI")
    a.add_argument("--effort", help="output_config.effort")
    a.add_argument("--steps", type=int, default=TurnLimits().steps)
    a.add_argument("--tokens", type=int, default=TurnLimits().tokens)
    a.add_argument("--money", type=Decimal, default=TurnLimits().money, help="предел в долларах")
    a.add_argument("--seconds", type=float, default=TurnLimits().seconds)
    d = sub.add_parser("describe", help="описать таблицы с помощью модели (знания со статусом «предположение»)")
    d.add_argument("--source", required=True)
    d.add_argument("--level", type=int, choices=[1, 2, 3], default=2)
    d.add_argument("--provider", choices=["anthropic", "openai_compat"], default="anthropic")
    d.add_argument("--model", default=DEFAULT_MODEL)
    d.add_argument("--key-name", default=DEFAULT_KEY_NAME)
    d.add_argument("--base-url")
    d.add_argument("--effort")
    d.add_argument("--max-calls", type=int, default=DescribeLimits().max_calls)
    d.add_argument("--money", type=Decimal, default=DescribeLimits().money, help="предел в долларах")
    d.add_argument("--batch-chars", type=int, default=DescribeLimits().batch_chars)
    s = sub.add_parser("set-password", help="сохранить пароль источника в хранилище Windows")
    s.add_argument("name")
    return p


def main(argv: list[str] | None = None, *, gateway=None, human=None, write=print) -> int:
    args = _parser().parse_args(argv)
    if args.cmd == "set-password":
        import keyring

        value = getpass.getpass(f"Пароль для «{args.name}» (ввод скрыт): ").strip()
        if not value:
            write("Пустой пароль не сохранён.")
            return 1
        keyring.set_password(DB_PASSWORD_SERVICE, args.name, value)
        write(f"Пароль «{args.name}» сохранён в хранилище Windows.")
        return 0
    if args.cmd == "describe":
        return _describe(args, gateway, write)
    try:
        ensure_level_supported(SendLevel(args.level))
        paths = default_paths()
        load_source_settings(args.source, paths)  # ошибка настроек видна до вызова модели
        if gateway is None:
            gateway = build_gateway(
                provider=args.provider, model=args.model, key_name=args.key_name, base_url=args.base_url, effort=args.effort
            )
        gateway.ensure_ready()
        app = Application(gateway=gateway, paths=paths, today=date.today, observer=Reporter(write))
        limits = TurnLimits(steps=args.steps, tokens=args.tokens, money=args.money, seconds=args.seconds)
        result = asyncio.run(
            app.run(
                args.question,
                source=args.source,
                knowledge=KnowledgeMode(args.knowledge),
                level=SendLevel(args.level),
                human=human or TerminalHuman(write=write),
                limits=limits,
            )
        )
    except (SettingsError, ModelError, AnalystError) as exc:
        write(f"Не удалось: {getattr(exc, 'message', None) or exc}")
        fix = getattr(exc, "fix", "")
        if fix:
            write(f"Что сделать: {fix}")
        return 2
    except KeyboardInterrupt:
        write("Остановлено.")
        return 130
    write("")
    write(format_turn(result))
    return 0 if result.status.value in ("answered", "declined") else 1


def _describe(args: argparse.Namespace, gateway, write) -> int:
    from analyst.agent.journal import Journal, utc_now
    from analyst.app import KnowledgeMissing, has_knowledge
    from analyst.describe import describe_project
    from analyst.knowledge import KnowledgeStore

    try:
        ensure_describe_level(SendLevel(args.level))
        paths = default_paths()
        settings = load_source_settings(args.source, paths)
        project = settings.project or paths.own / "projects" / args.source
        if not has_knowledge(project):
            raise KnowledgeMissing(args.source, project)
        if gateway is None:
            gateway = build_gateway(
                provider=args.provider, model=args.model, key_name=args.key_name, base_url=args.base_url, effort=args.effort
            )
        gateway.ensure_ready()
        journal = Journal(paths.journals / f"describe-{utc_now():%Y%m%dT%H%M%S}.jsonl", "describe")
        gateway.bind(journal)
        report = asyncio.run(
            describe_project(
                KnowledgeStore(project, KnowledgeMode.AUTO), gateway, level=SendLevel(args.level), journal=journal,
                limits=DescribeLimits(args.max_calls, args.money, args.batch_chars), progress=write, model_name=args.model,
            )
        )
    except (SettingsError, ModelError, AnalystError) as exc:
        write(f"Не удалось: {getattr(exc, 'message', None) or exc}")
        if getattr(exc, "fix", ""):
            write(f"Что сделать: {exc.fix}")
        return 2
    write("")
    write(f"Записано знаний (статус «предположение»): {len(report.added)}; пропущено: {len(report.skipped)}; вызовов {report.calls}; "
          f"токенов {report.usage.input_tokens}+{report.usage.output_tokens}; цена ${report.usage.money:.4f}")
    for what, why in report.skipped:
        write(f"  не записано {what}: {why}")
    if report.left:
        write(f"Остановлено ({report.stopped}); не описаны таблицы: {', '.join(report.left)}")
    write(f"Журнал: {journal.path}")
    return 0 if not report.left else 1


def run() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    sys.exit(main())
