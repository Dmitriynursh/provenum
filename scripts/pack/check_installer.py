"""Проверить установщик целиком: окно, тихий режим, повреждённый файл, обновление, удаление, остатки.

python scripts/pack/check_installer.py [<Provenum-Test-…-setup.exe>] [папка для снимков] [--safe] [--from <старый голый NSIS>]

Без аргументов берётся самый свежий Provenum-Test-*-setup.exe из app/src-tauri/target/release/bundle/nsis, снимки идут в
.shots/installer, весь вывод дублируется в .shots/check.txt (UTF-8).
--from: проверка обновления: старый «голый» NSIS (build/nsis-inner/…) ставит прежнюю версию, в ней создаётся учебный проект
(check-app.mjs в своих папках), затем новый файл обновляет её через окно и новая версия открывает тот же проект.

Проверяется ПРОБНЫЙ вариант (`build_app.py --test`: «Provenum Test»). Настоящим именем проверка ничего не ставит:
если в файле имя «Provenum», она отказывается (на чистой машине можно задать PROVENUM_CHECK_REAL=1). До и после
снимается список того, что принадлежит настоящей программе (реестр, ярлыки, процессы, папки): он должен совпасть.
--safe: только проверки, которые не запускают NSIS (повреждённый файл, плохая папка, нет прав, программа запущена, отмена).
Окном управляют только сообщениями Windows этому окну, найденному среди окон процесса установщика; снимки делает PrintWindow.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import winreg
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import winui  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TRAILER = 84
bad = 0
REAL_KEYS = [r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Provenum", r"Software\provenum\Provenum"]
SHOTS = Path("shots")
TENV: dict[str, str] = {}  # данные пробной программы только во временной папке, никогда в настоящих папках владельца
STEP_LIMIT = 420


def say(name: str, ok: bool, more: str = "") -> None:
    global bad
    bad += not ok
    print(f"{'да ' if ok else 'НЕТ'} {name}{f' ({more})' if more else ''}", flush=True)


# ------------------------------------------------------------------ содержимое файла

def read_trailer(path: Path) -> dict:
    with path.open("rb") as f:
        f.seek(0, 2)
        total = f.tell()
        f.seek(total - TRAILER)
        t = f.read(TRAILER)
        if t[-8:] != b"PVNMSET1":
            sys.exit("в файле нет метки установщика")
        nsis_len, meta_len = struct.unpack("<QI", t[:12])
        f.seek(total - TRAILER - meta_len)
        meta = dict(l.split("=", 1) for l in f.read(meta_len).decode("utf-8").splitlines() if "=" in l)
        return {"nsis_len": nsis_len, "nsis_off": total - TRAILER - meta_len - nsis_len, "hash": t[12:44], "meta": meta, "total": total}


def sha_range(path: Path, off: int, n: int) -> bytes:
    h = hashlib.sha256()
    with path.open("rb") as f:
        f.seek(off)
        while n:
            b = f.read(min(n, 1 << 20))
            h.update(b)
            n -= len(b)
    return h.digest()


# ------------------------------------------------------------------ окружение

def desktop_dir() -> Path:
    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    g = GUID(0xB4BFCC3A, 0xDB2C, 0x424C, (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41))
    p = ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) == 0:
        return Path(p.value)
    return Path.home() / "Desktop"


def reg_exists(path: str) -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, path))
        return True
    except FileNotFoundError:
        return False


def reg_tree(path: str):
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
    except FileNotFoundError:
        return None
    vals, i = {}, 0
    while True:
        try:
            n, v, _ = winreg.EnumValue(k, i)
            vals[n] = str(v)
            i += 1
        except OSError:
            break
    subs, i = {}, 0
    while True:
        try:
            s = winreg.EnumKey(k, i)
            subs[s] = reg_tree(path + "\\" + s)
            i += 1
        except OSError:
            break
    return {"v": vals, "k": subs}


def lnk_names(product: str) -> dict[str, bool]:
    sm = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
    return {"меню": (sm / f"{product}.lnk").exists(), "стол": (desktop_dir() / f"{product}.lnk").exists()}


def real_state() -> dict:
    """Всё, что принадлежит настоящей программе. Читаются только имена, размеры и время изменения, не содержимое данных."""
    la, ad, docs = Path(os.environ["LOCALAPPDATA"]), Path(os.environ["APPDATA"]), Path.home() / "Documents"
    sm = ad / "Microsoft/Windows/Start Menu/Programs"

    def meta(p: Path):
        return {"mtime": p.stat().st_mtime, "top": sorted(x.name for x in p.iterdir())} if p.is_dir() else None

    ps = subprocess.run(["powershell", "-NoProfile", "-Command",
                         "Get-CimInstance Win32_Process | ? { $_.Name -eq 'provenum.exe' -and $_.ExecutablePath -notlike '*Test*' } | % { \"$($_.ProcessId)|$($_.ExecutablePath)\" }"],
                        capture_output=True, text=True).stdout.split()
    return {
        "реестр": {k: reg_tree(k) for k in REAL_KEYS},
        "ярлыки": {"меню": (sm / "Provenum.lnk").exists(), "стол": (desktop_dir() / "Provenum.lnk").exists()},
        "процессы": sorted(ps),
        "папка программы": meta(la / "Provenum"),
        "папка Tauri": meta(la / "app.provenum.desktop"),
        "настройки": meta(ad / "Provenum"),
        "проекты": {"есть": (docs / "Provenum").exists(), "mtime": (docs / "Provenum").stat().st_mtime if (docs / "Provenum").exists() else None},
    }


def temp_leftovers() -> set[str]:
    t = Path(tempfile.gettempdir())
    return {p.name for p in t.iterdir() if re.match(r"(?i)(provenum-setup-\d|provenum-setup-[0-9a-f]{32}|ns[a-z0-9]{1,6}\.tmp)", p.name)}


def run_setup(setup: Path, *args: str, raw_tail: str = "", timeout: int = 600) -> tuple[int, float]:
    """`/D=` последним и без кавычек: так требует NSIS."""
    cmd = f'"{setup}" {" ".join(args)}{" " if args and raw_tail else ""}{raw_tail}'
    t = time.time()
    r = subprocess.run(cmd, timeout=timeout, env=dict(os.environ, **TENV))
    return r.returncode, time.time() - t


def dir_mb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 2**20 if p.exists() else 0


def gui(setup: Path, to: Path, scale: str = "1.25") -> subprocess.Popen:
    env = dict(os.environ, PROVENUM_INSTALLER_SCALE=scale, PROVENUM_INSTALLER_LANG="ru", **TENV)
    return subprocess.Popen([str(setup), f"/D={to}"], env=env)


# ------------------------------------------------------------------ проверки без запуска NSIS

def check_safe(setup: Path, info: dict, base: Path) -> None:
    """Здесь NSIS не запускается ни разу: всё, что идёт на установку, идёт с испорченной копией файла."""
    meta = info["meta"]
    exe = meta["exe"]
    before_tmp = temp_leftovers()

    say("хеш NSIS в файле верный (считаем независимо от установщика)", sha_range(setup, info["nsis_off"], info["nsis_len"]) == info["hash"], f"{info['nsis_len'] / 2**20:.0f} МБ")
    with setup.open("rb") as f:
        head = f.read(2)
    say("в начале файла программа установки, дальше NSIS", head == b"MZ" and info["nsis_off"] > 500_000, f"оболочка {info['nsis_off'] / 2**20:.2f} МБ")

    broken = base / "broken-setup.exe"
    shutil.copyfile(setup, broken)
    with broken.open("r+b") as f:
        f.seek(info["nsis_off"] + info["nsis_len"] // 2)
        b = f.read(1)
        f.seek(-1, 1)
        f.write(bytes([b[0] ^ 0xFF]))

    code, sec = run_setup(setup, "/VERIFY")
    say("установщик сам подтверждает целый файл (/VERIFY)", code == 0, f"код {code}, {sec:.1f} с")
    code, _ = run_setup(broken, "/VERIFY")
    say("и находит порчу одного байта в середине NSIS", code == 10, f"код {code}")

    # повреждённый файл отвергается, ничего не остаётся
    target = base / "для повреждённого" / "Provenum"
    code, sec = run_setup(broken, "/S", raw_tail=f"/D={target}")
    say("повреждённый файл отвергнут", code == 10, f"код {code}, {sec:.0f} с")
    say("после отказа нет папки установки и временных файлов", not target.parent.exists() and temp_leftovers() <= before_tmp)
    cut = base / "cut-setup.exe"
    cut.write_bytes(setup.read_bytes()[:info["nsis_off"] + 1000])
    code, _ = run_setup(cut, "/S", raw_tail=f"/D={base / 'для обрезанного' / 'Provenum'}")
    say("обрезанный файл (без метки) отвергнут", code == 10, f"код {code}")
    cut.unlink()

    # плохая папка и папка без прав
    code, _ = run_setup(broken, "/S", raw_tail=r"/D=relative\dir")
    say("путь без диска отвергнут", code == 15, f"код {code}")
    code, _ = run_setup(broken, "/S", raw_tail=r"/D=C:\Windows\Provenum-check")
    say("системная папка отвергнута", code == 15 and not Path(r"C:\Windows\Provenum-check").exists(), f"код {code}")
    locked = base / "закрытая"
    locked.mkdir()
    me = os.environ.get("USERNAME", "")
    subprocess.run(["icacls", str(locked), "/deny", f"{me}:(OI)(CI)(WD,AD)"], capture_output=True)
    try:
        code, _ = run_setup(broken, "/S", raw_tail=f"/D={locked / 'Provenum'}")
        say("папка без права записи отвергнута", code == 13 and not (locked / "Provenum").exists(), f"код {code}")
    finally:
        subprocess.run(["icacls", str(locked), "/remove:d", me], capture_output=True)
        shutil.rmtree(locked, ignore_errors=True)

    # свою копию программа узнаёт по пути: такой же exe в другой папке установке не мешает
    app_dir = base / "запущенная" / "Provenum"
    app_dir.mkdir(parents=True)
    fake = app_dir / exe
    shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32" / "ping.exe", fake)
    stranger = base / "чужая"
    stranger.mkdir()
    shutil.copyfile(fake, stranger / exe)
    p_other = subprocess.Popen([str(stranger / exe), "-n", "300", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        time.sleep(0.5)
        code, _ = run_setup(broken, "/S", raw_tail=f"/D={base / 'другая' / 'Provenum'}")
        say("такой же exe в другой папке не считается запущенной программой", code == 10, f"код {code}: дошло до проверки файла")
    finally:
        p_other.kill()
    shutil.rmtree(base / "другая", ignore_errors=True)

    # запущена именно эта копия: отказ и она жива
    p = subprocess.Popen([str(fake), "-n", "300", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        time.sleep(0.5)
        code, _ = run_setup(broken, "/S", raw_tail=f"/D={app_dir}")
        say("запущенную программу видит и отказывается", code == 11, f"код {code}")
        say("и сама её не завершила", p.poll() is None)
        # окно просит закрыть и ждёт; Esc отменяет без следов
        w = gui(broken, app_dir)
        try:
            h = winui.wait_window(w.pid)
            time.sleep(0.5)
            winui.key(h, "enter")  # «Установить»
            for _ in range(60):
                if "Закройте" in winui.title(h):
                    break
                time.sleep(0.2)
            say("окно просит закрыть программу и ждёт", "Закройте" in winui.title(h), winui.title(h))
            time.sleep(0.4)
            winui.shot(h, SHOTS / "окно-программа-открыта@125.png")
            say("программа при этом жива", p.poll() is None)
            winui.key(h, "esc")
            try:
                rc = w.wait(timeout=15)
            except subprocess.TimeoutExpired:
                rc = None
            say("Esc отменяет, окно закрывается, код «отменено»", rc == 2, f"код {rc}")
            say("после отмены программа жива, временных файлов нет", p.poll() is None and temp_leftovers() <= before_tmp)
        finally:
            if w.poll() is None:
                w.kill()
    finally:
        p.kill()
        p.wait()

    # клавиатура и закрытие до начала установки (на испорченной копии)
    w = gui(broken, base / "клавиши" / "Provenum")
    try:
        h = winui.wait_window(w.pid)
        time.sleep(0.5)
        t0 = winui.title(h)
        winui.key(h, "tab")  # Установить
        winui.key(h, "tab")  # Папка и ярлыки
        winui.key(h, "enter")  # открыть панель
        time.sleep(0.3)
        winui.shot(h, SHOTS / "окно-панель-фокус@125.png")
        winui.key(h, "tab", shift=True)  # назад по кругу
        winui.key(h, "esc")  # закрыть панель, окно остаётся
        time.sleep(0.3)
        say("окно живое, отвечает на Tab, Enter, Esc", winui.alive(h) and "Установка" in t0 and w.poll() is None, t0)
        winui.close(h)  # то же, что Alt+F4
        try:
            rc = w.wait(timeout=10)
        except subprocess.TimeoutExpired:
            rc = None
        say("закрытие окна до установки завершает программу с кодом «отменено»", rc == 2, f"код {rc}")
    finally:
        if w.poll() is None:
            w.kill()
    say("клавиши не оставили папок и временных файлов", not (base / "клавиши").exists() and temp_leftovers() <= before_tmp)
    broken.unlink()


# ------------------------------------------------------------------ проверки с запуском NSIS

def title_percent(h: int) -> int | None:
    m = re.search(r"(\d+) %", winui.title(h))
    return int(m[1]) if m else None


def pids_under(root: Path) -> list[tuple[int, str]]:
    """Процессы, чей exe лежит в папке root (только своя временная папка проверки)."""
    r = str(root).replace("'", "''")
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"Get-CimInstance Win32_Process | ? {{ $_.ExecutablePath -like '{r}\\*' }} | % {{ \"$($_.ProcessId) $($_.Name)\" }}"],
                         capture_output=True, text=True).stdout
    return [(int(x.split()[0]), x.split(None, 1)[1]) for x in out.splitlines() if x.strip()]


def kill_under(root: Path) -> None:
    for pid, _ in pids_under(root):
        subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"], capture_output=True)


def uninstall(to: Path, ukey: str, limit: int = 180) -> int | None:
    """Удалитель пробной программы (без /DELETEAPPDATA). Ждёт, пока он, работая из копии, закончит."""
    un = to / "uninstall.exe"
    if not un.is_file():
        return None
    kill_under(to)  # только процессы из этой временной папки
    code = subprocess.run([str(un), "/S"], timeout=120).returncode
    end = time.time() + limit
    while time.time() < end and ((to / "uninstall.exe").exists() or reg_exists(ukey)):
        time.sleep(0.5)
    return code


def gui_install(setup: Path, to: Path, scale: str, tag: str, desktop_off: bool, expect_update: bool) -> tuple[int, list[tuple[float, int]], float]:
    """Установка через окно: клавиши только этому окну. Возвращает код, ряд (секунда, процент) и время."""
    w = gui(setup, to, scale)
    series: list[tuple[float, int]] = []
    sc = int(float(scale) * 100)
    t0 = time.time()
    try:
        h = winui.wait_window(w.pid)
        time.sleep(0.6)
        ttl = winui.title(h)
        winui.shot(h, SHOTS / f"{tag}-1-начало@{sc}.png")
        winui.key(h, "tab")  # Установить
        winui.key(h, "tab")  # Папка и ярлыки
        winui.key(h, "enter")
        time.sleep(0.4)
        winui.key(h, "tab")  # в панели: Изменить…
        winui.key(h, "tab")  # ярлык на рабочем столе
        winui.shot(h, SHOTS / f"{tag}-2-папка@{sc}.png")
        if desktop_off:
            winui.key(h, "space")
            time.sleep(0.3)
            winui.shot(h, SHOTS / f"{tag}-2b-ярлык-снят@{sc}.png")
        winui.key(h, "esc")  # закрыть панель, выбор кнопки сброшен
        time.sleep(0.3)
        winui.key(h, "enter")  # без выбранной кнопки Enter жмёт главную
        shot_at = [5, 30, 62, 90]
        start = time.time()
        done = False
        while time.time() - start < STEP_LIMIT and winui.alive(h):
            ttl = winui.title(h)
            pc = title_percent(h)
            if pc is not None and (not series or series[-1][1] != pc):
                series.append((time.time() - start, pc))
            if pc is not None and "Идёт" in ttl:
                for s_ in [x for x in shot_at if pc >= x]:
                    shot_at.remove(s_)
                    winui.shot(h, SHOTS / f"{tag}-3-ход-{s_}@{sc}.png")
            if "Закройте" in ttl:
                say(f"[{tag}] программа не была запущена во время установки", False, ttl)
                break
            if "Готово" in ttl:
                done = True
                break
            if "Provenum" in ttl and any(x in ttl for x in ("не удалось", "Не ", "повреждён", "Нет доступа")):
                break
            time.sleep(0.12)
        time.sleep(0.8)
        winui.shot(h, SHOTS / f"{tag}-4-готово@{sc}.png")
        winui.key(h, "esc")  # Esc закрывает «Готово»; «Открыть» не нажимаем: программа не должна запускаться
        try:
            rc = w.wait(timeout=20)
        except subprocess.TimeoutExpired:
            rc = -1
        return (rc if done else 99), series, time.time() - t0
    finally:
        if w.poll() is None:
            w.kill()


def node_app(exe: Path, data: Path, **extra: str) -> int:
    env = dict(os.environ, CHECK_DATA_DIR=str(data), **extra)
    return subprocess.run([shutil.which("node") or "node", "check-app.mjs", str(exe), str(SHOTS)], cwd=ROOT / "app", env=env, timeout=900).returncode


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in root.rglob("*") if p.is_file() and not p.name.endswith((".lock", ".log")) and "webview" not in p.parts):
        h.update(str(f.relative_to(root)).encode())
        h.update(str(f.stat().st_size).encode())
    return h.hexdigest()


def check_install(setup: Path, info: dict, base: Path) -> None:
    meta = info["meta"]
    product, exe, ukey = meta["product"], meta["exe"], meta["uninst_key"]
    own = r"Software\provenum\%s" % product
    to = base / "Моя папка" / "Provenum"  # пробел и кириллица в пути
    marks = base / "данные"  # то, что принадлежит человеку и лежит не в папке программы
    (marks / "Документы").mkdir(parents=True)
    (marks / "Документы" / "проект.txt").write_text("мои проекты", encoding="utf-8")
    before_tmp = temp_leftovers()
    try:
        # 1. установка через окно, 125 %, без ярлыка на рабочем столе
        code, series, sec = gui_install(setup, to, "1.25", "установка", desktop_off=True, expect_update=False)
        size = dir_mb(to)
        claimed = int(meta["installed_bytes"]) / 2**20
        pcs = [p for _, p in series]
        say("установка через окно закончилась успешно", code == 0, f"код {code}, {sec:.0f} с")
        say("ход честный: проценты не идут назад и не доходят до 100 раньше времени", bool(pcs) and all(b >= a for a, b in zip(pcs, pcs[1:])) and max(pcs) <= 99, f"{len(pcs)} значений")
        say("ряд процентов (секунда:процент)", True, " ".join(f"{t:.0f}:{p}" for t, p in series[::max(1, len(series) // 14)]))
        say("известный размер установки близок к настоящему", abs(size - claimed) / claimed < 0.03, f"в файле {claimed:.1f} МБ, на диске {size:.1f} МБ")
        say("программа, загрузчик WebView2 и удалитель на месте", (to / exe).is_file() and (to / "WebView2Loader.dll").is_file() and (to / "uninstall.exe").is_file())
        links = lnk_names(product)
        say("запись в списке программ и ярлык в меню есть", reg_exists(ukey) and links["меню"])
        say("ярлыка на рабочем столе нет (галочка снята)", not links["стол"])
        say("записан свой пробный ключ реестра", reg_exists(own))
        say("после «Готово» (Esc) программа не запустилась", not pids_under(to), str(pids_under(to)))
        left = temp_leftovers() - before_tmp
        say("после установки временных файлов нет", not left, ", ".join(sorted(left)))

        # 2. установленное приложение проходит собственную проверку (свои папки данных во временной папке)
        say("установленное приложение проходит проверку", node_app(to / exe, base / "приложение", CHECK_SIZE="1") == 0)

        # 3. обновление поверх через окно, 200 %: данные на месте
        (to / "заметка-человека.txt").write_text("лежит в папке программы", encoding="utf-8")
        code, series, sec = gui_install(setup, to, "2", "обновление", desktop_off=False, expect_update=True)
        say("обновление через окно закончилось успешно", code == 0, f"код {code}, {sec:.0f} с; ряд " + " ".join(f"{t:.0f}:{p}" for t, p in series[::max(1, len(series) // 10)]))
        say("файлы человека не тронуты", (marks / "Документы" / "проект.txt").read_text(encoding="utf-8") == "мои проекты" and (to / "заметка-человека.txt").is_file())
        say("после обновления программа цела, запись в списке одна", reg_exists(ukey) and (to / exe).is_file())

        # 4. тихая установка поверх: код возврата честный
        code, sec = run_setup(setup, "/S", raw_tail=f"/D={to}")
        say("тихая установка поверх старой", code == 0, f"код {code}, {sec:.0f} с")

        # 5. версию нельзя понизить
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ukey, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, "9.9.9")
        code, _ = run_setup(setup, "/S", raw_tail=f"/D={to}")
        say("более новая версия не заменяется старой", code == 14, f"код {code}")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ukey, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, meta["version"])

        # 6. удаление: чужой файл в папке остаётся, больше ничего (без /DELETEAPPDATA)
        code = uninstall(to, ukey)
        say("удаление", code == 0 and not (to / exe).exists(), f"код {code}")
        rest = sorted(p.name for p in to.iterdir()) if to.exists() else []
        say("в папке остался только файл человека, записи в списке программ нет", rest == ["заметка-человека.txt"] and not reg_exists(ukey), str(rest))
        say("своего ключа реестра не осталось", not reg_exists(own))
        links = lnk_names(product)
        say("ярлыков не осталось", not links["меню"] and not links["стол"], str(links))
        say("файлы человека целы после удаления", (marks / "Документы" / "проект.txt").is_file())
        left = temp_leftovers() - before_tmp
        say("временных файлов не осталось", not left, ", ".join(sorted(left)))
    finally:
        clean_test(to, ukey, product)


def clean_test(to: Path, ukey: str, product: str) -> None:
    """Что бы ни случилось, пробная программа убирается её же удалителем, чтобы следующий запуск начинался с чистого места."""
    try:
        kill_under(to)
        if (to / "uninstall.exe").is_file() or reg_exists(ukey):
            uninstall(to, ukey)
    except Exception as e:  # noqa: BLE001
        print("уборка не удалась:", e)


def check_update(old_nsis: Path, setup: Path, info: dict, base: Path) -> None:
    """Обновление: прежняя версия ставится голым NSIS, в ней создаётся проект, новый файл обновляет через окно."""
    meta = info["meta"]
    product, exe, ukey = meta["product"], meta["exe"], meta["uninst_key"]
    to = base / "Обновление" / "Provenum"
    data = base / "данные-обновления"
    try:
        code, sec = run_setup(old_nsis, "/S", raw_tail=f"/D={to}")
        say("прежняя версия поставлена голым NSIS", code == 0 and (to / exe).is_file(), f"код {code}, {sec:.0f} с")
        old_ver = None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ukey) as k:
                old_ver = winreg.QueryValueEx(k, "DisplayVersion")[0]
        except OSError:
            pass
        say("прежняя версия записана", bool(old_ver), f"{old_ver}")
        has_data = node_app(to / exe, data) == 0
        say("в прежней версии создан учебный проект и заметка", has_data)
        before = tree_digest(data)
        code, series, sec = gui_install(setup, to, "2", "обновление-версии", desktop_off=False, expect_update=True)
        say("обновление через окно закончилось успешно", code == 0, f"{old_ver} → {meta['version']}, код {code}, {sec:.0f} с; ряд " + " ".join(f"{t:.0f}:{p}" for t, p in series[::max(1, len(series) // 12)]))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ukey) as k:
            now = winreg.QueryValueEx(k, "DisplayVersion")[0]
        say("в списке программ одна запись с новой версией", now == meta["version"] and reg_exists(ukey), f"{now}")
        if has_data:
            say("данные программы после обновления те же", tree_digest(data) == before)
            say("новая версия открывает тот же проект и заметку", node_app(to / exe, data, CHECK_REOPEN="1") == 0)
        else:
            print("не проверено: данные после обновления и открытие проекта (в прежней версии проект не создан)")
        code = uninstall(to, ukey)
        say("удаление после обновления", code == 0 and not to.exists() and not reg_exists(ukey), f"код {code}")
    finally:
        clean_test(to, ukey, product)


class Tee:
    def __init__(self, *s):
        self.s = s

    def write(self, t):
        for x in self.s:
            x.write(t)
        return len(t)

    def flush(self):
        for x in self.s:
            x.flush()


def main() -> None:
    global SHOTS, TENV
    argv = sys.argv[1:]
    old = None
    if "--from" in argv:
        i = argv.index("--from")
        old = Path(argv[i + 1]).resolve()
        del argv[i:i + 2]
    safe = "--safe" in argv
    args = [a for a in argv if not a.startswith("--")]
    log = (ROOT / ".shots" / "check.txt")
    log.parent.mkdir(parents=True, exist_ok=True)
    logf = log.open("w", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout = Tee(sys.stdout, logf)
    if args:
        setup = Path(args[0]).resolve()
    else:
        found = sorted((ROOT / "app/src-tauri/target/release/bundle/nsis").glob("Provenum-Test-*-setup.exe"), key=lambda p: p.stat().st_mtime)
        if not found:
            sys.exit("нет Provenum-Test-*-setup.exe: сначала build_app.py --test")
        setup = found[-1]
    SHOTS = Path(args[1] if len(args) > 1 else ROOT / ".shots" / "installer").resolve()
    SHOTS.mkdir(parents=True, exist_ok=True)
    info = read_trailer(setup)
    meta = info["meta"]
    product, ukey = meta["product"], meta["uninst_key"]
    if product == "Provenum" and os.environ.get("PROVENUM_CHECK_REAL") != "1":
        sys.exit("это установщик настоящего имени «Provenum»: на этом компьютере проверка идёт только с пробным (build_app.py --test)")
    la = Path(os.environ["LOCALAPPDATA"])
    if (la / "Provenum").is_dir() and not reg_exists(REAL_KEYS[0]):
        sys.exit("настоящая папка Provenum есть, а записи в списке программ не видно: этот процесс смотрит в другой реестр. Запустите проверку из обычного терминала")
    if reg_exists(ukey) or any(lnk_names(product).values()) or reg_exists(r"Software\provenum\%s" % product):
        sys.exit(f"{product} уже установлен: проверка не начинается")
    print(f"файл {setup.name}: {info['total'] / 2**20:.0f} МБ, имя «{product}», версия {meta['version']}")
    real_before = real_state()
    base = Path(tempfile.mkdtemp(prefix="provenum-check-"))
    TENV = {"PROVENUM_APPDATA": str(base / "AppData"), "PROVENUM_DOCUMENTS": str(base / "Documents"), "WEBVIEW2_USER_DATA_FOLDER": str(base / "webview")}
    try:
        check_safe(setup, info, base)
        if not safe:
            check_install(setup, info, base)
            if old:
                check_update(old, setup, info, base)
    finally:
        kill_under(base)
        shutil.rmtree(base, ignore_errors=True)
    real_after = real_state()
    same = json.dumps(real_before, sort_keys=True) == json.dumps(real_after, sort_keys=True)
    say("настоящая установка до и после не отличается (реестр, ярлыки, процессы, папки)", same)
    if not same:
        (SHOTS / "real-before.json").write_text(json.dumps(real_before, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        (SHOTS / "real-after.json").write_text(json.dumps(real_after, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"не прошло: {bad}" if bad else "установщик прошёл проверку")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
