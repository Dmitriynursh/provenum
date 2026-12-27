"""Что обязано лежать в собранной папке ядра. Общий список для pack.py (останавливает сборку) и check_core.py (проверяет собранное).

Не только .py: шаблон и стили отчёта, каталог текстов, цены, подсказки модели, код процесса расчётов по файлам, генератор учебных данных.
Сами учебные данные создаются кодом `analyst.local.demo.make_demo` при первом запуске учебного проекта, отдельных файлов данных нет.
"""

from __future__ import annotations

import re
from pathlib import Path

APP_FILES = [
    "analyst/__init__.py", "analyst/__main__.py", "analyst/contracts.py",
    "analyst/service/__main__.py", "analyst/service/demo_svc.py", "analyst/service/file_svc.py", "analyst/service/errors.py",
    "analyst/service/templates/report.html", "analyst/service/templates/report.css",
    "analyst/text/__init__.py", "analyst/text/ru.py", "analyst/text/en.py",
    "analyst/models/prices.toml", "analyst/agent/prompts/describe.md", "analyst/agent/prompts/system.md",
    "analyst/local/__init__.py", "analyst/local/demo.py", "analyst/local/runtime.py", "analyst/local/winsandbox.py", "analyst/local/executor.py",
    "analyst/local/duckguard.py", "analyst/local/files.py",
    "analyst/local/worker/__init__.py", "analyst/local/worker/main.py", "analyst/local/worker/readers.py",
]
PYTHON_FILES = ["python.exe", "python313.dll", "python._pth", "Lib/encodings/__init__.py", "Lib/asyncio/__init__.py", "DLLs/_ctypes.pyd", "DLLs/_ssl.pyd"]
# имя для import -> папка или файл в site/ (проверка, что ключевые пакеты на месте, кроме проверки по замку)
SITE_DIRS = ["duckdb", "pyarrow", "openpyxl", "et_xmlfile", "yaml", "asyncpg", "httpx", "keyring", "sqlglot", "postgast"]


def missing(core: Path, *, bytecode: bool, packages: list[str] | None = None) -> list[str]:
    out: list[str] = []
    out += [f"app/{f}" for f in APP_FILES if not (core / "app" / f).is_file()]
    out += [f"python/{f}" for f in PYTHON_FILES if not (core / "python" / f).exists()]
    out += [f"site/{d}" for d in SITE_DIRS if not (core / "site" / d).exists()]
    have = {re.sub(r"[-_.]+", "-", d.name[: -len(".dist-info")].rpartition("-")[0]).lower() for d in (core / "site").glob("*.dist-info")}
    out += [f"site/{p}-*.dist-info" for p in packages or [] if re.sub(r"[-_.]+", "-", p).lower() not in have]
    if bytecode:
        for f in ("analyst/service/__main__.py", "analyst/local/files.py", "analyst/text/ru.py"):
            d, n = (core / "app" / f).parent, (core / "app" / f).stem
            if not any(d.joinpath("__pycache__").glob(f"{n}.*.pyc")):
                out.append(f"app/{f} без байт-кода (__pycache__)")
    return out
