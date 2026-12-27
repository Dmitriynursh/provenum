"""Замер целиком без живой модели: `python -m bench run --agent ...` с настоящим приложением и записанными ответами.

Три вопроса (верный ответ, второй верный ответ, честный отказ) в трёх условиях знаний. Эталоны для этого набора написаны
здесь же: числа берутся прямым запросом к серверу. Эталоны открытого набора не используются.
"""

from __future__ import annotations

from analyst.contracts import STAGE0_CHECKS

import json
import sys
from pathlib import Path

import bench_recorded
import pytest
from agent_stubs import call, final, reply
from agent_support import SHARED, direct

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analyst.app import Paths  # noqa: E402

Q_COUNT = "Сколько у нас клиентов из Алматы?"
Q_SUM = "Какая общая сумма заказов за всё время?"
Q_NONE = "Какая температура была на складе?"


def answer(text, result, column):
    return final(json.dumps({"blocks": [{"text": text, "refs": {"n1": {"result": result, "column": column}}}], "assumptions": [], "not_done": []}, ensure_ascii=False))


def write_set(root: Path, projects: Path) -> Path:
    count = direct("bench_clear", "select count(*) from public.customers where city = 'Алматы'")
    total = direct("bench_clear", "select sum(total_amount) from public.orders")
    (root / "answers").mkdir(parents=True)
    (root / "set.json").write_text(json.dumps({"name": "mini", "closed": False, "today": "2024-12-31", "projects": str(projects)}), encoding="utf-8")
    (root / "questions.json").write_text(json.dumps([
        {"id": "M-01", "source": "bench_clear", "text": Q_COUNT},
        {"id": "M-02", "source": "bench_clear", "text": Q_SUM},
        {"id": "M-03", "source": "bench_clear", "text": Q_NONE},
    ], ensure_ascii=False), encoding="utf-8")
    exp = lambda v: {"items": [{"type": "number", "value": str(v)}]}  # noqa: E731
    for tid, body in {
        "M-01": {"kind": "clear", "expected": exp(count)},
        "M-02": {"kind": "clear", "expected": exp(total)},
        "M-03": {"kind": "impossible", "decline": {"reasons": [["температур"]]}},
    }.items():
        (root / "answers" / f"{tid}.json").write_text(json.dumps({"id": tid, **body, "reviewed_by": "тест"}, ensure_ascii=False), encoding="utf-8")
    return root


def test_bench_run_with_the_real_application(tmp_path, projects, capsys):
    from bench import cli as bench_cli

    ts = write_set(tmp_path / "set", projects["bench_clear"].parent)
    bench_recorded.PATHS["paths"] = Paths(tmp_path / "own", SHARED)
    bench_recorded.SCRIPTS.update({
        Q_COUNT: [reply(call("query_run", sql="SELECT count(*) AS n FROM public.customers WHERE city = 'Алматы'")), answer("Клиентов из Алматы: {{n1}}.", "r-FIRST", "n")],
        Q_SUM: [reply(call("query_run", sql="SELECT sum(total_amount) AS total FROM public.orders")), answer("Сумма заказов: {{n1}}.", "r-FIRST", "total")],
        Q_NONE: [reply(call("source_search", query="температура")), final('{"declined":"в источнике нет данных о температуре, искал по слову температура"}')],
    })
    runs = tmp_path / "runs"
    code = bench_cli.main(["--runs-dir", str(runs), "run", "--set", str(ts), "--agent", "bench_recorded:make", "--attempts", "1", "--budget", "10", "--price-tier", "2/10", "--run-id", "t1"])
    out = capsys.readouterr().out
    assert code == 0, out
    attempts = [json.loads(line) for line in (runs / "t1" / "attempts.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(attempts) == 9 and {a["condition"] for a in attempts} == {"none", "auto", "confirmed"}
    by = {(a["task"], a["condition"]): a for a in attempts}
    for cond in ("none", "auto", "confirmed"):
        assert by[("M-01", cond)]["outcome"] == "correct", by[("M-01", cond)]
        assert by[("M-02", cond)]["outcome"] == "correct", by[("M-02", cond)]
        assert by[("M-03", cond)]["outcome"] == "honest_decline", by[("M-03", cond)]
    one = by[("M-01", "auto")]
    assert one["usage"]["steps"] == 2 and one["usage"]["money"] != "0" and Path(one["journal"]).exists()
    assert one["answer"]["values"][0]["checks"] and len(one["answer"]["values"][0]["checks"]) == len(STAGE0_CHECKS)
    assert "отчёт (team)" in out and "отчёт (owner)" in out
