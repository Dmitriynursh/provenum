from __future__ import annotations

import os
import re
import subprocess
import sys

import pytest

from analyst.contracts import KnowledgeMode
from analyst.knowledge import KnowledgeStore

pytestmark = pytest.mark.anyio


async def test_learn_command_prints_time_and_queries(kdb, pg_json_path, tmp_path) -> None:
    sql = tmp_path / "sql"
    sql.mkdir()
    (sql / "a.sql").write_text("select cid from dim_c", encoding="utf8")
    env = {**os.environ, "PYTHONUTF8": "1"}
    cmd = [sys.executable, "-m", "analyst.knowledge", "learn", "--project", str(tmp_path / "p"), "--database", kdb,
           "--pg-json", str(pg_json_path), "--sql-dir", str(sql)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf8", env=env, timeout=120)
    assert r.returncode == 0, r.stderr
    m = re.search(r"Изучено за ([\d.]+) с, запросов к базе: (\d+)", r.stdout)
    assert m and int(m.group(2)) > 5
    assert "Вопросов человеку" in r.stdout and ".sql: файлов 1" in r.stdout
    assert "password" not in r.stdout.lower() and "пароль" not in r.stdout.lower()
    assert KnowledgeStore(tmp_path / "p", KnowledgeMode.AUTO).facts()
    s = subprocess.run([sys.executable, "-m", "analyst.knowledge", "show", "--project", str(tmp_path / "p"), "--mode", "none"],
                       capture_output=True, text=True, encoding="utf8", env=env)
    assert s.returncode == 0 and "public.t_orders" in s.stdout and "[" not in s.stdout.split("public.t_orders")[1].splitlines()[0][:3]
