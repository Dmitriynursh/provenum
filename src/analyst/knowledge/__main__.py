"""Команда изучения базы.

    uv run python -m analyst.knowledge learn --project <папка> --database <база> [--role reader] [--sql-dir <папка>]
    uv run python -m analyst.knowledge show  --project <папка> [--mode none|auto|confirmed]
    uv run python -m analyst.knowledge decide --project <папка> confirm|reject <номер знания> [--note текст]

Данные для входа берутся из ``.local/pg.json`` основной папки репозитория (учебный сервер); пароли не печатаются.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from analyst.contracts import FactStatus, KnowledgeMode
from analyst.knowledge.discover import DiscoverConfig
from analyst.knowledge.learn import learn_project
from analyst.knowledge.store import KnowledgeStore
from analyst.sources import PostgresConfig, PostgresExecutor


def _pg_json() -> Path:
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True, check=True
    ).stdout.strip()
    return Path(common).parent / ".local" / "pg.json"


def _summary(store_dir: Path) -> None:
    store = KnowledgeStore(store_dir, KnowledgeMode.AUTO)
    facts = store.facts()
    by = Counter((f.kind.value, f.status.value) for f in facts)
    print(f"Таблиц: {len(store.tables())}, знаний: {len(facts)}")
    for (kind, status), n in sorted(by.items()):
        print(f"  {kind:9} {status:9} {n}")
    qs = store.questions()
    print(f"Вопросов человеку: {len(qs)}")
    for i, q in enumerate(qs, 1):
        print(f"  {i}. [{q.impact:.0f}] {q.question.text}")
        print(f"     основание: {q.why}")


async def _learn(a: argparse.Namespace) -> int:
    cfgfile = json.loads(Path(a.pg_json or _pg_json()).read_text(encoding="utf8"))
    role = cfgfile[a.role]
    project = Path(a.project)
    ex = PostgresExecutor(
        PostgresConfig(cfgfile["host"], cfgfile["port"], a.database, role["user"], role["password"], ssl="disable", timezone=a.timezone),
        a.source,
        project / ".local" / "results",
    )
    cfg = DiscoverConfig(timezone=a.timezone, tables=tuple(a.tables.split(",")) if a.tables else None)
    learned = await learn_project(ex, a.source, project, sql_dir=Path(a.sql_dir) if a.sql_dir else None, config=cfg)
    r = learned.report
    print(f"Изучено за {r['seconds']} с, запросов к базе: {r['queries']}" + ("" if learned.status == "complete" else f" — ИЗУЧЕНО ЧАСТИЧНО (не изучены таблицы: {', '.join(r['not_learned']) or 'нет'})"))
    _summary(project)
    if r["skipped"]:
        print(f"Пропущено шагов: {len(r['skipped'])} (см. knowledge/report.json)")
    if r.get("sql_files"):
        s = r["sql_files"]
        print(f".sql: файлов {s['total']}, прочитано {s['read']}, нечитаемых {len(s['unreadable'])}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="analyst.knowledge")
    sub = p.add_subparsers(dest="cmd", required=True)
    learn = sub.add_parser("learn", help="изучить базу и записать знания")
    learn.add_argument("--project", required=True)
    learn.add_argument("--database", required=True)
    learn.add_argument("--role", default="reader")
    learn.add_argument("--source", default="pg")
    learn.add_argument("--sql-dir")
    learn.add_argument("--timezone")
    learn.add_argument("--tables", help="через запятую: схема.таблица")
    learn.add_argument("--pg-json")
    show = sub.add_parser("show", help="показать итог")
    show.add_argument("--project", required=True)
    show.add_argument("--mode", default="auto", choices=[m.value for m in KnowledgeMode])
    dec = sub.add_parser("decide", help="подтвердить или отклонить знание")
    dec.add_argument("--project", required=True)
    dec.add_argument("action", choices=["confirm", "reject"])
    dec.add_argument("fact")
    dec.add_argument("--note", default="")
    a = p.parse_args(argv)
    if a.cmd == "learn":
        return asyncio.run(_learn(a))
    if a.cmd == "show":
        store = KnowledgeStore(a.project, KnowledgeMode(a.mode))
        if a.mode == "none":
            for t in store.tables():
                print(t.name, ", ".join(f"{c.name} {c.type}" for c in t.columns))
        else:
            _summary(Path(a.project))
            print("Подтверждено человеком:", sum(1 for f in store.facts() if f.status is FactStatus.CONFIRMED))
        return 0
    KnowledgeStore(a.project).human_decide(a.action, a.fact, a.note)
    print("записано в knowledge/human.toml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
