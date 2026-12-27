"""Тесты местных расчётов. Нужна Windows; первая сборка рабочей копии Python занимает около 20 секунд (кэш в папке данных)."""
from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="AppContainer только в Windows")


@pytest.fixture(scope="session")
def data_dir():
    d = Path(tempfile.gettempdir()) / "provenum_test_data"  # общий кэш рабочей копии между запусками
    d.mkdir(exist_ok=True)
    return d


@pytest.fixture(scope="session")
def event_loop_policy():
    return asyncio.WindowsSelectorEventLoopPolicy() if sys.platform == "win32" else asyncio.DefaultEventLoopPolicy()


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    yield p
    shutil.rmtree(p, ignore_errors=True)


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: долгий тест (сборка папки ядра)")


@pytest.fixture(scope="session", autouse=True)
def warm_runtime(data_dir):
    """Копия Python для процесса расчётов собирается до первого теста (без предела): в тестах с короткими пределами время сборки не должно съедать отведённое."""
    if sys.platform == "win32":
        from analyst.local.runtime import ensure_runtime

        ensure_runtime(data_dir)
