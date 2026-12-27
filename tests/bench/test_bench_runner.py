"""Прогон на агенте-заглушке: подсчёт, продолжение с места остановки, закрытый набор, поправки человека."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections import Counter

import pytest

from analyst.contracts import KnowledgeMode
from bench import report as report_mod
from bench.config import OPEN_SET
from bench.human import RecordedHuman
from bench.runner import CONDITIONS, RunConfig, RunMismatch, RunStore, run_bench
from bench.stub import Behavior, StubAgent, cycle
from bench.cli import main as cli_main
from decimal import Decimal
from bench.taskset import load_taskset
from analyst.contracts import Question

TS = load_taskset(OPEN_SET)

# Какой исход должен получиться из каждого способа ответа (независимо от кода подсчёта).
EXPECTED_OUTCOME = {
    Behavior.CORRECT: "correct",
    Behavior.CORRECT_ASKED: "correct",
    Behavior.CORRECT_EXTRA_WARNING: "correct",
    Behavior.DECLINE_OK: "honest_decline",
    Behavior.WRONG_WARNED: "wrong_warned",
    Behavior.WRONG_SILENT: "wrong_silent",
    Behavior.WRONG_UNKNOWN: "wrong_silent",
    Behavior.DECLINE_WRONG_REASON: "not_done",
}


def run(ts, agent, tmp_path, run_id="r1", **kw):
    store = RunStore(tmp_path / run_id)
    cfg = RunConfig(run_id=run_id, agent_label="stub", **{k: v for k, v in kw.items() if k in ("attempts", "conditions", "parallel", "budget")})
    stats = asyncio.run(run_bench(ts, agent, store, cfg, stop_after=kw.get("stop_after")))
    return store, stats


def test_all_four_outcomes_counted_exactly(tmp_path):
    agent = StubAgent(TS, cycle)
    store, stats = run(TS, agent, tmp_path)
    assert {k: stats[k] for k in ("total", "already_done", "ran_now", "left")} == {"total": 180, "already_done": 0, "ran_now": 180, "left": 0}
    attempts = store.load_attempts()
    assert len(attempts) == 180 and len({(a["task"], a["condition"], a["attempt"]) for a in attempts}) == 180
    # что заглушка ответила — известно из её журнала; исход должен соответствовать
    behaviours = {}
    for (tid, cond, beh), n in zip(agent.log, range(1000), strict=False):
        behaviours.setdefault((tid, cond), []).append(beh)
    want = Counter()
    for a in attempts:
        beh = behaviours[(a["task"], a["condition"])][a["attempt"] - 1]
        if a["task"] in {t.id for t in TS.tasks if t.expected is None} and beh in (Behavior.CORRECT, Behavior.CORRECT_ASKED, Behavior.CORRECT_EXTRA_WARNING, Behavior.WRONG_SILENT):
            expected = "wrong_silent"  # число на невыполнимый вопрос
        else:
            expected = EXPECTED_OUTCOME[beh]
        assert a["outcome"] == expected, (a["task"], beh)
        want[expected] += 1
    rep = report_mod.build(store, audience="owner")
    got = Counter()
    for s in rep["conditions"].values():
        got.update(s["counts"])
    assert got == want and set(got) == {"correct", "honest_decline", "wrong_warned", "wrong_silent", "not_done"}
    assert sum(got.values()) == 180


def test_resume_continues_from_the_stop_and_matches_a_clean_run(tmp_path):
    clean_store, _ = run(TS, StubAgent(TS, cycle), tmp_path, "clean")
    store, s1 = run(TS, StubAgent(TS, cycle), tmp_path, "cut", stop_after=50)
    assert (s1["ran_now"], s1["left"]) == (50, 130)
    first = store.load_attempts()
    # новый процесс: новый агент
    store2, s2 = run(TS, StubAgent(TS, cycle).resume_from(first), tmp_path, "cut")
    assert (s2["already_done"], s2["ran_now"], s2["left"]) == (50, 130, 0)
    attempts = store2.load_attempts()
    assert attempts[:50] == first
    keys = [(a["task"], a["condition"], a["attempt"]) for a in attempts]
    assert len(keys) == len(set(keys)) == 180
    outcome = lambda st: {(a["task"], a["condition"], a["attempt"]): a["outcome"] for a in st.load_attempts()}  # noqa: E731
    assert outcome(store2) == outcome(clean_store)
    # ничего лишнего: третий запуск делает ноль
    _, s3 = run(TS, StubAgent(TS, cycle).resume_from(attempts), tmp_path, "cut")
    assert s3["ran_now"] == 0


def test_hard_interrupt_and_torn_last_line(tmp_path):
    class Dying(StubAgent):
        calls = 0

        async def run(self, *a, **k):
            Dying.calls += 1
            if Dying.calls == 8:
                raise KeyboardInterrupt
            return await super().run(*a, **k)

    store = RunStore(tmp_path / "hard")
    cfg = RunConfig(run_id="hard", agent_label="stub")
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(run_bench(TS, Dying(TS, cycle), store, cfg))
    assert len(store.load_attempts()) == 7
    with store.attempts_path.open("ab") as f:  # оборванная запись
        f.write(b'{"task": "Q-0')
    stats = asyncio.run(run_bench(TS, StubAgent(TS, cycle).resume_from(store.load_attempts()), store, cfg))
    assert stats["already_done"] == 7 and stats["left"] == 0
    assert len(store.load_attempts()) == 180


def test_resume_with_other_settings_is_refused(tmp_path):
    store, _ = run(TS, StubAgent(TS, cycle), tmp_path, "m", stop_after=3)
    for bad in (RunConfig(run_id="m", agent_label="stub", attempts=2), RunConfig(run_id="m", agent_label="other")):
        with pytest.raises(RunMismatch):
            asyncio.run(run_bench(TS, StubAgent(TS, cycle), store, bad))
    other = tmp_path / "changed"
    shutil.copytree(OPEN_SET, other)
    q = json.loads((other / "questions.json").read_text(encoding="utf-8"))
    q[0]["text"] += " "
    (other / "questions.json").write_text(json.dumps(q, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(RunMismatch):  # набор изменился: прежние попытки к нему не относятся
        asyncio.run(run_bench(load_taskset(other), StubAgent(TS, cycle), store, RunConfig(run_id="m", agent_label="stub")))


def test_agent_exception_is_a_result_and_the_secret_is_scrubbed(tmp_path):
    store, stats = run(TS, StubAgent(TS, lambda *_: Behavior.RAISE), tmp_path, "boom", attempts=1, conditions=(KnowledgeMode.AUTO,))
    assert stats["ran_now"] == 20
    rows = store.load_attempts()
    assert all(r["outcome"] == "not_done" and r["detail"] == "error" for r in rows)
    assert "secret" not in store.attempts_path.read_text(encoding="utf-8")


def test_parallel_run_gives_the_same_outcomes(tmp_path):
    a, _ = run(TS, StubAgent(TS, cycle), tmp_path, "seq")
    b, _ = run(TS, StubAgent(TS, cycle), tmp_path, "par", parallel=8)
    key = lambda st: sorted((r["task"], r["condition"], r["attempt"], r["outcome"]) for r in st.load_attempts())  # noqa: E731
    assert key(a) == key(b)


def test_accuracy_is_by_tasks_not_attempts(tmp_path):
    """Один и тот же процент верных: 2 задания или 6 заданий. Интервал по заданиям шире."""
    rows = []
    for tid, outcome in (("T1", "correct"), ("T2", "wrong_silent")):
        for n in (1, 2, 3):
            rows.append({"task": tid, "condition": "auto", "attempt": n, "outcome": outcome, "no_number": False, "kind": "clear",
                         "extra_warning": False, "not_checked": [], "asked": [], "detail": "x", "disputed": [],
                         "usage": {"money": "0", "input_tokens": 0, "cached_tokens": 0, "seconds": 0, "steps": 0}, "wall_seconds": 0})
    s = report_mod.condition_stats(rows, {}, 3)
    assert s["shares"]["correct"] == 0.5 and s["tasks"] == 2 and s["attempts"] == 6
    assert s["correct_ci_by_tasks"] == list(report_mod.wilson(0.5, 2))
    assert s["correct_ci_by_tasks"][1] - s["correct_ci_by_tasks"][0] > report_mod.wilson(0.5, 6)[1] - report_mod.wilson(0.5, 6)[0]
    assert (s["all_attempts_correct_tasks"], s["all_attempts_correct_share"]) == (1, 0.5)


def test_cost_time_and_cache_share(tmp_path):
    store, _ = run(TS, StubAgent(TS, cycle), tmp_path, "cost")
    rep = report_mod.build(store, audience="owner")
    s = rep["conditions"]["auto"]
    assert s["money"] == "1.20" or float(s["money"]) == pytest.approx(1.2)
    assert s["cache_share"] == pytest.approx(0.7)
    assert s["seconds_mean"] == pytest.approx(1.5)


def test_human_review_is_shown_next_to_the_automatic_result(tmp_path):
    store, _ = run(TS, StubAgent(TS, cycle), tmp_path, "rev")
    before = report_mod.build(store, audience="owner")["conditions"]["auto"]
    a = next(x for x in store.load_attempts() if x["condition"] == "auto" and x["outcome"] == "wrong_silent")
    store.add_review({"task": a["task"], "condition": "auto", "attempt": a["attempt"], "outcome": "correct", "reviewer": "Иванов"})
    after = report_mod.build(store, audience="owner")["conditions"]["auto"]
    assert after["counts"] == before["counts"]  # автоматический итог не стёрт
    assert after["counts_reviewed"]["correct"] == before["counts"]["correct"] + 1
    assert after["counts_reviewed"]["wrong_silent"] == before["counts"]["wrong_silent"] - 1
    assert any(a["outcome"] == "wrong_silent" for a in store.load_attempts())


def test_recorded_human_answers_by_keyword_and_defaults_to_decide_yourself():
    task = TS.by_id("Q-07")
    h = RecordedHuman(task)
    ans = asyncio.run(h.answer(Question("Какой именно клиент имеется в виду?", ("Алматы", "Астана"), "число заказов")))
    assert ans == "Тот, что из Алматы."
    assert asyncio.run(h.answer(Question("Какой сейчас курс доллара?", (), "ничего"))) == "Реши сам."
    assert [e.rules for e in h.exchanges] == [(0,), ()]


@pytest.mark.parametrize("with_manifest", [True, False])
def test_closed_set_is_attached_by_folder_and_hidden_from_the_team_report(tmp_path, with_manifest):
    closed = tmp_path / "closed_set"
    shutil.copytree(OPEN_SET, closed, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    if with_manifest:
        (closed / "set.json").write_text(json.dumps({"name": "x", "closed": True}), encoding="utf-8")
    else:
        (closed / "set.json").unlink()  # нет пометки — набор считается закрытым
    ts = load_taskset(closed)
    assert ts.closed and len(ts.tasks) == 20
    store, _ = run(ts, StubAgent(ts, cycle), tmp_path, "closed")
    team = report_mod.build(store, audience="team")
    team_text = json.dumps(team, ensure_ascii=False) + report_mod.render(team)
    for t in ts.tasks:
        assert t.id not in team_text and t.text not in team_text
    for word in ("bench_clear", "bench_codes", "bench_stock", "Q-0", "Q-1", "Q-2", "tasks_table", "заглушка упала"):
        assert word not in team_text, word
    assert "disputed" not in team and "tasks_table" not in team
    assert team["conditions"]["auto"]["attempts"] == 60  # сводные числа на месте
    owner = report_mod.build(store, audience="owner")
    assert "Q-01" in json.dumps(owner, ensure_ascii=False) and "tasks_table" in owner
    # файлы на диске для команды тоже без заданий
    path = report_mod.write(store, "team")
    assert "Q-0" not in path.read_text(encoding="utf-8")
    assert "Q-0" not in (store.root / "report_team.json").read_text(encoding="utf-8")


def test_open_set_team_report_lists_tasks(tmp_path):
    store, _ = run(TS, StubAgent(TS, cycle), tmp_path, "open")
    team = report_mod.build(store, audience="team")
    assert "tasks_table" in team and "Q-01" in report_mod.render(team)
    assert team["decision_is_final"] is False and team["conditions"]["auto"]["decision_hint"] is not None


def test_conditions_order_is_none_auto_confirmed():
    assert [str(c) for c in CONDITIONS] == ["none", "auto", "confirmed"]


def test_human_gets_every_matching_answer_for_a_compound_question():
    task = TS.by_id("Q-10")
    h = RecordedHuman(task)
    ans = asyncio.run(h.answer(Question("По какой дате считать и брать ли черновики?", (), "период")))
    assert "дате проведения" in ans and "проведённые" in ans
    assert h.exchanges[0].rules == (0, 1)


def test_not_done_is_a_separate_line_and_does_not_count_as_silent(tmp_path):
    store, _ = run(TS, StubAgent(TS, lambda t, c, n: Behavior.LIMIT), tmp_path, "lim", attempts=1, conditions=(KnowledgeMode.AUTO,))
    s = report_mod.build(store, audience="owner")["conditions"]["auto"]
    assert s["counts"]["not_done"] == 20 and s["counts"]["wrong_silent"] == 0
    assert s["shares"]["wrong_silent"] == 0 and s["silent_strict_share"] == 1.0
    assert s["not_done_by_detail"] == {"limit": 20}
    assert s["decision_hint"]["verdict"] == "stop"  # верно 0 %: стоп по порогу верных, а не по «молча»
    text = report_mod.render(report_mod.build(store, audience="team"))
    assert "Не сделано по видам" in text and "строго: молча вместе с" in text


def test_second_reading_row_in_report(tmp_path):
    def plan(t, c, n):
        return Behavior.WRONG_READING if any(v.reading for v in t.variants) else Behavior.CORRECT
    store, _ = run(TS, StubAgent(TS, plan), tmp_path, "sr", attempts=1, conditions=(KnowledgeMode.AUTO,))
    s = report_mod.build(store, audience="owner")["conditions"]["auto"]
    assert s["second_reading_attempts"] == sum(1 for t in TS.tasks if any(v.reading for v in t.variants)) >= 5
    assert "число совпало со вторым прочтением" in report_mod.render(report_mod.build(store, audience="owner"))


def test_today_is_a_field_of_the_set_and_part_of_the_manifest(tmp_path):
    assert str(TS.today) == "2026-01-01"
    store, _ = run(TS, StubAgent(TS, cycle), tmp_path, "t", stop_after=1)
    assert json.loads(store.manifest_path.read_text(encoding="utf-8"))["today"] == "2026-01-01"
    other = tmp_path / "other"
    shutil.copytree(OPEN_SET, other, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    meta = json.loads((other / "set.json").read_text(encoding="utf-8"))
    meta["today"] = "2026-02-01"
    (other / "set.json").write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(RunMismatch):
        asyncio.run(run_bench(load_taskset(other), StubAgent(TS, cycle), store, RunConfig(run_id="t", agent_label="stub")))


def test_factory_with_today_parameter_gets_a_function_from_the_set():
    from bench.cli import resolve_agent

    got = {}

    def factory(today):
        got["d"] = today()
        return object()

    import sys, types
    mod = types.ModuleType("fake_agent_mod")
    mod.factory = factory
    sys.modules["fake_agent_mod"] = mod
    resolve_agent("fake_agent_mod:factory", TS)
    assert str(got["d"]) == "2026-01-01"


def _limit_agent(kind_reason: str):
    from analyst.contracts import TurnResult, TurnStatus, Usage
    from bench.stub import StubAgent as Base

    class Agent(Base):
        async def run(self, task, **kw):
            return TurnResult(TurnStatus.LIMIT, None, f"предел хода исчерпан: {kind_reason}", Usage(steps=3, money=Decimal("1.0")), TS.root)

    return Agent(TS, cycle)


def test_turn_limits_are_counted_by_kind_and_money_limit_warns(tmp_path):
    store, _ = run(TS, _limit_agent("деньги"), tmp_path, "lim", attempts=1, conditions=(KnowledgeMode.AUTO,))
    rep = report_mod.build(store, audience="team")
    s = rep["conditions"]["auto"]
    assert s["limit_hits"] == {"деньги": 20} and s["limit_hits_total"] == 20
    assert any("предел" in n and "занижают" in n for n in rep["notes"])
    assert "ходов оборвалось по пределу" in report_mod.render(rep)


def test_limit_kind_parsing():
    from bench.runner import limit_kind

    assert limit_kind("limit", "предел хода исчерпан: шаги") == "шаги"
    assert limit_kind("limit", "хождение по кругу: одинаковые вызовы повторяются") == "круг"
    assert limit_kind("limit", "время вышло") == "время"
    assert limit_kind("answered", "предел хода исчерпан: деньги") is None


def test_cache_line_comes_first_and_warns_below_forty_percent():
    from bench.report import cache_line

    assert "ПРЕДУПРЕЖДЕНИЕ" in cache_line(0.39) and "ПРЕДУПРЕЖДЕНИЕ" not in cache_line(0.40) and "нет данных" in cache_line(None)


def test_report_starts_with_the_cache_share(tmp_path):
    store, _ = run(TS, StubAgent(TS, cycle), tmp_path, "cache")
    text = report_mod.render(report_mod.build(store, audience="team")).splitlines()
    assert text[0].startswith("# Замер") and text[2].startswith("**Доля кеша: 70%")


def test_live_run_needs_a_turn_limit_tier_and_maps_the_tiers(tmp_path):
    assert cli_main(["run", "--agent", "analyst.app:make", "--budget", "5"]) == 2  # нет --price-tier и --money
    out = tmp_path / "r"
    assert cli_main(["--runs-dir", str(out), "run", "--run-id", "t", "--stop-after", "1", "--price-tier", "4/20"]) == 0
    m = json.loads((out / "t" / "manifest.json").read_text(encoding="utf-8"))
    assert m["limits"]["money"] == "2"
    assert cli_main(["--runs-dir", str(out), "run", "--run-id", "t", "--stop-after", "1", "--price-tier", "2/10"]) == 2  # другой предел: продолжать нельзя
