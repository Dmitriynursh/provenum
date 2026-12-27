"""Прикидка расходов ДО первого живого вызова. Живых вызовов здесь нет.

1. Первый шаг: настоящее приложение (`analyst.app.Application`) запускается с шлюзом-перехватчиком; он запоминает, что
   ушло бы модели на первом шаге (системные указания, инструменты, сообщения), и отвечает пустым ответом. Знания условий
   auto и confirmed берутся из проектов, подготовленных `python -m bench prepare`. Считается по всем заданиям набора,
   результат — среднее по условию.
2. Токены = символы / `chars_per_token`. Токенизатора модели здесь нет, поэтому коэффициент — допущение (по умолчанию 2,5
   символа на токен: русский текст и JSON токенизируются плотнее английского). Пробный прогон заменит его настоящими числами.
3. Стоимость одного прогона из `steps` шагов: на шаге i на вход идёт P + (i-1)·d токенов, где P — первый шаг, d — прирост за
   шаг (вызов инструмента и его результат), на выход o токенов (последний шаг — o_final). С кешем: первый шаг пишет P в кеш,
   каждый следующий читает всё прежнее и пишет прирост d; без кеша весь вход оплачивается по обычной цене.
   Цены — из `src/analyst/models/prices.toml` (вход, чтение кеша, запись кеша, выход).
4. Итог на 180 прогонов = (число заданий × попыток) на каждое из трёх условий.

d, o, o_final — допущения до пилота (флаги `--delta`, `--out`, `--out-final`).
"""

from __future__ import annotations

import asyncio
import json
import math
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any

from analyst.contracts import KnowledgeMode, ModelReply, SendLevel, TurnLimits, Usage
from analyst.models.pricing import Price, PriceTable
from bench.human import RecordedHuman
from bench.taskset import TaskSet

PILOT_TASKS = ("Q-02", "Q-07", "Q-09", "Q-10", "Q-16")  # ясный с ловушками, двусмысленный, невыполнимый, коды, остатки
MILLION = Decimal(1_000_000)


class CaptureGateway:
    """Шлюз без модели: запоминает первый вызов и отвечает пустым ответом."""

    provider = "capture"
    model = "capture"

    def __init__(self) -> None:
        self.first: dict[str, int] | None = None

    def bind(self, sink: Any) -> None:
        self._sink = sink

    def ensure_ready(self) -> None:
        return None

    async def complete(self, system: str, messages: Any, tools: Any) -> ModelReply:
        if self.first is None:
            self.first = {
                "system": len(system),
                "messages": len(json.dumps(list(messages), ensure_ascii=False, default=str)),
                "tools": len(json.dumps([{"n": t.name, "d": t.description, "s": dict(t.schema)} for t in tools], ensure_ascii=False)),
            }
        return ModelReply(text="", calls=(), stop_reason="end_turn", usage=Usage(), raw=())


async def measure_first_step(ts: TaskSet, conditions: tuple[KnowledgeMode, ...]) -> dict[str, dict[str, Any]]:
    from analyst.app import Application
    from analyst.knowledge.store import KnowledgeStore

    gw = CaptureGateway()
    fixed = ts.today
    import datetime as dt

    app = Application(gateway=gw, project_for=ts.project_dir, today=(lambda: fixed) if fixed else dt.date.today,
                      persist_agent_knowledge=False)
    out: dict[str, dict[str, Any]] = {}
    for cond in conditions:
        kn = 0.0
        schema = sum(
            len(json.dumps([[t_.name, [[c.name, c.type] for c in t_.columns]] for t_ in KnowledgeStore(ts.project_dir(t.source), KnowledgeMode.NONE).tables()],
                           ensure_ascii=False))
            for t in ts.tasks
        ) / len(ts.tasks)
        if cond is not KnowledgeMode.NONE:
            kn = sum(
                len(json.dumps([[f.text, dict(f.data)] for f in KnowledgeStore(ts.project_dir(t.source), cond).facts()], ensure_ascii=False, default=str))
                for t in ts.tasks
            ) / len(ts.tasks)
        rows = []
        for t in ts.tasks:
            gw.first = None
            try:
                await app.run(t.text, source=t.source, knowledge=cond, level=SendLevel.AGGREGATES,
                              human=RecordedHuman(t), limits=TurnLimits(steps=1, seconds=60))
            except Exception as exc:  # noqa: BLE001 - измеряем только то, что дошло до шлюза
                if gw.first is None:
                    raise RuntimeError(f"первый шаг для {cond} не дошёл до шлюза: {type(exc).__name__}") from None
            if gw.first is None:
                raise RuntimeError(f"первый шаг для {cond} не дошёл до шлюза")
            rows.append(dict(gw.first))
        n = len(rows)
        out[str(cond)] = {
            "tasks": n,
            "system": sum(r["system"] for r in rows) / n,
            "messages": sum(r["messages"] for r in rows) / n,
            "tools": sum(r["tools"] for r in rows) / n,
            "chars": sum(r["system"] + r["messages"] + r["tools"] for r in rows) / n,
            "knowledge_chars": kn,
            "schema_chars": schema,
            "chars_min": min(r["system"] + r["messages"] + r["tools"] for r in rows),
            "chars_max": max(r["system"] + r["messages"] + r["tools"] for r in rows),
        }
    return out


@dataclass(frozen=True, slots=True)
class Assumptions:
    chars_per_token: float = 2.5
    result: int = 700  # результат инструмента, возвращаемый в историю за шаг
    out: int = 300  # видимый выход на шаге (вызов инструмента, SQL)
    out_final: int = 500  # видимый выход на последнем шаге (ответ со ссылками)
    think: int = 1500  # размышления на шаг: оплачиваются как выход и возвращаются в историю, то есть и во вход

    @property
    def growth(self) -> int:
        return self.result + self.out + self.think


SCENARIOS = {  # «дёшево — вероятно — дорого»
    "дёшево": {"steps": 4, "think": 500, "chars_per_token": 2.5},
    "вероятно": {"steps": 6, "think": 1500, "chars_per_token": 2.5},
    "дорого": {"steps": 12, "think": 4000, "chars_per_token": 1.8},
}


def run_cost(first: int, steps: int, price: Price, cache: bool, a: Assumptions) -> tuple[Decimal, int, int]:
    """(стоимость, входных токенов всего, из них из кеша)."""
    total = Decimal(0)
    inp = read_total = 0
    g = a.growth
    for i in range(1, steps + 1):
        prefix = first + (i - 1) * g
        out = (a.out_final if i == steps else a.out) + a.think
        if cache:
            if i == 1:
                c = price.cost(uncached=0, cache_read=0, cache_write=first, output=out)
                read = 0
            else:
                read = first + (i - 2) * g
                c = price.cost(uncached=0, cache_read=read, cache_write=g, output=out)
        else:
            read = 0
            c = price.cost(uncached=prefix, cache_read=0, cache_write=0, output=out)
        total += c
        inp += prefix
        read_total += read
    return total, inp, read_total


def first_tokens(first: dict[str, dict[str, Any]], cpt: float) -> dict[str, int]:
    """Первый шаг целиком: указания, инструменты, вопрос, схема и знания (агент кладёт их в начало хода сам)."""
    return {c: round(f["chars"] / cpt) for c, f in first.items()}


def scenario_cost(first: dict[str, dict[str, Any]], price: Price, cache: bool, sc: dict[str, Any], base: Assumptions,
                  runs_per_condition: int) -> dict[str, Any]:
    a = Assumptions(chars_per_token=sc["chars_per_token"], result=base.result, out=base.out, out_final=base.out_final, think=sc["think"])
    toks = first_tokens(first, a.chars_per_token)
    per = {c: run_cost(t, sc["steps"], price, cache, a)[0] for c, t in toks.items()}
    one = sum(per.values(), Decimal(0)) / len(per)  # средняя цена одного прогона
    return {"per_run": one, "per_run_by_condition": per, "total": one * runs_per_condition * len(per), "first_tokens": toks}


def render_scenarios(first: dict[str, dict[str, Any]], prices: dict[str, Price], base: Assumptions, n_tasks_open: int,
                     n_tasks_closed: int) -> tuple[str, dict[str, Any]]:
    plan = {"пробный": (5, 1), "открытый": (n_tasks_open, 3), "закрытый": (n_tasks_closed, 3)}
    n_cond = len(first)
    out: dict[str, Any] = {}
    L = ["## Что сказать владельцу: цена прогонов, $ (кеш включён)", ""]
    L.append("| Цены вход/выход | сценарий | шагов | размышления/шаг | симв. на токен | первый шаг, токенов | прогон | пробный (15) | "
             "открытый (180) | закрытый (540) |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for pname, price in prices.items():
        for name, sc in SCENARIOS.items():
            row: dict[str, Any] = {}
            cells = []
            for label, (tasks, att) in plan.items():
                r = scenario_cost(first, price, True, sc, base, tasks * att)
                row[label] = float(r["total"])
                cells.append(f"{r['total']:.2f}")
            r0 = scenario_cost(first, price, True, sc, base, 1)
            row["per_run"] = float(r0["per_run"])
            row["first_tokens"] = r0["first_tokens"]
            out[f"{pname}/{name}"] = row
            L.append(f"| {pname} | {name} | {sc['steps']} | {sc['think']} | {sc['chars_per_token']} | "
                     f"{round(sum(r0['first_tokens'].values()) / n_cond)} | {r0['per_run']:.3f} | " + " | ".join(cells) + " |")
    L.append("")
    L.append("Пробный прогон: 5 вопросов × 3 условия × 1 попытка = 15 прогонов. Открытый: 20 × 3 × 3 = 180. Закрытый: 60 × 3 × 3 = 540.")
    L.append("")
    L.append("### Какой предел денег просить")
    L.append("")
    L.append("Берётся цена сценария «дорого» без запаса плюс 25 процентов и округляется вверх до 5 долларов; "
             "при отключённом кеше цена выше (таблица ниже), поэтому первым делом в пробном прогоне смотрим долю кеша.")
    L.append("")
    L.append("| Цены | прогон | предел на пробный | предел на открытый | предел на закрытый | без кеша, «дорого», открытый | один прогон «дорого» против предела хода 0,5 |")
    L.append("|---|---|---|---|---|---|---|")
    for pname, price in prices.items():
        cells = []
        rec = {}
        for label in plan:
            v = out[f"{pname}/дорого"][label]
            lim = math.ceil(v * 1.25 / 5) * 5 or 5
            rec[label] = lim
            cells.append(f"{lim}")
        nc = scenario_cost(first, price, False, SCENARIOS["дорого"], base, plan["открытый"][0] * plan["открытый"][1])["total"]
        out[f"{pname}/limits"] = rec
        out[f"{pname}/no_cache_expensive_open"] = float(nc)
        L.append(f"| {pname} | дорогой {out[f'{pname}/дорого']['per_run']:.2f} | " + " | ".join(cells) + f" | {nc:.2f} | " + (f"{out[f'{pname}/дорого']['per_run']:.2f}: ПРЕВЫШАЕТ, поднять предел хода"
                                                      if out[f'{pname}/дорого']['per_run'] > 0.5 else "хватает") + " |")
    return "\n".join(L), out


def render_grid(first: dict[str, dict[str, Any]], prices: dict[str, Price], base: Assumptions, n_tasks: int) -> str:
    L = ["## Чувствительность: 180 прогонов, $ (с кешем / без кеша)", ""]
    L.append("| Цены | шагов | размышления | 2,5 симв./токен | 1,8 симв./токен |")
    L.append("|---|---|---|---|---|")
    for pname, price in prices.items():
        for steps in (4, 8, 12):
            for think in (500, 1500, 4000):
                cells = []
                for cpt in (2.5, 1.8):
                    sc = {"steps": steps, "think": think, "chars_per_token": cpt}
                    w = scenario_cost(first, price, True, sc, base, n_tasks * 3)["total"]
                    wo = scenario_cost(first, price, False, sc, base, n_tasks * 3)["total"]
                    cells.append(f"{w:.1f} / {wo:.1f}")
                L.append(f"| {pname} | {steps} | {think} | " + " | ".join(cells) + " |")
    return "\n".join(L)


def render_first(first: dict[str, dict[str, Any]], cpts: tuple[float, ...] = (2.5, 1.8)) -> str:
    L = ["## Первый шаг (что уходит модели)", "",
         "Измерено на настоящем приложении с шлюзом-перехватчиком: всё, что уходит модели на первом шаге, включая схему и знания. "
         "Столбцы «схема» и «знания» справочные: сколько символов занимает каждая часть в проекте (в «всего» они уже входят).", ""]
    L.append("| Условие | указания, инструменты, схема, знания и вопрос, симв. | схема в проекте, симв. | знания в проекте, симв. | всего на шаге, симв. | токенов при " +
             " / ".join(str(c) for c in cpts) + " |")
    L.append("|---|---|---|---|---|---|")
    for c, f in first.items():
        tot = f["chars"]
        L.append(f"| {c} | {f['chars']:.0f} | {f['schema_chars']:.0f} | {f['knowledge_chars']:.0f} | {tot:.0f} | " +
                 " / ".join(str(round(tot / cpt)) for cpt in cpts) + " |")
    return "\n".join(L)


def main_cli(args: Any) -> int:
    from dataclasses import replace
    from pathlib import Path

    from bench.taskset import load_taskset

    ts = load_taskset(args.set)
    if args.projects:
        ts = replace(ts, projects=Path(args.projects))
    base = Assumptions(result=args.result, out=args.out, out_final=args.out_final)
    first = asyncio.run(measure_first_step(ts, (KnowledgeMode.NONE, KnowledgeMode.AUTO, KnowledgeMode.CONFIRMED)))
    table = PriceTable.load()
    prices = {"2/10": table.price_for("anthropic", "claude-sonnet-5-5"), "4/20": table.price_for("anthropic", "claude-opus-5-5")}
    n_tasks = args.tasks or len(ts.tasks)
    scen_text, scen = render_scenarios(first, prices, base, n_tasks, 60)
    text = "\n\n".join([
        "# Прикидка расходов до первого живого вызова",
        f"Допущения: результат инструмента {base.result} токенов за шаг, видимый выход {base.out} (на последнем шаге {base.out_final}), "
        "размышления оплачиваются как выход и возвращаются в историю, то есть во вход следующих шагов (500, 1500 или 4000 токенов на шаг). "
        "Цены из prices.toml: вход, чтение кеша, запись кеша, выход.",
        render_first(first), scen_text, render_grid(first, prices, base, n_tasks),
        "Пробный прогон: `python -m bench run --agent analyst.app:make --only " + ",".join(PILOT_TASKS) +
        " --attempts 1 --budget <предел> --run-id pilot`, затем `python -m bench estimate --run pilot --tasks 60`.",
    ])
    print(text)
    out = (ts.projects or ts.root) / "cost_plan.json"
    out.write_text(json.dumps({"first_step": first, "scenarios": scen, "assumptions": asdict(base)}, ensure_ascii=False, indent=2,
                              default=str), encoding="utf-8")
    (out.parent / "cost_plan.md").write_text(text, encoding="utf-8")
    print(f"\nзаписано: {out}")
    return 0
