"""Собрать приложение и установщик одной командой: python scripts/pack/build_app.py --core <папка ядра из pack.py>

Что получается: оболочку Tauri собирает tauri build, внутри неё работает проверенный установщик NSIS. Поверх него наша
программа установки (app/installer, свой вид, без WebView2): NSIS дописывается в её конец с длиной, SHA-256 и меткой.
Результат один файл: app/src-tauri/target/release/bundle/nsis/Provenum-<версия>-setup.exe.

--test собирает пробный вариант («Provenum Test», app.provenum.test): другое имя, ключи реестра, ярлыки и папки. Он нужен
для проверок на компьютере, где стоит настоящая программа: настоящую он не задевает.

Компилятор: Rust gnullvm и LLVM-MinGW из .local/tools главной копии. Без прав администратора.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP, TAURI, BUILD, SETUP = ROOT / "app", ROOT / "app" / "src-tauri", ROOT / "build", ROOT / "app" / "installer"
TOOLCHAIN = "stable-x86_64-pc-windows-gnullvm"
MAGIC = b"PVNMSET1"
TEST_CONFIG = TAURI / "tauri.test.conf.json"


def llvm_mingw(given: str | None) -> Path:
    roots = [Path(given)] if given else [p / ".local" / "tools" / "llvm-mingw" for p in (ROOT, *ROOT.parents)]
    for r in roots:
        for clang in sorted(r.glob("**/bin/x86_64-w64-mingw32-clang.exe")) if r.is_dir() else []:
            return clang.parent
    sys.exit("нет LLVM-MinGW: положите его в .local/tools/llvm-mingw или укажите --mingw")


def tool(name: str, env: dict[str, str]) -> str:
    """Полный путь: Windows ищет программу по PATH родителя, а не по переданному."""
    found = shutil.which(name, path=env["PATH"])
    if not found:
        sys.exit(f"не найдена программа {name}")
    return found


def loader(env: dict[str, str]) -> None:
    """WebView2Loader.dll рядом с программой: Tauri кладёт его сам только для цели *-gnu, без него программа не запускается."""
    subprocess.run([tool("cargo", env), "fetch", "--locked"], cwd=TAURI, env=env, check=True)
    m = re.search(r'name = "webview2-com-sys"\nversion = "([^"]+)"', (TAURI / "Cargo.lock").read_text(encoding="utf-8").replace("\r\n", "\n"))
    home = Path(env.get("CARGO_HOME") or Path.home() / ".cargo")
    found = list(home.glob(f"registry/src/*/webview2-com-sys-{m[1]}/x64/WebView2Loader.dll")) if m else []
    if not found:
        sys.exit("не найден WebView2Loader.dll в пакете webview2-com-sys")
    (BUILD / "webview2").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(found[0], BUILD / "webview2" / "WebView2Loader.dll")


def nsis_define(name: str) -> str:
    """Значение из сценария NSIS, который собрал Tauri: так имена всегда те же, что внутри установщика."""
    text = (TAURI / "target" / "release" / "nsis" / "x64" / "installer.nsi").read_text(encoding="utf-8-sig")
    m = re.search(rf'^!define {name} "([^"]*)"', text, re.M)
    if not m:
        sys.exit(f"в сценарии NSIS нет {name}")
    return m[1]


def tree_size(root: Path) -> int:
    return sum(f.stat().st_size for f in root.rglob("*") if f.is_file())


def attach(shell: Path, nsis: Path, out: Path, meta: dict[str, str | int]) -> str:
    """[оболочка][NSIS][описание][концевик]; возвращает SHA-256 готового файла."""
    h = hashlib.sha256()
    with nsis.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    mb = "".join(f"{k}={v}\n" for k, v in meta.items()).encode("utf-8")
    trailer = struct.pack("<QI", nsis.stat().st_size, len(mb)) + h.digest() + hashlib.sha256(mb).digest() + MAGIC
    out.parent.mkdir(parents=True, exist_ok=True)
    whole = hashlib.sha256()
    with out.open("wb") as o:
        def put(b: bytes) -> None:
            o.write(b)
            whole.update(b)

        put(shell.read_bytes())
        with nsis.open("rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                put(block)
        put(mb)
        put(trailer)
    return whole.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--core", type=Path, help="папка ядра из pack.py; без неё берётся build/core")
    ap.add_argument("--mingw")
    ap.add_argument("--test", action="store_true", help="пробный вариант «Provenum Test» с другими именем и идентификатором")
    ap.add_argument("--version", help="только с --test: другая версия (для проверки обновления), например 0.2.0")
    a = ap.parse_args()
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(llvm_mingw(a.mingw)), str(Path.home() / ".cargo" / "bin"), env["PATH"]])
    env["RUSTUP_TOOLCHAIN"] = TOOLCHAIN
    core = BUILD / "core"
    if a.core and a.core.resolve() != core.resolve():
        if not (a.core / "manifest.json").is_file():
            sys.exit(f"это не ядро: {a.core}")
        shutil.rmtree(core, ignore_errors=True)
        shutil.copytree(a.core, core)
    if not (core / "manifest.json").is_file():
        sys.exit("нет ядра: сначала scripts/pack/pack.py")
    loader(env)
    npm, npx, cargo = tool("npm", env), tool("npx", env), tool("cargo", env)
    bundle = TAURI / "target" / "release" / "bundle"
    inner_dir = BUILD / "nsis-inner"
    shutil.rmtree(bundle, ignore_errors=True)  # старые установщики нельзя принять за новый
    inner_dir.mkdir(parents=True, exist_ok=True)  # «голые» NSIS прежних версий остаются для проверки обновления
    if not (APP / "node_modules" / "@tauri-apps" / "cli").is_dir():
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=APP, env=env, check=True)
    conf = TEST_CONFIG
    if a.version:
        if not a.test:
            sys.exit("--version только вместе с --test")
        import json
        merged = json.loads(TEST_CONFIG.read_text(encoding="utf-8"))
        merged["version"] = a.version
        conf = BUILD / "tauri.test.version.json"
        conf.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
    cmd = [npx, "tauri", "build", "--ci"] + (["--config", str(conf)] if a.test else [])
    subprocess.run(cmd, cwd=APP, env=env, check=True)

    product, version = nsis_define("PRODUCTNAME"), nsis_define("VERSION")
    exe = nsis_define("MAINBINARYNAME") + ".exe"
    uninst = f"{nsis_define('WINDOWSUNINSTKEY')}\\{product}"
    inner = next((bundle / "nsis").glob("*-setup.exe"), None)
    if inner is None:
        sys.exit("tauri build не оставил установщик NSIS")
    inner_dir.mkdir(parents=True, exist_ok=True)
    moved = inner_dir / inner.name
    moved.unlink(missing_ok=True)
    shutil.move(str(inner), moved)

    # Размер установки: ядро, программа, загрузчик WebView2, удалитель (около 0,2 МБ)
    installed = tree_size(core) + (TAURI / "target" / "release" / exe).stat().st_size + (BUILD / "webview2" / "WebView2Loader.dll").stat().st_size + 200_000

    senv = dict(env, PROVENUM_PRODUCT=product, PROVENUM_VERSION=version)
    subprocess.run([cargo, "build", "--release", "--locked"], cwd=SETUP, env=senv, check=True)
    shell = SETUP / "target" / "release" / "provenum-setup.exe"

    out = bundle / "nsis" / f"{product.replace(' ', '-')}-{version}-setup.exe"
    digest = attach(shell, moved, out, {"product": product, "version": version, "exe": exe, "uninst_key": uninst, "installed_bytes": installed})
    print(f"готово: {out} ({out.stat().st_size / 2**20:.0f} МБ)")
    print(f"SHA-256 {digest}")
    (out.parent / (out.name + ".sha256")).write_text(f"{digest} *{out.name}\n", encoding="utf-8", newline="\n")
    dist = BUILD / "dist"  # копия: следующая сборка очищает bundle
    dist.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(out, dist / out.name)
    shutil.copyfile(out.parent / (out.name + ".sha256"), dist / (out.name + ".sha256"))
    print(f"копия: {dist / out.name}")


if __name__ == "__main__":
    main()
