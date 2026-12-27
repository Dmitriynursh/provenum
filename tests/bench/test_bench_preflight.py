"""Сбой стенда в отчёте, причины «строки», осмотр перед живым прогоном."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from analyst.contracts import KnowledgeMode
from bench import preflight, report as report_mod
from bench.cli import main as cli_main
from bench.config import OPEN_SET, load_server_info
from bench.journal_stats import reason_kind, summarize_journal
from bench.runner import RunConfig, RunStore, run_bench
from bench.stub import Behavior, StubAgent, cycle
from bench.taskset import load_taskset

TS = load_taskset(OPEN_SET)


def _write(path, events):
    path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n", encoding="utf-8")


def test_reason_tags_map_to_plain_kinds():
    assert reason_kind("[form] нет группировки") == "форма"
    assert reason_kind("[size] строк много") == "размер"
    assert reason_kind("[parse] не разобран") == "разбор запроса"
    assert reason_kind("[check/connection] нет связи") == "сбой связи с базой"
    assert reason_kind("[check/timeout] время") == "сбой: время проверки"
    assert reason_kind("что-то без тега") == "другое" and reason_kind("") == "другое"


def test_journal_summary_counts_shapes_reasons_and_failed_probes(tmp_path):
    p = tmp_path / "j.jsonl"
    _write(p, [
        {"kind": "model.sent"},
        {"kind": "check", "shape": "aggregate", "findings": [{"id": "Ч-02", "evidence": {}}]},
        {"kind": "check", "shape": "rows", "shape_reason": "[form] x", "findings": []},
        {"kind": "check", "shape": "rows", "shape_reason": "[check/timeout] y",
         "findings": [{"id": "Ч-02", "evidence": {"probe_failed": ["timeout", "sql"]}}]},
    ])
    s = summarize_journal(p)
    assert (s["results"], s["aggregate"], s["rows"]) == (3, 1, 2)
    assert s["row_reasons"] == {"форма": 1, "сбой: время проверки": 1}
    assert s["probe_failed"] == {"timeout": 1, "sql": 1} and s["probes_failed_total"] == 2 and s["stand_failure"]
    assert summarize_journal(tmp_path / "нет.jsonl") is None and summarize_journal(None) is None
    clean = tmp_path / "c.jsonl"
    _write(clean, [{"kind": "check", "shape": "rows", "shape_reason": "[form] z", "findings": []}])
    assert summarize_journal(clean)["stand_failure"] is False  # строки по форме — не сбой стенда


def _run_with_failures(tmp_path, n_fail):
    """Первые n_fail попыток — со сорванной проверкой; остальные чистые."""
    count = {"i": 0}

    def journal(t, c, n, beh):
        count["i"] += 1
        bad = count["i"] <= n_fail
        ev = {"kind": "check", "shape": "aggregate", "findings": []}
        if bad:
            ev = {"kind": "check", "shape": "rows", "shape_reason": "[check/connection] нет связи",
                  "findings": [{"id": "Ч-02", "evidence": {"probe_failed": ["connection"]}}]}
        return [ev]

    agent = StubAgent(TS, cycle, journal=journal, journal_dir=tmp_path / "j")
    store = RunStore(tmp_path / "run")
    asyncio.run(run_bench(TS, agent, store, RunConfig(run_id="x", agent_label="stub")))
    return store


def test_stand_failure_marks_the_attempt_but_keeps_outcome_and_count(tmp_path):
    store = _run_with_failures(tmp_path, 12)  # 12 из 180 = 6,7 %
    attempts = store.load_attempts()
    assert len(attempts) == 180 and sum(a["stand_failure"] for a in attempts) == 12
    clean_store = RunStore(tmp_path / "clean")
    asyncio.run(run_bench(TS, StubAgent(TS, cycle), clean_store, RunConfig(run_id="y", agent_label="stub")))
    # исходы те же, что без сбоев: пометка ничего не меняет
    assert [a["outcome"] for a in attempts] == [a["outcome"] for a in clean_store.load_attempts()]
    rep = report_mod.build(store, audience="team")
    assert rep["stand_failure_share"] == pytest.approx(12 / 180)
    auto = rep["conditions"]["auto"]
    # доля верных без сбойных попыток считается руками: верные среди чистых / чистые
    rows = [a for a in attempts if a["condition"] == "auto"]
    clean = [a for a in rows if not a["stand_failure"]]
    assert auto["correct_share_without_stand"] == pytest.approx(sum(a["outcome"] == "correct" for a in clean) / len(clean))
    assert auto["attempts"] == 60 and auto["counts"]["correct"] == sum(a["outcome"] == "correct" for a in rows)
    text = report_mod.render(rep)
    assert text.splitlines()[0].startswith("**ПОВТОРИТЬ ПРОГОН") and rep["notes"][0].startswith("Сбой стенда")
    assert "верно без таких попыток" in text and "проверок сорвалось" in text


def test_two_percent_or_less_does_not_demand_a_repeat(tmp_path):
    store = _run_with_failures(tmp_path, 3)  # 1,7 %
    rep = report_mod.build(store, audience="team")
    assert rep["stand_failure_share"] <= 0.02
    assert not report_mod.render(rep).startswith("**ПОВТОРИТЬ")
    store0 = _run_with_failures(tmp_path / "z", 0)
    assert report_mod.build(store0, audience="team")["stand_failure_share"] == 0


def test_reasons_table_for_a_closed_set_contains_no_task_names(tmp_path):
    closed = replace(TS, closed=True)
    agent = StubAgent(closed, cycle, journal=lambda t, c, n, b: [{"kind": "check", "shape": "rows", "shape_reason": "[form] x", "findings": []}],
                      journal_dir=tmp_path / "j")
    store = RunStore(tmp_path / "run")
    asyncio.run(run_bench(closed, agent, store, RunConfig(run_id="x", agent_label="stub")))
    team = report_mod.build(store, audience="team")
    text = json.dumps(team, ensure_ascii=False) + report_mod.render(team)
    assert "Q-0" not in text and "tasks_table" not in team
    assert team["conditions"]["auto"]["rows_reasons"] == {"форма": team["conditions"]["auto"]["results_rows"]}  # причины в сводке есть


# --- осмотр перед живым прогоном ---------------------------------------------------------------------------------

def test_each_item_says_no_when_it_must(tmp_path):
    assert not preflight.price_item("anthropic", "модели-нет-такой").ok
    assert preflight.price_item("anthropic", "claude-sonnet-5-5").ok
    assert not preflight.key_item("ключ-которого-точно-нет-xyz").ok
    assert preflight.key_item(None).ok  # свой сервер без ключа
    assert not preflight.disk_item(tmp_path, 10**9).ok and preflight.disk_item(tmp_path, 0.001).ok
    detail = preflight.key_item("ключ-которого-точно-нет-xyz").detail
    assert detail == "нет"  # ни имени ключа, ни значения в ответе


def test_knowledge_item_requires_prepared_matching_fingerprints(tmp_path):
    ts = replace(TS, projects=tmp_path / "nothing")
    assert not preflight.knowledge_item(ts, {"auto"}).ok
    assert preflight.knowledge_item(ts, {"none"}).ok  # без знаний готовить нечего
    for src in ts.sources():
        d = tmp_path / "nothing" / src / "knowledge"
        (d / "auto").mkdir(parents=True)
        (d / "auto" / "public.t.json").write_text(json.dumps({"facts": []}), encoding="utf-8")
    assert not preflight.knowledge_item(ts, {"auto"}).ok  # нет prepare.json
    from bench.prepare import fingerprints

    prep = {"sources": {s: {"auto_fingerprint": fingerprints(tmp_path / "nothing" / s)["auto"],
                            "confirmed_fingerprint": fingerprints(tmp_path / "nothing" / s)["confirmed"]} for s in ts.sources()}}
    (tmp_path / "nothing" / "prepare.json").write_text(json.dumps(prep), encoding="utf-8")
    assert preflight.knowledge_item(ts, {"auto", "confirmed"}).ok
    (tmp_path / "nothing" / ts.sources()[0] / "knowledge" / "auto" / "public.t.json").write_text(json.dumps({"facts": [1]}), encoding="utf-8")
    bad = preflight.knowledge_item(ts, {"auto"})
    assert not bad.ok and "менялись" in bad.detail


def test_render_and_exit_code(tmp_path, capsys):
    items = [preflight.Item("а", True, "ок"), preflight.Item("б", False, "нет")]
    out = preflight.render(items)
    assert "[да ] а" in out and "[НЕТ] б" in out and "не начинается" in out
    assert "можно начинать" in preflight.render(items[:1])


def test_check_live_and_live_run_refuse_without_a_key(monkeypatch, tmp_path, capsys):
    if load_server_info() is None:
        pytest.skip("нет .local/pg.json")
    rc = cli_main(["check", "--live", "--conditions", "none", "--key-name", "ключ-которого-точно-нет-xyz"])
    out = capsys.readouterr().out
    assert rc == 1 and "[НЕТ] ключ есть" in out and "живой прогон не начинается" in out
    for ok_line in ("сервер отвечает", "свободных подключений", "цена для модели есть", "место на диске"):
        assert ok_line in out
    monkeypatch.setenv("ANALYST_KEY_NAME", "ключ-которого-точно-нет-xyz")
    runs = tmp_path / "runs"
    rc = cli_main(["--runs-dir", str(runs), "run", "--agent", "analyst.app:make", "--budget", "5", "--price-tier", "2/10",
                   "--conditions", "none", "--run-id", "live"])
    assert rc == 2 and not (runs / "live").exists()  # прогон не начат: ни папки, ни манифеста


def test_factory_declares_whether_it_goes_to_the_network_and_defaults_to_the_full_inspection():
    from analyst.app import make as real_make
    from bench import stub
    from bench.cli import factory_traits

    assert factory_traits(real_make) == (True, True)  # настоящий агент обойти осмотр не может
    assert not hasattr(real_make, "network") and not hasattr(real_make, "stand")
    assert factory_traits(stub.make) == (False, False)
    assert factory_traits(lambda: None) == (True, True)  # без объявления осмотр полный


def test_inspection_skips_key_and_price_only_for_an_agent_without_network(tmp_path):
    if load_server_info() is None:
        pytest.skip("нет .local/pg.json")
    full = preflight.run_preflight(TS, conditions={"none"}, provider="anthropic", model="claude-sonnet-5-5",
                                   key_name="ключ-которого-точно-нет-xyz", disk_path=tmp_path)
    off = preflight.run_preflight(TS, conditions={"none"}, provider="anthropic", model="claude-sonnet-5-5",
                                  key_name="ключ-которого-точно-нет-xyz", disk_path=tmp_path, network=False)
    assert {i.name for i in full} - {i.name for i in off} == {"цена для модели есть", "ключ есть"}
    assert all(i.ok for i in off)  # сервер, подключения, знания, диск: всё остальное осматривается и здесь


def test_agent_without_network_runs_without_key_budget_and_tier(monkeypatch, tmp_path):
    if load_server_info() is None:
        pytest.skip("нет .local/pg.json")
    import sys
    import types

    from bench.stub import make as stub_make

    def recorded(taskset):
        return stub_make(taskset)

    recorded.network = False  # заявляет сама фабрика; осмотр стенда остаётся
    mod = types.ModuleType("fake_recorded_agent")
    mod.make = recorded
    sys.modules["fake_recorded_agent"] = mod
    monkeypatch.setenv("ANALYST_KEY_NAME", "ключ-которого-точно-нет-xyz")
    rc = cli_main(["--runs-dir", str(tmp_path), "run", "--agent", "fake_recorded_agent:make", "--conditions", "none", "--attempts", "1",
                   "--stop-after", "2", "--run-id", "r"])
    assert rc == 0 and (tmp_path / "r" / "attempts.jsonl").exists()
    # а настоящая фабрика без ключа не стартует, как бы ни назывался модуль
    rc = cli_main(["--runs-dir", str(tmp_path), "run", "--agent", "analyst.app:make", "--budget", "5", "--price-tier", "2/10",
                   "--conditions", "none", "--run-id", "real"])
    assert rc == 2 and not (tmp_path / "real").exists()
