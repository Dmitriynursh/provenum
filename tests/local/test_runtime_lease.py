"""Копия Python для процесса расчётов: пока ею пользуются, её никто не меняет и не убирает; новая копия появляется целиком; русские буквы в пути ни при чём."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from analyst.contracts import Author, ErrorCode, Limits, Query
from analyst.local import runtime as rt
from analyst.local.executor import LocalExecutor
from analyst.local.runtime import Worker, WorkerError

pytestmark = pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def cache(tmp_path_factory):
    """Своя общая папка копий с русскими буквами и пробелом в пути: собирается один раз на модуль."""
    mp = pytest.MonkeyPatch()
    d = tmp_path_factory.mktemp("кэш копий python")
    mp.setenv("PROVENUM_RUNTIME_CACHE", str(d))
    yield d
    mp.undo()


def test_four_processes_with_an_empty_shared_cache_build_one_copy_and_all_run(cache, tmp_path):
    code = ("import sys; sys.path.insert(0, 'src'); from pathlib import Path; from analyst.local.runtime import ensure_runtime; "
            "r = ensure_runtime(Path(sys.argv[1])); print(r.root); r.release()")
    procs = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path / f"d{i}")], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(4)]
    outs = [p.communicate(timeout=600) for p in procs]
    assert [p.returncode for p in procs] == [0] * 4, [o[1][-300:] for o in outs]
    assert len({o[0].strip() for o in outs}) == 1  # одна копия на всех
    dirs = [p.name for p in cache.iterdir() if p.is_dir()]
    assert len(dirs) == 1 and not [d for d in dirs if d.endswith(".building")]


def test_a_copy_in_use_cannot_be_renamed_rebuilt_or_pruned_and_keeps_working(cache, tmp_path):
    async def go():
        w = Worker(tmp_path / "data", tmp_path / "tables", require_full=True)
        await w.start()
        try:
            dest = w._leases[0].root  # noqa: SLF001
            assert (dest / ".lease").is_dir()
            # другой процесс хочет пересобрать (код другой, копия повреждена): отказ, чужую не трогает
            with pytest.raises(WorkerError) as e:
                await asyncio.to_thread(rt.ensure_runtime, tmp_path / "other", rebuild=True)
            assert e.value.code == "runtime_busy"
            assert rt._retire(dest) is False  # noqa: SLF001 - переименовать занятую нельзя
            (dest / ".used").write_text("0")  # «давно не использовалась»: уборка всё равно не тронет занятую
            await asyncio.to_thread(rt._prune, cache, cache / "другой-ключ", 0.0)  # noqa: SLF001
            assert dest.is_dir() and (dest / "python" / "python.exe").is_file()
            assert (await w.call("hello", timeout=30))["duckdb"]  # процесс работает по этой копии
        finally:
            await w.stop()
        assert w._leases == []  # noqa: SLF001
    asyncio.run(go())


def test_old_unused_copies_are_pruned_but_fresh_ones_of_other_branches_stay(cache, tmp_path):
    root = cache
    fresh, old = root / "fresh-other-branch", root / "old-unused"
    for d, used in ((fresh, time.time()), (old, time.time() - 5 * 86400)):
        d.mkdir()
        (d / "x").write_text("x")
        (d / ".used").write_text(str(used))
    rt._prune(root, root / "keep-key")  # noqa: SLF001
    assert fresh.is_dir() and not old.exists()  # ветки с разным кодом не гоняют копии друг друга
    rt._retire(fresh)  # noqa: SLF001


def test_fingerprint_ignores_the_lease_and_the_copy_stays_ready(cache, tmp_path):
    r = rt.ensure_runtime(tmp_path / "x")
    try:
        assert (r.root / ".lease").is_dir() and rt._is_ready(r.root)  # noqa: SLF001
    finally:
        r.release()
    r2 = rt.ensure_runtime(tmp_path / "y")
    assert r2.root == r.root and not r2.built_here
    r2.release()


def test_russian_letters_in_the_path_are_not_the_cause(cache, tmp_path):
    async def go():
        ex = LocalExecutor(tmp_path / "проект с пробелом", tmp_path / "данные программы", require_full=True)
        try:
            r = await ex.run(Query("select 'привет' as слово", "local", Author.AGENT), Limits())
            assert (await ex.read(r.ref))[0]["слово"] == "привет"
        finally:
            await ex.stop()
    assert "кэш" in str(cache)
    asyncio.run(go())


def test_an_import_failure_inside_the_process_gets_a_plain_message_without_module_names():
    ex = LocalExecutor.__new__(LocalExecutor)
    err = ex._map_error(WorkerError("sql", "ModuleNotFoundError: No module named 'secret_internal_module'"), Limits())  # noqa: SLF001
    assert err.code is ErrorCode.INTERNAL and err.retryable
    text = err.message + err.fix
    assert "ModuleNotFoundError" not in text and "secret_internal_module" not in text and "Повторите" in err.fix
    sql = ex._map_error(WorkerError("sql", "BinderException: Binder Error: column x not found"), Limits())  # noqa: SLF001
    assert sql.code is ErrorCode.SQL
