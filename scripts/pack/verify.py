"""Проверка собранной папки: отдельность от компьютера разработчика, замеры, лицензии.

    uv run python scripts/pack/verify.py --pack <папка из pack.py> --out results.json [--work <временная папка>]

Нужен учебный сервер 127.0.0.1:5540 (для ask и изучения базы) и .local/pg.json основной папки: из него берётся ТОЛЬКО роль reader во
временный файл, который удаляется в конце. Хранилище Windows: проверяется только имя бэкенда, записей не создаётся и не читается.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SMOKE = HERE / "smoke.py"
WIN = Path(os.environ.get("SystemRoot", r"C:\Windows"))
VC_RE = re.compile(r"^(msvcp|vcruntime|concrt|vcomp|vccorlib|mfc)\d", re.I)


def find_pg_json() -> Path:
    for base in [ROOT, *ROOT.parents]:
        p = base / ".local" / "pg.json"
        if p.is_file():
            return p
    raise SystemExit("нет .local/pg.json")


def sh(py: Path, args: list[str], env: dict[str, str], cwd: Path | None, timeout: float = 240) -> dict:
    t0 = time.monotonic()
    try:
        p = subprocess.run([str(py), *args], env=env, cwd=cwd, capture_output=True, timeout=timeout)
        out, err, rc = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace"), p.returncode
    except subprocess.TimeoutExpired:
        out, err, rc = "", "timeout", -1
    except OSError as e:
        out, err, rc = "", f"{type(e).__name__}: {e}", -2
    return {"rc": rc, "out": out.strip(), "err": err.strip()[-600:], "s": round(time.monotonic() - t0, 2)}


def js(r: dict) -> dict:
    try:
        d = json.loads(r["out"].splitlines()[-1])
    except Exception:  # noqa: BLE001
        return {"ok": False, "rc": r["rc"], "err": (r["err"] or r["out"])[-300:]}
    d["ok"] = r["rc"] == 0
    return d


def classify(path: str, pack: Path) -> str:
    p = Path(path).resolve()
    try:
        p.relative_to(pack.resolve())
        return "pack"
    except ValueError:
        pass
    try:
        p.relative_to(WIN)
        return "windows"
    except ValueError:
        return "foreign"


# --- PE: какие DLL просят .pyd и .dll из папки ----------------------------------------------------------------------


def pe_imports(path: Path) -> list[str]:
    d = path.read_bytes()
    if d[:2] != b"MZ":
        return []
    pe = struct.unpack_from("<I", d, 0x3C)[0]
    nsec = struct.unpack_from("<H", d, pe + 6)[0]
    opt_size = struct.unpack_from("<H", d, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", d, opt)[0]
    dd = opt + (112 if magic == 0x20B else 96)
    rva, _ = struct.unpack_from("<II", d, dd + 8)
    if not rva:
        return []
    secs = []
    so = opt + opt_size
    for i in range(nsec):
        vsz, va, rsz, raw = struct.unpack_from("<IIII", d, so + 40 * i + 8)
        secs.append((va, max(vsz, rsz), raw))

    def off(r: int) -> int:
        for va, sz, raw in secs:
            if va <= r < va + sz:
                return r - va + raw
        return -1

    out = []
    o = off(rva)
    while o > 0:
        name_rva = struct.unpack_from("<I", d, o + 12)[0]
        if not name_rva:
            break
        no = off(name_rva)
        out.append(d[no : d.index(b"\0", no)].decode("ascii", "replace").lower())
        o += 20
    return out


def analyze_imports(pack: Path) -> dict:
    inside = {f.name.lower() for f in pack.rglob("*") if f.suffix.lower() in (".dll", ".pyd")}
    ext: dict[str, list[str]] = {}
    for f in pack.rglob("*"):
        if f.suffix.lower() not in (".dll", ".pyd"):
            continue
        for imp in pe_imports(f):
            if imp in inside or imp.startswith(("api-ms-win-", "ext-ms-")):
                continue
            ext.setdefault(imp, []).append(str(f.relative_to(pack)))
    vc, os_ = {}, {}
    for imp, who in sorted(ext.items()):
        (vc if VC_RE.match(imp) else os_)[imp] = {"n": len(who), "example": who[:3], "exists_in_System32_here": (WIN / "System32" / imp).exists()}
    return {"vc_runtime_not_in_pack": vc, "windows_system": os_}


# --- размеры и что можно выбросить -------------------------------------------------------------------------------------

REMOVABLE = {
    "байт-код __pycache__ (пересоздаётся)": r"__pycache__/",
    "тесты пакетов и стандартной библиотеки": r"(^|/)(tests?|test)/",
    "заглушки типов *.pyi и *-stubs": r"\.pyi$|-stubs/",
    "заголовки и исходники pyarrow (include, src, *.pxd, *.pyx, *.h)": r"^site/pyarrow/(include|src)/|\.pxd$|\.pyx$|\.h$|\.hpp$",
    "import-библиотеки *.lib": r"\.lib$",
    "adbc_driver_duckdb (драйвер, не используется)": r"^site/adbc_driver_duckdb/",
    "справка *.md, *.rst": r"\.(md|rst)$",
}


def sizes(pack: Path) -> dict:
    parts = {}
    for name in ("python", "site", "app"):
        parts[name] = sum(f.stat().st_size for f in (pack / name).rglob("*") if f.is_file())
    parts["python/DLLs"] = sum(f.stat().st_size for f in (pack / "python" / "DLLs").rglob("*") if f.is_file())
    parts["python/Lib"] = sum(f.stat().st_size for f in (pack / "python" / "Lib").rglob("*") if f.is_file())
    files = [(f.relative_to(pack).as_posix(), f.stat().st_size) for f in pack.rglob("*") if f.is_file()]
    parts["всего"] = sum(s for _, s in files)
    top: dict[str, int] = {}
    for rel, s in files:
        a = rel.split("/")
        key = "/".join(a[:2]) if a[0] == "site" and len(a) > 2 else (a[0] if len(a) == 1 else "/".join(a[:2]))
        top[key] = top.get(key, 0) + s
    rem = {}
    for label, rx in REMOVABLE.items():
        rem[label] = sum(s for rel, s in files if re.search(rx, rel))
    return {"parts": parts, "top": dict(sorted(top.items(), key=lambda kv: -kv[1])[:25]), "removable": rem, "files": len(files)}


# --- лицензии -------------------------------------------------------------------------------------------------------------


def licenses(pack: Path) -> list[dict]:
    out = []
    for di in sorted((pack / "site").glob("*.dist-info")):
        meta = (di / "METADATA").read_text(encoding="utf8", errors="replace")
        h = meta.split("\n\n", 1)[0]
        g = lambda k: re.findall(rf"^{k}: (.*)$", h, re.M)  # noqa: E731
        lic_files = [str(p.relative_to(di)) for p in di.rglob("*") if p.is_file() and re.search(r"licen|notice|copying|authors", p.name, re.I)]
        out.append({
            "dist": di.name[:-10],
            "license": (g("License-Expression") or g("License") or [""])[0][:120],
            "classifiers": [c for c in g("Classifier") if c.startswith("License ::")],
            "license_files": lic_files,
        })
    return out


def bundled_dlls(pack: Path) -> list[str]:
    res = []
    for sub in ("python/DLLs", "python"):
        for f in (pack / sub).glob("*.dll"):
            res.append(f.relative_to(pack).as_posix())
    for f in (pack / "site").rglob("*.dll"):
        res.append(f.relative_to(pack).as_posix())
    return sorted(set(res))


# --- сценарии --------------------------------------------------------------------------------------------------------------


def base_env(extra: dict | None = None) -> dict[str, str]:
    e = {"SystemRoot": str(WIN), "TEMP": tempfile.gettempdir(), "TMP": tempfile.gettempdir()}
    e.update(extra or {})
    return e


def battery(py: Path, pack: Path, env: dict[str, str], cwd: Path | None, work: Path, tag: str, shared: Path, full: bool = True) -> dict:
    res: dict = {}
    data = work / f"data_{tag}"
    data.mkdir(parents=True, exist_ok=True)
    env = dict(env)
    env["ANALYST_LOCAL"] = str(work / f"own_{tag}")
    env["ANALYST_SHARED_LOCAL"] = str(shared)
    helpr = sh(py, ["-m", "analyst", "--help"], env, cwd)
    res["help"] = {"rc": helpr["rc"], "s": helpr["s"], "first_line": helpr["out"].splitlines()[0] if helpr["out"] else helpr["err"][-200:]}
    if not full:
        return res
    res["guard"] = js(sh(py, [str(SMOKE), "guard"], env, cwd))
    res["parquet"] = js(sh(py, [str(SMOKE), "parquet", str(data)], env, cwd))
    res["keyring"] = js(sh(py, [str(SMOKE), "keyring"], env, cwd))
    res["ask_recorded"] = js(sh(py, [str(SMOKE), "ask"], env, cwd))
    learn = sh(py, ["-m", "analyst.knowledge", "learn", "--project", str(work / f"proj_{tag}"), "--database", "bench_clear",
                    "--pg-json", str(shared / "pg.json"), "--timezone", "Asia/Almaty"], env, cwd)
    res["learn_bench_clear"] = {"rc": learn["rc"], "s": learn["s"], "head": "\n".join(learn["out"].splitlines()[:4]), "err": learn["err"][-250:]}
    mods = js(sh(py, [str(SMOKE), "modules"], env, cwd))
    if mods.get("ok"):
        c: dict[str, list[str]] = {"pack": [], "windows": [], "foreign": []}
        for p in mods["py"] + mods["dlls"]:
            c[classify(p, pack)].append(p)
        res["modules"] = {k: len(v) for k, v in c.items()}
        res["modules_foreign"] = sorted(set(c["foreign"]))
        wins = sorted({Path(p).name.lower() for p in c["windows"]})
        res["windows_dlls_loaded"] = wins
        res["vc_from_windows"] = [w for w in wins if VC_RE.match(w)]
        res["vc_from_pack"] = sorted({Path(p).name.lower() for p in c["pack"] if VC_RE.match(Path(p).name)})
        res["sys_path"] = mods["sys_path"]
        res["openssl"] = mods["ssl_openssl"]
    else:
        res["modules"] = mods
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work")
    ap.add_argument("--skip-scenarios", action="store_true")
    a = ap.parse_args()
    pack = Path(a.pack).resolve()
    work = Path(a.work or tempfile.mkdtemp(prefix="t_pack_work_"))
    work.mkdir(parents=True, exist_ok=True)
    pg = json.loads(find_pg_json().read_text(encoding="utf8"))
    shared = work / "shared"
    shared.mkdir(exist_ok=True)
    (shared / "pg.json").write_text(json.dumps({"host": pg["host"], "port": pg["port"], "reader": pg["reader"]}), encoding="utf8")
    report: dict = {"pack": str(pack), "sizes": sizes(pack), "imports": analyze_imports(pack), "licenses": licenses(pack), "bundled_dlls": bundled_dlls(pack)}
    py = pack / "python" / "python.exe"
    user = os.environ.get("USERNAME", "")
    secret_words = [pg["reader"]["password"], pg["admin"]["password"], pg["writer"]["password"]]
    try:
        # холодный запуск: сразу после сборки, потом тёплые
        runs = [sh(py, ["-m", "analyst", "--help"], base_env(), work)["s"] for _ in range(6)]
        report["cold_start_help_s"] = {"first": runs[0], "warm_median": statistics.median(runs[1:]), "all": runs}
        imp = sh(py, ["-X", "importtime", "-c", "import analyst.cli, analyst.knowledge.learn, duckdb, pyarrow.parquet, asyncpg, httpx, keyring"], base_env(), work)
        lines = [l for l in imp["err"].splitlines()]
        report["import_all_s"] = imp["s"]
        if not a.skip_scenarios:
            sc: dict = {}
            sc["normal"] = battery(py, pack, os.environ.copy(), work, work, "normal", shared)
            sc["empty_PATH"] = battery(py, pack, {**os.environ, "PATH": ""}, work, work, "emptypath", shared)
            sc["clean_env_SystemRoot_TEMP"] = battery(py, pack, base_env(), work, work, "cleanenv", shared)
            sc["poisoned_python_env"] = battery(
                py, pack, base_env({"PYTHONHOME": r"C:\nonexistent", "PYTHONPATH": r"C:\nonexistent", "PYTHONSTARTUP": r"C:\nonexistent\x.py", "PYTHONUSERBASE": r"C:\nonexistent", "PATH": r"C:\nonexistent"}),
                work, work, "poison", shared)
            # совсем пустая среда
            e0 = {}
            h0 = sh(py, ["-m", "analyst", "--help"], e0, work)
            g0 = js(sh(py, [str(SMOKE), "guard"], e0, work))
            sc["env_completely_empty"] = {"help_rc": h0["rc"], "help_err": h0["err"][-200:], "guard_ok": g0.get("ok"), "guard_err": g0.get("err")}
            # другая рабочая папка с «ловушками»: analyst/ и duckdb.py в cwd
            decoy = work / "cwd_decoy"
            (decoy / "analyst").mkdir(parents=True, exist_ok=True)
            (decoy / "analyst" / "__init__.py").write_text("raise RuntimeError('импортирован analyst из рабочей папки')\n")
            (decoy / "duckdb.py").write_text("raise RuntimeError('импортирован duckdb из рабочей папки')\n")
            sc["other_cwd_with_decoys"] = battery(py, pack, base_env(), decoy, work, "cwd", shared)
            # путь с пробелами и кириллицей
            cyr = work / "Папка с пробелами и кириллицей" / "Анализ данных ёЖ"
            cyr.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(pack, cyr)
            cpy = cyr / "python" / "python.exe"
            sc["cyrillic_spaces_path"] = battery(cpy, cyr, base_env(), work, work, "cyr", shared)
            # папка только на чтение
            ro = work / "ro pack"
            shutil.copytree(pack, ro)
            r1 = subprocess.run(["icacls", str(ro), "/deny", f"{user}:(OI)(CI)(WD,AD,DC)", "/Q"], capture_output=True)
            try:
                try:
                    (ro / "probe.txt").write_text("x")
                    writable = True
                    (ro / "probe.txt").unlink()
                except OSError:
                    writable = False
                try:
                    (ro / "python" / "Lib").joinpath("probe.txt").write_text("x")
                    writable_sub = True
                except OSError:
                    writable_sub = False
                sc["read_only_pack"] = {"icacls_rc": r1.returncode, "pack_dir_writable": writable, "subdir_writable": writable_sub,
                                        **battery(ro / "python" / "python.exe", ro, base_env(), work, work, "ro", shared)}
                # без ANALYST_LOCAL: приложение пишет .local рядом с кодом — в папке только на чтение это должно сломаться
                e = base_env({"ANALYST_SHARED_LOCAL": str(shared)})
                sc["read_only_pack"]["default_paths_without_ANALYST_LOCAL"] = js(sh(ro / "python" / "python.exe", [str(SMOKE), "ask"], e, work))
            finally:
                subprocess.run(["icacls", str(ro), "/remove:d", user, "/Q"], capture_output=True)
            # пути по умолчанию без git: где оказывается .local
            e = base_env({"PATH": ""})
            code = ("from analyst.app import default_paths; p=default_paths(); print(p.own, '|', p.shared)")
            sc["default_paths_no_git"] = sh(py, ["-c", code], e, work)["out"]
            # git на чужом компьютере отсутствует: PATH пуст и git не найден
            sc["git_visible_in_PATH_of_this_machine"] = shutil.which("git")
            report["scenarios"] = sc
    finally:
        text = json.dumps(report, ensure_ascii=False, indent=1, default=str)
        for w in secret_words:
            text = text.replace(w, "***")
        Path(a.out).write_text(text, encoding="utf8")
        shutil.rmtree(work, ignore_errors=True) if not a.work else None
        print("результат:", a.out)


if __name__ == "__main__":
    main()
