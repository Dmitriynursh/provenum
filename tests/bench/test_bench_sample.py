"""Правдоподобный прогон 180 с известным раскладом: три строки отчёта проверены руками; образец отчёта помечен как пример."""

from __future__ import annotations

import re
from collections import Counter

import pytest

from bench import report as report_mod
from bench import sample

# Руками: p = верно/60 при 20 заданиях, z = 1.96, d = 1 + z²/20 = 1.19208, центр = (p + z²/40)/d, полуширина = z·√(p(1-p)/20 + z²/1600)/d.
#   без знаний: p = 24/60 = 0.4000 -> центр 0.41609, полуширина 0.19731 -> 0.2188 … 0.6134
#   авто:       p = 38/60 = 0.6333 -> центр 0.61186, полуширина 0.19463 -> 0.4172 … 0.8065
#   человек:    p = 46/60 = 0.7667 -> центр 0.72367, полуширина 0.17514 -> 0.5486 … 0.8988
HAND = {
    "none": {"correct": 24 / 60, "silent": 20 / 60, "ci": (0.2188, 0.6134)},
    "auto": {"correct": 38 / 60, "silent": 5 / 60, "ci": (0.4172, 0.8065)},
    "confirmed": {"correct": 46 / 60, "silent": 2 / 60, "ci": (0.5486, 0.8988)},
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    store, ts, plan = sample.run_sample(tmp_path_factory.mktemp("sample"))
    return store, ts, plan, report_mod.build(store, audience="owner")


def test_plan_gives_the_planned_split_before_any_counting(built):
    _, ts, plan, _ = built
    from bench.stub import Behavior
    kinds = {
        Behavior.CORRECT: "correct", Behavior.CORRECT_ASKED: "correct", Behavior.CORRECT_EXTRA_WARNING: "correct",
        Behavior.DECLINE_OK: "honest_decline", Behavior.WRONG_WARNED: "wrong_warned", Behavior.WRONG_SILENT: "wrong_silent",
        Behavior.WRONG_WRONG_CHECK: "wrong_silent", Behavior.LIMIT: "not_done",
    }
    for cond, want in sample.TARGET.items():
        got = Counter()
        for (tid, c, n), b in plan.items():
            if c == cond:
                # число на невыполнимый вопрос — «молча», а не «верно»
                got["wrong_silent" if ts.by_id(tid).expected is None and kinds[b] == "correct" else kinds[b]] += 1
        assert dict(got) == want and sum(want.values()) == 60


def test_report_matches_the_hand_calculation(built):
    _, _, _, rep = built
    assert rep["attempts_done"] == rep["attempts_total"] == 180
    for cond, hand in HAND.items():
        c = rep["conditions"][cond]
        assert c["shares"]["correct"] == pytest.approx(hand["correct"])  # доля верных
        assert c["shares"]["wrong_silent"] == pytest.approx(hand["silent"])  # неверно молча
        lo, hi = c["correct_ci_by_tasks"]  # интервал по числу заданий (20), а не попыток (60)
        assert (round(lo, 4), round(hi, 4)) == pytest.approx(hand["ci"], abs=1e-4)
        assert c["counts"] == {**sample.TARGET[cond]}
    d = rep["conditions"]["auto"]["decision_hint"]
    assert d["verdict"] == "conditional" and d["near_boundary"]  # 63,3 % верно и 8,3 % молча


def test_sample_money_and_cache_are_plausible(built):
    _, _, _, rep = built
    for c in rep["conditions"].values():
        assert 0.1 < float(c["money_per_attempt"]) < 0.3 and 0.6 < c["cache_share"] < 0.82
        assert c["extra_warning_share"] > 0  # у части верных есть напрасное предупреждение


def test_owner_sample_is_unmistakably_an_example(tmp_path):
    path, rep = sample.build_files(tmp_path)
    md = path.read_text(encoding="utf-8")
    assert md.startswith("# ПРИМЕР, ЧИСЛА ВЫДУМАНЫ")
    lines = md.splitlines()
    tables = [i for i, ln in enumerate(lines) if ln.startswith("|---") and lines[i - 1].startswith("|")]
    assert len(tables) == 4
    for i in tables:
        header, before = lines[i - 1], "\n".join(lines[max(0, i - 4):i - 1])
        assert "ПРИМЕР" in header.split("|")[1]  # слово в заголовке первого столбца каждой таблицы
        assert "ПРИМЕР, ЧИСЛА ВЫДУМАНЫ" in before  # и крупная подпись прямо над таблицей
    assert "Не используйте его для решения" in md
    assert len(md.splitlines()) < 90  # одна страница
    html = (tmp_path / "owner_report_EXAMPLE.html").read_text(encoding="utf-8")
    assert "ПРИМЕР, ЧИСЛА ВЫДУМАНЫ" in html and "rotate(-20deg)" in html
    # в файле пять ошибок и три условия
    assert len(re.findall(r"^\| [1-5]\. ", md, re.M)) == 5


def test_top_errors_are_silent_numbers_first(built):
    store, ts, _, _ = built
    errs = sample.top_errors(store, ts)
    assert len(errs) == 5 and errs[0]["silent_n"] >= errs[-1]["silent_n"] >= 0
    assert all(e["why"] for e in errs)
