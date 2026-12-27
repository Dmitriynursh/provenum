"""Сборка папки с ядром этапа 0: своя копия Python, пакеты строго по uv.lock без пакетов разработки, наш код.

    uv run python scripts/pack/pack.py --out <папка> [--slim] [--redist]

Что кладётся в <папка>:
    python/     python.exe, python313.dll, DLL и стандартная библиотека из установленного Python (его не меняем);
                python._pth: пути только внутри папки, переменные среды и реестр Python не читаются
    site/       пакеты из замыкания зависимостей `analyst` по uv.lock (без dev-группы), файлы по RECORD
    app/        src/analyst целиком (prompts, prices.toml внутри пакета)
    analyst.cmd запуск: analyst.cmd --help

--slim    убрать то, что не нужно во время работы (тесты и заголовки пакетов, *.pyi, *.lib, документацию)
--redist  положить рядом с python.exe библиотеки Visual C++ (msvcp140*.dll и др.), если на чистом компьютере их может не быть
После сборки проверяется список обязательных файлов (scripts/pack/required.py): шаблоны, каталог текстов, код процесса расчётов, пакеты; нет файла — сборка останавливается.
Скрипт ничего не ставит, в сеть не ходит и установленный Python не меняет: только читает.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from required import missing as missing_files  # noqa: E402
SITE_SRC = ROOT / ".venv" / "Lib" / "site-packages"

LIB_IGNORE = shutil.ignore_patterns(
    "site-packages", "test", "tests", "idlelib", "turtledemo", "__pycache__", "ensurepip", "tkinter", "pydoc_data", "lib2to3", "*.pyc"
)
DLL_SKIP = {"_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "winsound.pyd", "py.ico", "pyc.ico", "pyd.ico", "python_lib.cat"}
SLIM_PATTERNS = [
    r"(^|/)tests?/",
    r"\.pyi$",
    r"\.pxd$",
    r"\.pyx$",
    r"\.lib$",
    r"\.h$",
    r"\.hpp$",
    r"^pyarrow/include/",
    r"^pyarrow/src/",
    r"-stubs/",
    r"^adbc_driver_duckdb/",
    r"\.md$|\.rst$",
]
MARKER_ENV = {
    "sys_platform": "win32", "platform_system": "Windows", "os_name": "nt", "implementation_name": "cpython",
    "platform_python_implementation": "CPython", "python_full_version": "3.13.15", "python_version": "3.13",
}


def base_python() -> Path:
    cfg = (ROOT / ".venv" / "pyvenv.cfg").read_text(encoding="utf8")
    return Path([ln.split("=", 1)[1].strip() for ln in cfg.splitlines() if ln.startswith("home")][0])


def norm(n: str) -> str:
    return re.sub(r"[-_.]+", "-", n).lower()


NOT_SHIPPED = {"certifi"}  # MPL-2.0: в программе вместо него заглушка analyst.models.nocertifi


def closure() -> dict[str, str]:
    """Пакеты (имя -> версия) из uv.lock: зависимости analyst без dev-группы, с учётом маркеров для Windows."""
    from packaging.markers import Marker

    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf8"))
    pk = {norm(p["name"]): p for p in lock["package"]}
    out: dict[str, str] = {}
    todo = [norm(d["name"]) for d in pk["analyst"]["dependencies"]]
    while todo:
        n = todo.pop()
        if n in out or n in NOT_SHIPPED:
            continue
        out[n] = pk[n]["version"]
        for d in pk[n].get("dependencies", []):
            m = d.get("marker")
            if m and not Marker(m).evaluate(MARKER_ENV):
                continue
            todo.append(norm(d["name"]))
    return out


def dist_info(name: str, version: str) -> Path:
    for p in SITE_SRC.glob("*.dist-info"):
        stem = p.name[: -len(".dist-info")]
        pn, _, pv = stem.rpartition("-")
        if norm(pn) == name:
            if pv != version:
                raise SystemExit(f"{name}: в .venv {pv}, в uv.lock {version}: окружение не по замку")
            return p
    raise SystemExit(f"{name}: нет в .venv")


def copy_python(out: Path) -> None:
    base = base_python()
    py = out / "python"
    py.mkdir(parents=True)
    for f in ("python.exe", "python3.dll", "python313.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        if (base / f).exists():
            shutil.copy2(base / f, py / f)
    (py / "DLLs").mkdir()
    for f in (base / "DLLs").iterdir():
        if f.is_file() and f.name not in DLL_SKIP and not f.name.startswith("_test"):
            shutil.copy2(f, py / "DLLs" / f.name)
    shutil.copytree(base / "Lib", py / "Lib", ignore=LIB_IGNORE)
    (py / "python._pth").write_text("Lib\nDLLs\n..\\site\n..\\app\n", encoding="utf8")


def copy_site(out: Path, pkgs: dict[str, str], slim: bool) -> dict[str, int]:
    site = out / "site"
    site.mkdir()
    sizes: dict[str, int] = {}
    for name, ver in sorted(pkgs.items()):
        di = dist_info(name, ver)
        total = 0
        with (di / "RECORD").open(encoding="utf8", newline="") as f:
            for row in csv.reader(f):
                rel = row[0]
                if ".." in rel.split("/") or rel.endswith(".pyc") or "__pycache__" in rel or rel.endswith("RECORD"):
                    continue
                if slim and not rel.startswith(di.name) and any(re.search(p, rel) for p in SLIM_PATTERNS):
                    continue
                src = SITE_SRC / rel
                if not src.is_file():
                    continue
                dst = site / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                total += src.stat().st_size
        sizes[f"{name} {ver}"] = total
    return sizes


def copy_app(out: Path) -> None:
    shutil.copytree(ROOT / "src" / "analyst", out / "app" / "analyst", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


REDIST = ["msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll", "msvcp140_codecvt_ids.dll", "concrt140.dll", "vcomp140.dll"]


def copy_redist(out: Path) -> list[str]:
    got = []
    sysdir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    for n in REDIST:
        if (sysdir / n).exists():
            shutil.copy2(sysdir / n, out / "python" / n)
            got.append(n)
    return got


def dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--slim", action="store_true")
    ap.add_argument("--redist", action="store_true")
    ap.add_argument("--no-pyc", action="store_true")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} не пуста")
    out.mkdir(parents=True, exist_ok=True)
    pkgs = closure()
    copy_python(out)
    sizes = copy_site(out, pkgs, a.slim)
    copy_app(out)
    redist = copy_redist(out) if a.redist else []
    (out / "analyst.cmd").write_text('@echo off\r\n"%~dp0python\\python.exe" -m analyst %*\r\n', encoding="utf8")
    if not a.no_pyc:  # заранее собранный байт-код: холодный запуск быстрее, папка только для чтения не мешает
        subprocess.run([str(out / "python" / "python.exe"), "-m", "compileall", "-q", "-j", "0", str(out / "python" / "Lib"), str(out / "site"), str(out / "app")], check=True, cwd=out)
    lost = missing_files(out, bytecode=not a.no_pyc, packages=sorted(pkgs))
    if lost:  # без этих файлов программа не запустится или потеряет возможность: сборку не отдаём
        raise SystemExit("в сборке нет обязательного:\n  " + "\n  ".join(lost))
    manifest = {
        "packages": pkgs,
        "redist": redist,
        "slim": a.slim,
        "bytes": {
            "всего": dir_size(out),
            "python/ (exe+dll)": sum(f.stat().st_size for f in (out / "python").iterdir() if f.is_file()),
            "python/DLLs": dir_size(out / "python" / "DLLs"),
            "python/Lib": dir_size(out / "python" / "Lib"),
            "site/": dir_size(out / "site"),
            "app/": dir_size(out / "app"),
        },
        "site_by_package_source_bytes": sizes,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf8")
    print(json.dumps(manifest["bytes"], ensure_ascii=False))


if __name__ == "__main__":
    main()
