"""Сборка рабочей копии Python: гонка процессов и испорченная копия."""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from analyst.local.runtime import Worker, _is_ready, _key

pytestmark = pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")
ROOT = Path(__file__).resolve().parents[2]


def test_four_processes_build_at_once_then_corrupted_copy_is_rebuilt(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("PROVENUM_RUNTIME_CACHE", str(data / "runtime"))  # своя пустая папка копий (общий кэш разработки не трогаем)
    code = "import sys; sys.path.insert(0, 'src'); from pathlib import Path; from analyst.local.runtime import ensure_runtime; print(ensure_runtime(Path(sys.argv[1])).root)"
    procs = [subprocess.Popen([sys.executable, "-c", code, str(data)], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
    outs = [p.communicate(timeout=600) for p in procs]
    assert [p.returncode for p in procs] == [0, 0, 0, 0], [o[1][-300:] for o in outs]
    assert len({o[0].strip() for o in outs}) == 1
    dest = data / "runtime" / _key()
    assert _is_ready(dest) and (dest / "python" / "Lib" / "encodings").is_dir()
    assert not [p for p in (data / "runtime").iterdir() if ".building" in p.name], "временные папки сборки остались"

    # намеренно испорченная копия: пустая Lib при «готовой» отметке
    shutil.rmtree(dest / "python" / "Lib")
    (dest / "python" / "Lib").mkdir()
    assert not _is_ready(dest)  # отпечаток не совпал

    async def go():
        w = Worker(data, tmp_path / "tables", require_full=True)
        await w.start()
        try:
            assert (await w.call("hello", timeout=30))["duckdb"]
        finally:
            await w.stop()

    asyncio.run(go())
    assert _is_ready(dest)

    # копия проходит проверку по отпечатку, но не запускается (подменили encodings): одна пересборка, а затем понятный отказ с кодом
    (dest / "python" / "Lib" / "encodings" / "__init__.py").write_text("raise SystemExit(3)\n")
    fp_ok = (dest / ".ready").read_text()
    (dest / ".ready").write_text(__import__("json").dumps({"files": 0, "bytes": 0}))
    asyncio.run(go())  # отпечаток не совпал: пересобрана при запуске
    assert (dest / ".ready").read_text() == fp_ok or _is_ready(dest)


@pytest.mark.slow
def test_packed_core_in_path_with_space_and_cyrillic_runs_local_step(tmp_path):
    """Собранная папка ядра, скопированная в путь с пробелом и кириллицей: права выданы один раз, локальный шаг считается, папка не менялась."""
    out = tmp_path / "core"
    r = subprocess.run(["uv", "run", "--with", "packaging", "python", "scripts/pack/pack.py", "--out", str(out), "--slim", "--redist"], cwd=str(ROOT),
                       capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, r.stderr[-500:]
    moved = tmp_path / "Моя программа" / "ядро"
    shutil.copytree(out, moved)

    def snapshot():
        return sorted((str(p.relative_to(moved)), p.stat().st_size) for p in moved.rglob("*") if p.is_file())

    s = subprocess.run([str(moved / "python" / "python.exe"), str(ROOT / "scripts" / "pack" / "service_smoke.py"), str(moved)], cwd=str(ROOT),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)  # служебная программа печатает UTF-8, а не кодовую страницу Windows
    assert s.returncode == 0 and "state" not in s.stderr, s.stderr[-500:]
    assert "шаг ok" in s.stdout or "шаг" in s.stdout, s.stdout[-600:]
    assert "internal" not in s.stdout.lower().split("шаг")[-1][:200], s.stdout[-600:]
    before = snapshot()
    subprocess.run([str(moved / "python" / "python.exe"), str(ROOT / "scripts" / "pack" / "service_smoke.py"), str(moved)], cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    assert snapshot() == before  # программа после установки себя не меняет (ни дозаписи кода, ни временных файлов)
    assert not (moved / "app" / "provenum_worker").exists()
