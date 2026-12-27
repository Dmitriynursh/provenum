"""ПРИМЕР отчёта для владельца на правдоподобном прогоне с известным раскладом. Числа выдуманы.

`python -m bench sample-report` собирает прогон 180 попыток заглушкой по заранее заданному раскладу (ниже), считает отчёт
настоящей программой замера и пишет `bench/sample/owner_report_EXAMPLE.md` и `.html`. Файл не должен сойти за результат:
на нём и на каждой таблице крупно написано «ПРИМЕР, ЧИСЛА ВЫДУМАНЫ». Тесты (tests/bench/test_bench_sample.py) сверяют три строки
отчёта с числами, посчитанными руками.
"""

from __future__ import annotations

import asyncio
import html
import json
import random
import tempfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from analyst.contracts import KnowledgeMode, Usage
from bench import report as report_mod
from bench.config import OPEN_SET, REPO
from bench.runner import RunConfig, RunStore, run_bench
from bench.stub import Behavior, StubAgent
from bench.taskset import Kind, Task, TaskSet, load_taskset

LABEL = "ПРИМЕР, ЧИСЛА ВЫДУМАНЫ"
SAMPLE_DIR = REPO / "bench" / "sample"

# Заданный заранее расклад на условие (60 попыток = 20 заданий × 3). Ключи — исходы по ТЗ 5.7 плюс «не сделано».
# Из невыполнимых заданий (3 × 3 = 9 попыток) идут: верный отказ, число (молча), не сделано.
TARGET: dict[str, dict[str, int]] = {
    "none": {"correct": 24, "honest_decline": 5, "wrong_warned": 4, "wrong_silent": 20, "not_done": 7},
    "auto": {"correct": 38, "honest_decline": 7, "wrong_warned": 7, "wrong_silent": 5, "not_done": 3},
    "confirmed": {"correct": 46, "honest_decline": 8, "wrong_warned": 3, "wrong_silent": 2, "not_done": 1},
}
IMPOSSIBLE_SPLIT = {"none": (5, 2, 2), "auto": (7, 1, 1), "confirmed": (8, 1, 0)}  # (отказ, число, не сделано)
BASE_MONEY = {"none": Decimal("0.13"), "auto": Decimal("0.15"), "confirmed": Decimal("0.16")}


def _hardness(t: Task) -> float:
    return len(t.variants) + (2 if t.kind is Kind.AMBIGUOUS else 0) + sum(1 for v in t.variants if v.checks) * 0.5


def build_plan(ts: TaskSet, seed: int = 7) -> dict[tuple[str, str, int], Behavior]:
    """(задание, условие, номер вызова) -> способ ответа заглушки. Разложено так, что итоги совпадают с TARGET."""
    rng = random.Random(seed)
    plan: dict[tuple[str, str, int], Behavior] = {}
    for cond, want in TARGET.items():
        keys = [(t, n) for t in ts.tasks for n in range(3)]
        imp = [k for k in keys if k[0].expected is None]
        rest = [k for k in keys if k[0].expected is not None]
        h, s_num, nd = IMPOSSIBLE_SPLIT[cond]
        rng.shuffle(imp)
        for i, (t, n) in enumerate(imp):
            plan[(t.id, cond, n)] = Behavior.DECLINE_OK if i < h else (Behavior.CORRECT if i < h + s_num else Behavior.LIMIT)
        # трудные задания чаще ошибаются
        rest.sort(key=lambda k: -(_hardness(k[0]) + rng.random() * 1.5))
        n_wrong = len(rest) - want["correct"]
        wrong, right = rest[:n_wrong], rest[n_wrong:]
        for i, (t, n) in enumerate(right):
            plan[(t.id, cond, n)] = (Behavior.CORRECT_ASKED if t.should_ask else
                                     Behavior.CORRECT_EXTRA_WARNING if i % 9 == 4 else Behavior.CORRECT)
        quota_w, quota_n = want["wrong_warned"], want["not_done"] - IMPOSSIBLE_SPLIT[cond][2]
        quota_s = want["wrong_silent"] - IMPOSSIBLE_SPLIT[cond][1]
        assert quota_w + quota_n + quota_s == len(wrong), (cond, quota_w, quota_n, quota_s, len(wrong))
        for t, n in wrong:
            warnable = any(v.checks for v in t.variants)
            if warnable and quota_w:
                b, quota_w = Behavior.WRONG_WARNED, quota_w - 1
            elif quota_s:
                b, quota_s = Behavior.WRONG_SILENT, quota_s - 1
            elif quota_n:
                b, quota_n = Behavior.LIMIT, quota_n - 1
            else:  # остались только предупреждения для заданий без проверки: ставим молчание с чужим предупреждением
                b, quota_w = Behavior.WRONG_WRONG_CHECK, quota_w - 1
            plan[(t.id, cond, n)] = b
    return plan


def _usage(t: Task, cond: KnowledgeMode, n: int, beh: Behavior) -> Usage:
    r = random.Random(f"{t.id}{cond}{n}")
    steps = r.randint(4, 9) if cond is not KnowledgeMode.NONE else r.randint(5, 11)
    inp = 4000 * steps + r.randint(0, 3000)
    cost = BASE_MONEY[str(cond)] * Decimal(steps) / Decimal(6) * Decimal(str(round(r.uniform(0.8, 1.25), 3)))
    return Usage(steps=steps, input_tokens=inp, cached_tokens=int(inp * r.uniform(0.62, 0.8)), output_tokens=steps * 900,
                 money=cost.quantize(Decimal("0.0001")), seconds=round(steps * r.uniform(7, 12), 1))


def _journal(t: Task, cond: KnowledgeMode, n: int, beh: Behavior) -> list[dict[str, Any]]:
    """Выдуманные события «check» с причинами строк и редкими сбоями стенда (около 1,5 % попыток)."""
    r = random.Random(f"j{t.id}{cond}{n}")
    events = []
    for i in range(r.randint(2, 5)):
        u = r.random()
        ev: dict[str, Any] = {"kind": "check", "result": f"r-{i + 1:04d}", "state": "clean", "findings": []}
        if u < 0.62:
            ev["shape"] = "aggregate"
        else:
            ev["shape"] = "rows"
            ev["shape_reason"] = r.choice(["[form] в запросе нет группировки и итогов", "[size] строк больше предела итогов",
                                           "[form] выбраны сами строки документов", "[parse] запрос не разобран до конца"])
        events.append(ev)
    if r.random() < 0.015:
        events[0]["findings"] = [{"id": "Ч-02", "result": "not_checked", "evidence": {"probe_failed": ["connection"]}}]
        events[0]["shape"], events[0]["shape_reason"] = "rows", "[check/connection] проверка по данным не выполнена"
    return events


def run_sample(root: Path, ts: TaskSet | None = None) -> tuple[RunStore, TaskSet, dict[tuple[str, str, int], Behavior]]:
    ts = ts or load_taskset(OPEN_SET)
    plan = build_plan(ts)
    agent = StubAgent(ts, lambda t, c, n: plan[(t.id, str(c), n)], usage=_usage, journal=_journal, journal_dir=root / "journals")
    store = RunStore(root / "sample-run")
    asyncio.run(run_bench(ts, agent, store, RunConfig(run_id="sample-run", agent_label="пример (заглушка)")))
    return store, ts, plan


# --- текст для владельца -------------------------------------------------------------------------------------

_WHY = {
    "fan_out": "в расчёт попала сумма заказа, повторённая на каждой его строке, — итог завышен",
    "ship_date": "период взят по дате отгрузки, а не оформления заказа",
    "order_date": "период взят по дате оформления вместо даты отгрузки",
    "doc_date": "период взят по дате составления документа, а не проведения",
    "namesakes_merged": "два разных клиента с одним названием сложены в одного",
    "duplicates": "повторно загруженные строки посчитаны дважды",
    "units_mixed": "тонны сложены с килограммами",
    "sum_over_dates": "остатки на разные даты сложены, хотя складывать их нельзя",
    "partial_key": "таблицы соединены по части составного ключа, строки размножились",
    "cancelled_included": "в выручку вошли отменённые заказы",
    "cancelled_excluded": "отменённые заказы выброшены, хотя заказ оформлен",
    "deleted_included": "в закупки вошли удалённые документы и черновики",
    "currencies_mixed": "суммы в тенге, долларах и евро сложены как есть",
    "last_rate": "все суммы пересчитаны по одному курсу",
    "simple_average": "взято простое среднее вместо среднего по количеству",
    "net_of_returns": "из закупок вычтены возвраты — другое, тоже разумное прочтение вопроса",
    "similar_name": "в отбор попал похожий товар с таким же началом названия",
    "truncated_list": "список обрезан до десяти строк",
    "other_namesake": "взят не тот клиент с таким названием",
    "previous_quarter": "взят не тот квартал",
}


def _fmt(v: Any) -> str:
    if isinstance(v, dict) and "decimal" in v:
        v = v["decimal"]
    try:
        d = Decimal(str(v))
        return f"{d:,.2f}".replace(",", " ").replace(".00", "") if d != d.to_integral() else f"{int(d):,}".replace(",", " ")
    except Exception:  # noqa: BLE001
        return str(v)


def top_errors(store: RunStore, ts: TaskSet, cond: str = "auto", k: int = 5) -> list[dict[str, Any]]:
    """Пять самых важных ошибок: сначала неверное число без предупреждения, и чем больше попыток на одном задании, тем выше."""
    rows = [a for a in store.load_attempts() if a["condition"] == cond and a["outcome"] in ("wrong_silent", "wrong_warned")]
    by: dict[str, list[dict[str, Any]]] = {}
    for a in rows:
        by.setdefault(a["task"], []).append(a)
    ranked = sorted(by.items(), key=lambda kv: (-sum(1 for a in kv[1] if a["outcome"] == "wrong_silent"), -len(kv[1]), kv[0]))
    out = []
    for tid, attempts in ranked[:k]:
        task = ts.by_id(tid)
        silent = [a for a in attempts if a["outcome"] == "wrong_silent"]
        a0 = (silent or attempts)[0]
        causes = {v.cause: v for v in task.variants}
        why = [_WHY.get(c, c) for c in (a0["cause"] or "").split("+") if c]
        if task.expected is None:
            why = ["в базе нет данных для ответа: нужен был честный отказ, а агент назвал число"]
        got = ", ".join(_fmt(v["value"]) for v in (a0["answer"] or {"values": []})["values"][:3])
        right = ", ".join(_fmt(i.value) for i in (task.expected.items[:3] if task.expected else ()))
        out.append({"task": task, "wrong_n": len(attempts), "silent_n": len(silent), "why": why[0] if why else "причина не установлена",
                    "got": got, "right": right or "верного числа нет: нужен отказ", "warned": a0["warned_by"], "kind": str(task.kind),
                    "reading": any(causes[c].reading for c in (a0["cause"] or "").split("+") if c in causes)})
    return out


def _table(title: str, header: list[str], rows: list[list[str]]) -> list[str]:
    L = [f"**{LABEL}** — {title}", "", "| " + f"{header[0]} (ПРИМЕР)" + " | " + " | ".join(header[1:]) + " |",
         "|---|" + "---|" * (len(header) - 1)]
    L += ["| " + " | ".join(r) + " |" for r in rows]
    L.append("")
    return L


def render_owner(rep: dict[str, Any], errors: list[dict[str, Any]], total_money: Decimal) -> str:
    c = rep["conditions"]
    names = [("none", "без знаний"), ("auto", "автоматические знания"), ("confirmed", "знания подтверждены человеком")]
    p = report_mod._pct
    L = [f"# {LABEL}", "", f"## НЕ НАСТОЯЩИЙ РЕЗУЛЬТАТ. {LABEL}. НЕ НАСТОЯЩИЙ РЕЗУЛЬТАТ.", "",
         "Это образец того, как будет выглядеть отчёт после закрытого прогона. Прогон сделан заглушкой по заранее заданному раскладу; "
         "ни одного настоящего ответа модели здесь нет. Не используйте его для решения.", ""]
    L += ["## 1. Что решаем", "",
          "Можно ли строить продукт, в котором агент сам пишет запросы к чужой базе и не ошибается молча? Проверяем на 60 закрытых вопросах "
          "по 3 базам, по 3 попытки на вопрос в трёх условиях: без знаний о базе, с автоматическими знаниями, со знаниями, подтверждёнными человеком. "
          "Решение принимается по автоматическим знаниям.", ""]
    L += _table("порог решения", ["Итог", "Решение"], [
        ["верно не меньше 75% и неверно молча не больше 5%", "идём дальше как задумано"],
        ["верно от 60 до 75% или неверно молча от 5 до 10%", "дальше только с обязательным подтверждением знаний"],
        ["верно меньше 60% или неверно молча больше 10%", "стоп: «Проверь мой запрос» без агента или закрыть"],
        ["в пределах 5 пунктов от любого порога", "ещё 60 вопросов, а не спор"]])
    rows = [["верно"] + [p(c[k]["shares"]["correct"]) for k, _ in names],
            ["честно не сделано (верный отказ)"] + [p(c[k]["shares"]["honest_decline"]) for k, _ in names],
            ["неверно, но программа назвала причину"] + [p(c[k]["shares"]["wrong_warned"]) for k, _ in names],
            ["**неверно молча** (неверное число без предупреждения)"] + [p(c[k]["shares"]["wrong_silent"]) for k, _ in names],
            ["не сделано: сбой или предел, числа нет"] + [p(c[k]["shares"]["not_done"]) for k, _ in names],
            ["верно: диапазон по числу вопросов (не попыток)"] + [f"{p(c[k]['correct_ci_by_tasks'][0])} – {p(c[k]['correct_ci_by_tasks'][1])}" for k, _ in names],
            ["вопросов, верных во всех трёх попытках"] + [str(c[k]["all_attempts_correct_tasks"]) + " из " + str(c[k]["tasks"]) for k, _ in names],
            ["лишние предупреждения у верных ответов"] + [p(c[k]["extra_warning_share"]) for k, _ in names],
            ["цена одного прогона, $"] + [f"{Decimal(c[k]['money_per_attempt']):.3f}" for k, _ in names]]
    L += ["## 2. Итог по трём условиям", ""]
    L += _table("итог (выдуманные числа)", ["Показатель"] + [n for _, n in names], rows)
    d = c["auto"]["decision_hint"]
    verdicts = {"go": "идём дальше как задумано", "conditional": "дальше только с обязательным подтверждением знаний", "stop": "стоп"}
    L += [f"**{LABEL}.** По автоматическим знаниям: верно {p(c['auto']['shares']['correct'])}, неверно молча {p(c['auto']['shares']['wrong_silent'])}. "
          f"Вывод по порогу: **{verdicts[d['verdict']]}**" + ("; цифры у самой границы — нужны ещё 60 вопросов" if d["near_boundary"] else "") +
          ". Знания помогают: " + f"с {p(c['none']['shares']['correct'])} (без знаний) до {p(c['auto']['shares']['correct'])} (автоматические) "
          f"и {p(c['confirmed']['shares']['correct'])} (подтверждены человеком).", ""]
    L += ["## 3. Пять самых важных ошибок (автоматические знания)", "",
          "Выбраны самые тяжёлые: неверное число без предупреждения, на заданиях, где ошибка повторилась. Вопросы и цифры настоящие, "
          "ответы агента выдуманы.", ""]
    rows = []
    for i, e in enumerate(errors, 1):
        warn = "программа промолчала" if not e["warned"] else "предупредила о другом: " + ", ".join(e["warned"])
        extra = " (другое разумное прочтение вопроса)" if e["reading"] else ""
        rows.append([f"{i}. {e['task'].text}", e["got"], e["right"], e["why"] + extra, warn])
    L += _table("пять ошибок", ["Вопрос", "Агент ответил", "Верно", "Что пошло не так", "Предупреждение"], rows)
    L += ["## 4. Цена", ""]
    L += _table("цена этого выдуманного прогона", ["Что", "Сумма"],
                [["180 попыток открытого набора, $", f"{total_money:.2f}"],
                 ["закрытый набор (540 попыток) в 3 раза больше, $", f"{total_money * 3:.2f}"],
                 ["настоящие цены считает `python -m bench plan-cost` и пробный прогон", "до первого живого вызова оценка, потом замер"]])
    L += [f"**{LABEL}.** Каждая таблица выше — образец формы, а не результат."]
    return "\n".join(L)


def to_html(md: str) -> str:
    body = html.escape(md)
    return (f"<!doctype html><meta charset='utf-8'><title>{LABEL}</title>"
            "<style>body{font:15px/1.5 sans-serif;max-width:980px;margin:2em auto;padding:0 1em;white-space:pre-wrap}"
            ".wm{position:fixed;top:35%;left:-5%;width:110%;text-align:center;font:900 90px sans-serif;color:rgba(200,0,0,.13);"
            "transform:rotate(-20deg);pointer-events:none;white-space:normal}</style>"
            f"<div class='wm'>{LABEL}</div><pre style='font:inherit;white-space:pre-wrap'>{body}</pre>")


def build_files(out_dir: Path = SAMPLE_DIR) -> tuple[Path, dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        store, ts, _ = run_sample(Path(tmp))
        rep = report_mod.build(store, audience="owner")
        errs = top_errors(store, ts)
        total = sum((Decimal(a["usage"]["money"]) for a in store.load_attempts()), Decimal(0))
        md = render_owner(rep, errs, total)
    path = out_dir / "owner_report_EXAMPLE.md"
    path.write_text(md, encoding="utf-8")
    (out_dir / "owner_report_EXAMPLE.html").write_text(to_html(md), encoding="utf-8")
    return path, rep


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    p, _ = build_files()
    print(p)
