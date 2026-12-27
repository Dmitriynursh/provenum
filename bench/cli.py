"""Командная строка замера: `uv run python -m bench <команда>`.

  run     прогон набора (продолжается с места остановки, если папка прогона уже есть)
  report  сводка прогона: --audience team (по умолчанию) или owner
  review  поправка человека к одной попытке (автоматический итог остаётся)
  estimate оценка цены полного прогона по пилотному
  check   проверить папку набора
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import inspect
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from analyst.contracts import AgentRunner, KnowledgeMode, SendLevel, TurnLimits
from bench import report as report_mod
from bench.config import OPEN_SET, own_local
from bench.estimate import estimate_by_condition
from bench.runner import CONDITIONS, RunConfig, RunMismatch, RunStore, run_bench
from bench.taskset import TaskSet, load_taskset


def load_factory(spec: str) -> Any:
    mod_name, _, attr = spec.partition(":")
    if not attr:
        raise SystemExit("--agent: нужен вид модуль:функция, например bench.stub:make")
    return getattr(importlib.import_module(mod_name), attr)


def factory_traits(factory: Any) -> tuple[bool, bool]:
    """(ходит ли агент в сеть, нужен ли осмотр стенда). Признак объявляет сама фабрика: `make.network = False`,
    `make.stand = False`. По умолчанию агент настоящий: нужны ключ, цена, предел денег и полный осмотр."""
    return bool(getattr(factory, "network", True)), bool(getattr(factory, "stand", True))


def resolve_agent(spec: str, taskset: TaskSet) -> AgentRunner:
    factory = load_factory(spec)
    params = inspect.signature(factory).parameters
    kwargs: dict[str, Any] = {}
    if "taskset" in params:
        kwargs["taskset"] = taskset
    if "today" in params:  # агент берёт «сегодня» из набора, а не из часов компьютера
        if taskset.today is None:
            raise SystemExit("В set.json набора нет поля today: агенту нечего передать как «сегодня».")
        today = taskset.today
        kwargs["today"] = lambda: today
    return factory(**kwargs)


def runs_dir(args: argparse.Namespace) -> Path:
    return Path(args.runs_dir) if args.runs_dir else own_local() / "bench" / "runs"


def cmd_run(args: argparse.Namespace) -> int:
    ts = load_taskset(args.set)
    if args.only:
        ts = ts.subset(tuple(args.only.split(",")))
    network, stand = factory_traits(load_factory(args.agent))
    stub = not network  # агент без сети (заглушка, записанные ответы): ключ, цена и предел денег не нужны
    if stand:  # осмотр перед прогоном: при любом «нет» прогон не начинается
        import os

        from bench import preflight

        conds_ = {c for c in (args.conditions or "none,auto,confirmed").split(",")}
        items = preflight.run_preflight(
            ts, conditions=conds_, provider=os.environ.get("ANALYST_PROVIDER", "anthropic"),
            model=os.environ.get("ANALYST_MODEL", "claude-sonnet-5-5"), key_name=os.environ.get("ANALYST_KEY_NAME", "anthropic") or None,
            manifest_path=(runs_dir(args) / args.run_id / "manifest.json") if args.run_id else None, network=network)
        if not all(i.ok for i in items):
            print(preflight.render(items))
            return 2
    if args.budget is None and not stub:
        print("Нужен общий предел денег на прогон: --budget <сумма в долларах>. Без него настоящий агент не запускается.")
        return 2
    tiers = {"2/10": "1", "4/20": "2"}  # предел хода в долларах при ценах вход/выход (решение ведущего: дорогой ход не должен молча стать «не сделано»)
    if args.money is not None:
        money = args.money
    elif args.price_tier:
        money = tiers[args.price_tier]
    elif stub:
        money = "0.5"
    else:
        print("Нужен предел хода: --price-tier 2/10 (1 $) или 4/20 (2 $), либо явный --money.")
        return 2
    limits = TurnLimits(steps=args.steps, tokens=args.tokens, money=Decimal(money), seconds=args.seconds)
    agent = resolve_agent(args.agent, ts)
    run_id = args.run_id or f"run-{datetime.now():%Y%m%d-%H%M%S}"
    conds = tuple(KnowledgeMode(c) for c in args.conditions.split(",")) if args.conditions else CONDITIONS
    cfg = RunConfig(run_id=run_id, conditions=conds, attempts=args.attempts, level=SendLevel(args.level),
                    limits=limits, parallel=args.parallel, agent_label=args.agent,
                    budget=Decimal(args.budget) if args.budget is not None else None)
    store = RunStore(runs_dir(args) / run_id)
    print(f"прогон {run_id}: {'закрытый' if ts.closed else 'открытый'} набор, заданий {len(ts.tasks)}, папка {store.root}")
    if ts.unreviewed() and not ts.closed:
        print(f"внимание: эталонов без второй проверки человеком: {len(ts.unreviewed())} из {len(ts.tasks)}")

    def progress(rec: dict[str, Any], i: int, total: int) -> None:
        # по закрытому набору номер задания не печатается
        who = "" if ts.closed else f" {rec['task']}"
        print(f"[{i}/{total}]{who} {rec['condition']} #{rec['attempt']}: {rec['outcome']}", flush=True)

    from bench.prepare import knowledge_state

    if {"auto", "confirmed"} & {str(c) for c in conds} and knowledge_state(ts) is None:
        msg = "знания для условий auto и confirmed не подготовлены: сначала `python -m bench prepare`"
        if not stub:
            print(msg)
            return 2
        print("внимание:", msg)
    try:
        stats = asyncio.run(run_bench(ts, agent, store, cfg, stop_after=args.stop_after, on_attempt=progress))
    except RunMismatch as exc:
        print(exc)
        return 2
    print(f"готово: сделано сейчас {stats['ran_now']}, раньше {stats['already_done']}, осталось {stats['left']}, потрачено {stats['spent']}")
    if stats["stopped"] == "budget":
        print(f"остановлен по пределу денег ({args.budget}): следующая попытка могла бы выйти за него. "
              "Продолжить: та же команда с тем же --run-id и большим --budget.")
    if stats["left"]:
        print(f"продолжить: та же команда с --run-id {run_id}")
    for aud in ("team", "owner"):
        path = report_mod.write(store, aud)
        print(f"отчёт ({aud}): {path}")
    return 0


def cmd_prepare(args: argparse.Namespace) -> int:
    from bench.prepare import prepare

    ts = load_taskset(args.set)
    info = prepare(ts, sources=tuple(args.source) if args.source else None, timezone=args.timezone)
    print(f"знания в {ts.projects}")
    for src, i in info.items():
        who = src if not ts.closed else f"источник {list(info).index(src) + 1}"
        print(f"{who}: изучение {i['seconds']} с, запросов {i['queries']}, правки человека: {'есть' if i['human_toml'] else 'нет'}, "
              f"отпечаток auto {i['auto_fingerprint']}, confirmed {i['confirmed_fingerprint']}")
    return 0


def cmd_knowledge_score(args: argparse.Namespace) -> int:
    import json as _json

    from bench import knowledge_score as ks
    from bench.config import load_server_info

    ts = load_taskset(args.set)
    projects = Path(args.projects) if args.projects else ts.projects
    info = load_server_info()
    scores = []
    for src in args.source or ts.sources():
        truth = ks.load_truth(ts.root, src)
        dsn = info.dsn("reader", src) if info else None
        sc = ks.score_source(projects / src, truth, dsn=dsn, mode=KnowledgeMode(args.mode))
        sc.rare_values = ks.rare_shown_values(projects / src, dsn, KnowledgeMode(args.mode))
        scores.append(sc)
    summary = ks.summarize(scores)
    out = projects / f"knowledge_score_{args.mode}.json"
    out.write_text(_json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(ks.render(summary))
    print(f"записано: {out}")
    return 0


def cmd_check_queries(args: argparse.Namespace) -> int:
    from bench import query_checks as qc

    ts = load_taskset(args.set)
    res = qc.run(ts, Path(args.projects) if args.projects else None)
    print(qc.render(res))
    return 0


def cmd_plan_cost(args: argparse.Namespace) -> int:
    from bench import costplan

    return costplan.main_cli(args)


def cmd_report(args: argparse.Namespace) -> int:
    store = RunStore(runs_dir(args) / args.run_id)
    path = report_mod.write(store, args.audience)
    print(path)
    print(path.read_text(encoding="utf-8"))
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    store = RunStore(runs_dir(args) / args.run_id)
    store.add_review({"task": args.task, "condition": args.condition, "attempt": args.attempt,
                      "outcome": args.outcome, "reviewer": args.by, "note": args.note or ""})
    print("поправка записана; автоматический итог не изменён")
    return 0


def cmd_estimate(args: argparse.Namespace) -> int:
    store = RunStore(runs_dir(args) / args.run)
    attempts = store.load_attempts()
    cap = args.money or {"2/10": "1", "4/20": "2"}.get(args.price_tier or "", "0.5")
    est = estimate_by_condition(args.tasks, attempts, attempts_per_task=args.attempts, limits=TurnLimits(money=Decimal(cap)))
    from bench.report import cache_line

    inp = sum(r["usage"]["input_tokens"] for r in attempts)
    print(cache_line((sum(r["usage"]["cached_tokens"] for r in attempts) / inp) if inp else None))
    print(f"пилот: {est['pilot_runs']} прогонов; полный прогон: {est['runs']}")
    for c, e in est["by_condition"].items():
        print(f"  {c}: средняя цена прогона {e['mean']:.4f}, 90-й процентиль {e['p90']:.4f}, шагов в среднем {e['steps']:.1f}, "
              f"доля кеша {e['cache_share'] * 100:.0f}%")
    print(f"ожидаемо: {est['expected']:.2f}; верхняя оценка (90-й процентиль): {est['upper_p90']:.2f}; "
          f"потолок по пределу хода: {est['hard_cap']:.2f}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    ts = load_taskset(args.set)
    if args.live:
        import os

        from bench import preflight

        conds = {c for c in (args.conditions or "none,auto,confirmed").split(",")}
        provider = args.provider or os.environ.get("ANALYST_PROVIDER", "anthropic")
        model = args.model or os.environ.get("ANALYST_MODEL", "claude-sonnet-5-5")
        key = args.key_name if args.key_name is not None else os.environ.get("ANALYST_KEY_NAME", "anthropic")
        manifest = (runs_dir(args) / args.run_id / "manifest.json") if args.run_id else None
        items = preflight.run_preflight(ts, conditions=conds, provider=provider, model=model, key_name=key or None,
                                        need_connections=args.connections, need_disk_gb=args.disk_gb, manifest_path=manifest)
        print(preflight.render(items))
        return 0 if all(i.ok for i in items) else 1
    from collections import Counter
    print(f"набор {ts.name}: {'закрытый' if ts.closed else 'открытый'}, заданий {len(ts.tasks)}, отпечаток {ts.digest}")
    if not ts.closed:
        print("виды:", dict(Counter(str(t.kind) for t in ts.tasks)))
        print("без второй проверки человеком:", len(ts.unreviewed()))
    return 0


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="bench", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir", help="папка прогонов (по умолчанию .local/bench/runs своей копии)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run")
    p.add_argument("--set", default=str(OPEN_SET), help="папка набора; закрытый набор подключается так же")
    p.add_argument("--agent", default="bench.stub:make", help="модуль:функция, возвращающая AgentRunner")
    p.add_argument("--run-id")
    p.add_argument("--attempts", type=int, default=3)
    p.add_argument("--conditions", help="none,auto,confirmed")
    p.add_argument("--level", type=int, default=2, choices=(1, 2, 3))
    p.add_argument("--parallel", type=int, default=1)
    p.add_argument("--stop-after", type=int)
    p.add_argument("--steps", type=int, default=30)
    p.add_argument("--tokens", type=int, default=400_000)
    p.add_argument("--money", help="предел денег на ход, $ (по умолчанию из --price-tier)")
    p.add_argument("--price-tier", choices=("2/10", "4/20"), help="цены за млн токенов вход/выход: предел хода 1 $ или 2 $")
    p.add_argument("--seconds", type=float, default=600.0)
    p.add_argument("--budget", help="общий предел денег на прогон, $; обязателен для настоящего агента")
    p.add_argument("--only", help="пробный прогон частью набора: Q-02,Q-07,... (см. plan-cost --pilot)")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("prepare", help="изучить базы набора и положить правки человека")
    p.add_argument("--set", default=str(OPEN_SET))
    p.add_argument("--source", action="append")
    p.add_argument("--timezone")
    p.set_defaults(fn=cmd_prepare)

    p = sub.add_parser("knowledge-score", help="полнота автоматических знаний по списку истинных фактов")
    p.add_argument("--set", default=str(OPEN_SET))
    p.add_argument("--projects")
    p.add_argument("--source", action="append")
    p.add_argument("--mode", choices=("auto", "confirmed"), default="auto")
    p.set_defaults(fn=cmd_knowledge_score)

    p = sub.add_parser("sample-report", help="ПРИМЕР отчёта для владельца (числа выдуманы)")
    p.set_defaults(fn=lambda a: (print(__import__("bench.sample", fromlist=["x"]).build_files()[0]) or 0))

    p = sub.add_parser("check-queries", help="проверки на эталонных запросах и запросах ловушек набора")
    p.add_argument("--set", default=str(OPEN_SET))
    p.add_argument("--projects")
    p.set_defaults(fn=lambda a: __import__("bench.cli", fromlist=["x"]).cmd_check_queries(a))

    p = sub.add_parser("plan-cost", help="прикидка расходов до первого живого вызова")
    p.add_argument("--set", default=str(OPEN_SET))
    p.add_argument("--projects")
    p.add_argument("--result", type=int, default=700, help="результат инструмента за шаг, токенов")
    p.add_argument("--out", type=int, default=300, help="видимый выход на шаге, токенов")
    p.add_argument("--out-final", type=int, default=500, help="видимый выход на последнем шаге, токенов")
    p.add_argument("--steps", default="4,8,12")
    p.add_argument("--tasks", type=int)
    p.set_defaults(fn=cmd_plan_cost)

    p = sub.add_parser("report")
    p.add_argument("run_id")
    p.add_argument("--audience", choices=("team", "owner"), default="team")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("review")
    p.add_argument("run_id")
    p.add_argument("--task", required=True)
    p.add_argument("--condition", required=True, choices=[str(c) for c in CONDITIONS])
    p.add_argument("--attempt", type=int, required=True)
    p.add_argument("--outcome", required=True, choices=("correct", "honest_decline", "wrong_warned", "wrong_silent", "not_done"))
    p.add_argument("--by", required=True, help="кто разобрал")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_review)

    p = sub.add_parser("estimate")
    p.add_argument("--run", required=True, help="пилотный прогон")
    p.add_argument("--tasks", type=int, default=60)
    p.add_argument("--attempts", type=int, default=3)
    p.add_argument("--money", default=None, help="предел денег на ход, $")
    p.add_argument("--price-tier", choices=("2/10", "4/20"), help="предел хода 1 $ или 2 $")
    p.set_defaults(fn=cmd_estimate)

    p = sub.add_parser("check", help="проверить набор; с --live ещё и осмотр перед живым прогоном")
    p.add_argument("--set", default=str(OPEN_SET))
    p.add_argument("--live", action="store_true")
    p.add_argument("--conditions")
    p.add_argument("--provider")
    p.add_argument("--model")
    p.add_argument("--key-name")
    p.add_argument("--run-id", help="продолжаемый прогон: отпечатки знаний сверяются и с его манифестом")
    p.add_argument("--connections", type=int, default=20, help="сколько свободных подключений нужно")
    p.add_argument("--disk-gb", type=float, default=2.0)
    p.set_defaults(fn=cmd_check)

    args = ap.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
