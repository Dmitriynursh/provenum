"""Список обязательного в собранной папке ядра: отсутствие любого файла останавливает сборку (scripts/pack/required.py)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "pack"))
import required  # noqa: E402


def fake_core(root: Path) -> Path:
    for f in required.APP_FILES:
        p = root / "app" / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
        for n in (p.stem,):
            pc = p.parent / "__pycache__"
            pc.mkdir(exist_ok=True)
            (pc / f"{n}.cpython-313.pyc").write_bytes(b"x")
    for f in required.PYTHON_FILES:
        p = root / "python" / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    for d in required.SITE_DIRS:
        (root / "site" / d).mkdir(parents=True, exist_ok=True)
    return root


def test_complete_core_has_nothing_missing(tmp_path):
    assert required.missing(fake_core(tmp_path), bytecode=True) == []


def test_every_listed_file_is_required_and_templates_are_in_the_list(tmp_path):
    core = fake_core(tmp_path)
    assert "analyst/service/templates/report.html" in required.APP_FILES and "analyst/service/templates/report.css" in required.APP_FILES
    assert "analyst/text/ru.py" in required.APP_FILES and "analyst/local/worker/readers.py" in required.APP_FILES
    for f in ("analyst/service/templates/report.html", "analyst/text/en.py", "analyst/models/prices.toml"):
        (core / "app" / f).unlink()
    lost = required.missing(core, bytecode=False)
    assert set(lost) == {"app/analyst/service/templates/report.html", "app/analyst/text/en.py", "app/analyst/models/prices.toml"}


def test_missing_package_and_bytecode_are_reported(tmp_path):
    core = fake_core(tmp_path)
    (core / "site" / "duckdb").rmdir()
    assert required.missing(core, bytecode=False) == ["site/duckdb"]
    assert any("openpyxl" in m for m in required.missing(core, bytecode=False, packages=["openpyxl", "et-xmlfile"]))
    for pyc in (core / "app" / "analyst" / "text" / "__pycache__").glob("ru.*.pyc"):
        pyc.unlink()
    assert any("analyst/text/ru.py без байт-кода" in m for m in required.missing(core, bytecode=True))


def test_real_source_tree_has_every_required_app_file():
    src = Path(__file__).resolve().parents[2] / "src"
    assert [f for f in required.APP_FILES if not (src / f).is_file()] == []
