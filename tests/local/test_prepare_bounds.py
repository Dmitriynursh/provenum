"""Подготовка процесса расчётов: общий предел с отказом вместо тишины, продолжение сборки после таймаута проверки, ход подготовки, очередь."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time

import pytest

from analyst.contracts import AnalystError, Author, ErrorCode, Limits, Query
from analyst.local import runtime as rt
from analyst.local.executor import LocalExecutor
from analyst.local.runtime import Worker, WorkerError

pytestmark = pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")


def test_child_processes_of_the_build_do_not_inherit_the_service_input():
    """Причина тишины в службе: проверка копии наследовала ввод службы (канал протокола) и не возвращалась. Теперь ввод дочернему закрыт."""
    r = rt._run_quiet([sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"], 30)
    assert r.stdout.decode().strip() == "''"


def test_slow_preparation_ends_with_a_refusal_not_silence(tmp_path, monkeypatch, data_dir):
    def slow(*a, **k):
        time.sleep(30)

    monkeypatch.setattr(rt, "ensure_runtime", slow)

    async def go():
        w = Worker(tmp_path / "data", tmp_path / "tables", require_full=True, prepare_seconds=3)
        t = time.monotonic()
        with pytest.raises(WorkerError) as e:
            await w.start()
        assert e.value.code == "runtime_timeout" and time.monotonic() - t < 8
        assert "этапы" in e.value.message
        assert not list((tmp_path / "data" / "sessions").glob("*"))  # рабочая папка убрана
        ex = LocalExecutor(tmp_path / "proj", tmp_path / "data2", require_full=True, prepare_seconds=3)
        with pytest.raises(AnalystError) as e2:
            await ex.start()
        assert e2.value.code is ErrorCode.TIMEOUT and e2.value.detail == "local_prepare_timeout" and e2.value.retryable

    asyncio.run(go())


def test_release_removes_result_from_memory_and_disk(tmp_path, data_dir):
    async def go():
        ex = LocalExecutor(tmp_path / "proj", data_dir, require_full=True)
        try:
            r = await ex.run(Query("select 1 x", "local", Author.AGENT), Limits())
            assert r.path.is_file() and ex.result(r.ref) is not None
            ex.release(r.ref)
            assert not r.path.exists() and ex.result(r.ref) is None
            ex.release(r.ref)  # повторно и по неизвестной ссылке: не ошибка
            ex.release("r-9999")
            ex.release("../x")
            with pytest.raises(AnalystError):
                await ex.read(r.ref)
        finally:
            await ex.stop()

    asyncio.run(go())


def test_process_that_never_answers_is_cut_off_and_killed(tmp_path, monkeypatch):
    holder = {}

    def silent(self, runtime, stderr):
        self._popen = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self._proc = self._popen
        holder["p"] = self._popen

    monkeypatch.setattr(Worker, "_spawn_sandboxed", silent)

    async def go():
        w = Worker(tmp_path / "data", tmp_path / "tables", require_full=True, prepare_seconds=5)
        t = time.monotonic()
        with pytest.raises(WorkerError) as e:
            await w.start()
        assert e.value.code == "runtime_timeout" and time.monotonic() - t < 12
        assert holder["p"].poll() is not None  # процесс снят, а не брошен

    asyncio.run(go())


def test_build_keeps_the_copy_when_the_first_check_is_slow_and_reports_progress(tmp_path, monkeypatch):
    monkeypatch.setenv("PROVENUM_RUNTIME_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(rt, "VERIFY_SECONDS", 0.001)  # первая проверка «не успевает»
    events: list[tuple[str, str]] = []

    async def go():
        w = Worker(tmp_path / "data", tmp_path / "tables", require_full=True, prepare_seconds=120, on_progress=lambda s, t: events.append((s, t)))
        with pytest.raises(WorkerError) as e:
            await w.start()
        assert e.value.code == "runtime_timeout"
        building = [p for p in (tmp_path / "cache").iterdir() if p.name.endswith(".building")]
        assert building and (building[0] / ".copied").exists() and (building[0] / ".compiled").exists()  # собранное сохранено
        monkeypatch.setattr(rt, "VERIFY_SECONDS", 150)
        events.clear()
        w2 = Worker(tmp_path / "data", tmp_path / "tables", require_full=True, prepare_seconds=120, on_progress=lambda s, t: events.append((s, t)))
        await w2.start()
        try:
            stages = [s for s, _ in events]
            assert "runtime_copy" not in stages and "runtime_compile" not in stages  # продолжили с проверки, не копировали заново
            assert "runtime_check" in stages and stages[-3:] == ["spawn", "hello", "setup"]
            assert all(t for _, t in events)
            assert "copy" not in w2.timings and w2.timings["check"] >= 0
        finally:
            await w2.stop()

    asyncio.run(go())
    assert not [p for p in (tmp_path / "cache").iterdir() if p.name.endswith(".building")]


def test_cold_build_reports_every_stage(tmp_path, monkeypatch):
    monkeypatch.setenv("PROVENUM_RUNTIME_CACHE", str(tmp_path / "cache2"))
    events: list[str] = []

    async def go():
        w = Worker(tmp_path / "data", tmp_path / "tables", require_full=True, on_progress=lambda s, t: events.append(s))
        await w.start()
        await w.stop()
        return w.timings

    t = asyncio.run(go())
    assert [e for e in events if e.startswith("runtime_")] == ["runtime_copy", "runtime_compile", "runtime_check", "runtime_grant"]
    assert {"copy", "compile", "check", "grant", "spawn", "hello", "setup", "total"} <= set(t)


def test_queue_to_one_process_is_bounded_by_the_callers_limit(tmp_path, data_dir):
    async def go():
        ex = LocalExecutor(tmp_path / "proj", data_dir, require_full=True)
        try:
            await ex.start()
            first = asyncio.create_task(ex.run(Query("select count(*) from range(100000000000000)", "local", Author.AGENT), Limits(seconds=60)))
            for _ in range(100):  # ждём, пока первый запрос действительно занял процесс
                if ex._current is not None:  # noqa: SLF001
                    break
                await asyncio.sleep(0.1)
            await asyncio.sleep(0.5)
            t = time.monotonic()
            with pytest.raises(AnalystError) as e:
                await ex.run(Query("select 1 x", "local", Author.AGENT), Limits(seconds=2))
            assert e.value.code is ErrorCode.TIMEOUT and time.monotonic() - t < 6  # очередь входит в предел, ждать вечно нельзя
            await ex.cancel()
            with pytest.raises(AnalystError):
                await first
        finally:
            await ex.stop()

    asyncio.run(go())
