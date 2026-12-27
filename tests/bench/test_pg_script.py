"""scripts/pg.ps1: сервер поднимается с нуля одной командой; reset стирает только свою папку. Нужен Windows и PostgreSQL 16.

Проверка идёт на отдельной папке и свободном порту, общий сервер (5540) и рабочий (5432) не трогаются.
"""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "pg.ps1"
PG_BIN = Path(r"C:\Program Files\PostgreSQL\16\bin")

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not (PG_BIN / "initdb.exe").exists(), reason="нужен Windows и PostgreSQL 16"
)


def ps(*args: str, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_script_is_ascii_only_for_powershell_5():
    SCRIPT.read_bytes().decode("ascii")


def test_refuses_the_owner_port(tmp_path):
    r = ps("start", "-Root", str(tmp_path), "-Port", "5432")
    assert r.returncode != 0 and not (tmp_path / "pg").exists()


def test_reset_refuses_a_folder_it_did_not_create(tmp_path):
    victim = tmp_path / "pg"
    victim.mkdir()
    (victim / "precious.txt").write_text("не трогать", encoding="utf-8")
    r = ps("reset", "-Root", str(tmp_path), "-Port", str(free_port()))
    assert r.returncode != 0
    assert (victim / "precious.txt").exists()


def test_start_from_scratch_roles_stop_and_reset(tmp_path):
    asyncpg = pytest.importorskip("asyncpg")
    port = free_port()
    root = str(tmp_path)
    try:
        r = ps("start", "-Root", root, "-Port", str(port))
        assert r.returncode == 0, r.stdout + r.stderr
        info = json.loads((tmp_path / "pg.json").read_text(encoding="utf-8"))
        assert info["host"] == "127.0.0.1" and info["port"] == port
        passwords = {info[k]["password"] for k in ("admin", "reader", "writer")}
        assert len(passwords) == 3 and all(len(p) >= 20 for p in passwords)
        assert not any(p in r.stdout + r.stderr for p in passwords)  # пароли не печатаются
        assert not (tmp_path / "pg.pending.json").exists()
        assert "127.0.0.1/32 scram-sha-256" in (tmp_path / "pg" / "pg_hba.conf").read_text(encoding="ascii")
        # повторный запуск ничего не ломает
        again = ps("start", "-Root", root, "-Port", str(port))
        assert again.returncode == 0 and json.loads((tmp_path / "pg.json").read_text(encoding="utf-8")) == info

        async def check():
            def dsn(role, db="postgres"):
                a = info[role]
                return f"postgresql://{a['user']}:{a['password']}@127.0.0.1:{port}/{db}"

            admin = await asyncpg.connect(dsn("admin"))
            await admin.execute("create database t1")
            await admin.close()
            adm = await asyncpg.connect(dsn("admin", "t1"))
            await adm.execute("create table x(a int); insert into x values (1)")
            await adm.close()
            reader = await asyncpg.connect(dsn("reader", "t1"))
            assert await reader.fetchval("select a from x") == 1
            with pytest.raises(asyncpg.PostgresError):
                await reader.execute("insert into x values (2)")
            with pytest.raises(asyncpg.PostgresError):
                await reader.execute("create table y(a int)")
            await reader.close()
            writer = await asyncpg.connect(dsn("writer", "t1"))
            await writer.execute("insert into x values (3)")
            await writer.close()
            with pytest.raises(asyncpg.InvalidPasswordError):
                await asyncpg.connect(f"postgresql://reader:wrong@127.0.0.1:{port}/postgres")

        asyncio.run(check())
        assert ps("stop", "-Root", root, "-Port", str(port)).returncode == 0
        assert "not running" in ps("status", "-Root", root, "-Port", str(port)).stdout
        # после остановки и повторного старта данные на месте
        assert ps("start", "-Root", root, "-Port", str(port)).returncode == 0
        assert ps("reset", "-Root", root, "-Port", str(port)).returncode == 0
        assert not (tmp_path / "pg").exists() and not (tmp_path / "pg.json").exists()
        # с нуля одной командой — и новые пароли
        assert ps("start", "-Root", root, "-Port", str(port)).returncode == 0
        info2 = json.loads((tmp_path / "pg.json").read_text(encoding="utf-8"))
        assert info2["admin"]["password"] != info["admin"]["password"]
    finally:
        ps("stop", "-Root", root, "-Port", str(port))
