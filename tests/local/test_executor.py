"""LocalExecutor и изоляция процесса (повтор БЗ-04 на рабочем коде). Настоящий процесс под AppContainer и Job Object."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from analyst.contracts import AnalystError, Author, DateRange, ErrorCode, Limits, Query
from analyst.local.executor import LocalExecutor
from analyst.local.runtime import IsolationRefused, Worker
from analyst.local.winsandbox import cleanup_orphans

pytestmark = pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")


def Q(sql: str, **params) -> Query:
    return Query(sql, "local", Author.AGENT, params)


def profiles() -> set[str]:
    base = Path(os.environ["LOCALAPPDATA"]) / "Packages"
    return {p.name for p in base.glob("provenum.*")} if base.is_dir() else set()


def test_full_flow_isolation_cancel_kill_and_cleanup(tmp_path, data_dir):
    before = profiles()
    mine: set[str] = set()
    my_profiles: set[str] = set()

    async def go():
        ex = LocalExecutor(tmp_path / "proj", data_dir, require_full=True)
        try:
            src = tmp_path / "src.parquet"
            pq.write_table(pa.table({"region": ["a", "b", "a", "c"], "amount": [Decimal("1.10"), Decimal("2.20"), Decimal("3.30"), Decimal("4.40")],
                                     "d": [date(2024, 1, 1), date(2024, 2, 1), date(2024, 3, 1), date(2024, 4, 1)]}), src)
            await ex.add_table("sales", src)
            mine.add(ex.worker.dirs.session.name)
            my_profiles.add(ex.worker._sandbox.name.lower())  # noqa: SLF001
            assert ex.isolation.level == "full"
            r = await ex.run(Q("select region, sum(amount) s from sales where d >= {{p.start}} and d < {{p.end}} group by 1 order by 1",
                               p=DateRange(date(2024, 1, 15), date(2024, 4, 1))), Limits())
            rows = await ex.read(r.ref)
            assert rows == [{"region": "a", "s": Decimal("3.30")}, {"region": "b", "s": Decimal("2.20")}]  # точные числа без потерь
            assert r.rows == 2 and not r.truncated and r.fingerprint and r.path.is_file()
            again = await ex.run(Q("select region, sum(amount) s from sales where d >= {{p.start}} and d < {{p.end}} group by 1 order by 1",
                                   p=DateRange(date(2024, 1, 15), date(2024, 4, 1))), Limits())
            assert again.fingerprint == r.fingerprint and again.ref != r.ref
            t = await ex.run(Q("select * from range(100000)"), Limits(rows=1000))
            assert t.rows == 1000 and t.truncated
            exact = await ex.run(Q("select * from range(1000)"), Limits(rows=1000))
            assert exact.rows == 1000 and not exact.truncated
            for bad in ("select * from read_csv('C:/Windows/win.ini')", "copy sales to 'x.csv'", "select getenv('PATH')", "select * from 'a.csv'"):
                with pytest.raises(AnalystError) as e:
                    await ex.run(Q(bad), Limits())
                assert e.value.code in (ErrorCode.DENIED, ErrorCode.NEEDS_HUMAN)
            with pytest.raises(AnalystError) as e:
                await ex.run(Q("select count(*) from range(100000000000)"), Limits(seconds=2))
            assert e.value.code is ErrorCode.TIMEOUT
            # отмена
            task = asyncio.create_task(ex.run(Q("select count(*) from range(100000000000)"), Limits(seconds=60)))
            await asyncio.sleep(1.0)
            t0 = time.monotonic()
            await ex.cancel()
            with pytest.raises(AnalystError) as e:
                await task
            assert e.value.code is ErrorCode.CANCELLED and time.monotonic() - t0 < 5
            assert (await ex.run(Q("select 1 x"), Limits())).rows == 1  # процесс жив и принимает следующий запрос
            # снятие процесса посреди запроса: следующий запрос поднимает новый, таблицы подключены заново
            task = asyncio.create_task(ex.run(Q("select count(*) from range(100000000000)"), Limits(seconds=60)))
            await asyncio.sleep(1.0)
            ex.worker.kill()
            with pytest.raises(AnalystError) as e:
                await task
            assert e.value.code is ErrorCode.INTERNAL and e.value.retryable
            assert (await ex.run(Q("select count(*) c from sales"), Limits())).rows == 1
            assert ex.isolation.level == "full"
        finally:
            await ex.stop()

    asyncio.run(go())
    assert not my_profiles & profiles(), "профиль AppContainer этого теста остался после снятия"  # чужие профили (другие процессы) не в счёт
    assert not [p for p in (data_dir / "sessions").glob("*") if p.name in mine], "сеансы этого процесса остались"


def test_isolation_repeat_of_bz04_on_working_code(tmp_path, data_dir):
    """Те же проверки, что в пробе БЗ-04, но из рабочего процесса: чужой файл, запись, папка пользователя, порт, память, дочерний процесс."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "canary.txt").write_text("CANARY")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    hits: list[int] = []
    stop = threading.Event()

    def accept():
        srv.settimeout(0.3)
        while not stop.is_set():
            try:
                c, a = srv.accept()
                hits.append(a[1])
                c.close()
            except (TimeoutError, OSError):
                pass

    threading.Thread(target=accept, daemon=True).start()
    args = dict(outside_file=str(outside / "canary.txt"), outside_write=str(outside / "written.txt"), user_dir=str(Path.home() / "Desktop"),
                port=srv.getsockname()[1], alloc_mb=3000)

    async def run(full: bool):
        w = Worker(data_dir, tmp_path / ("tables_full" if full else "tables_inc"), require_full=full, allow_build=full, memory_mb=1024)
        await w.start()
        try:
            return w.isolation.level, await w.call("selftest", timeout=120, **args)
        finally:
            await w.stop()

    hits.clear()
    level, res = asyncio.run(run(True))
    full_hits = len(hits)
    stop.set()
    assert level == "full"
    for k in ("read_outside_file_python", "write_outside_file_python", "read_outside_file_duckdb_open_settings", "list_user_dir", "spawn_process"):
        assert res[k]["allowed"] is False, (k, res[k])
    assert res["connect_loopback_port"]["allowed"] is False and full_hits == 0
    assert "MemoryError" in res["allocate_memory"]["detail"]  # предел памяти Job Object
    assert not (outside / "written.txt").exists()
    # контраст: без AppContainer (разработка, «неполная») процесс всё это может: отказ в полной изоляции не случайность
    stop2 = threading.Event()
    level2, res2 = asyncio.run(run_incomplete(data_dir, tmp_path, args))
    assert level2 == "incomplete"
    assert res2["read_outside_file_python"]["allowed"] is True and res2["write_outside_file_python"]["allowed"] is True
    assert res2["spawn_process"]["allowed"] is False  # Job Object запрещает порождать процессы и без AppContainer
    srv.close()


async def run_incomplete(data_dir, tmp_path, args):
    w = Worker(data_dir / "no_runtime", tmp_path / "tables_inc2", require_full=False, allow_build=False, memory_mb=1024)
    await w.start()
    try:
        return w.isolation.level, await w.call("selftest", timeout=120, **{**args, "alloc_mb": 200})
    finally:
        await w.stop()


def test_installed_program_refuses_incomplete_isolation(tmp_path):
    async def go():
        w = Worker(tmp_path / "data", tmp_path / "tables", require_full=True, allow_build=False)
        with pytest.raises(IsolationRefused):
            await w.start()

    asyncio.run(go())
    assert not list((tmp_path / "data" / "sessions").glob("*"))


def test_killed_parent_leaves_nothing_after_cleanup(tmp_path, data_dir):
    """Программу убили, профиль остался в реестре: следующий запуск убирает профиль и права."""
    from analyst.local import winsandbox as ws

    sb = ws.Sandbox(rw_dirs=[tmp_path], ro_dirs=[], data_dir=tmp_path / "reg")
    sb._create_profile()
    sb.grant(tmp_path, "M")
    sb._register()
    name = sb.name
    assert (Path(os.environ["LOCALAPPDATA"]) / "Packages" / name.lower()).exists()
    reg = tmp_path / "reg" / "profiles" / f"{name}.json"
    data = json.loads(reg.read_text())
    data["pid"] = 99999999  # такого процесса нет: родитель «убит»
    reg.write_text(json.dumps(data))
    assert ws.cleanup_orphans(tmp_path / "reg") == [name]
    assert not (Path(os.environ["LOCALAPPDATA"]) / "Packages" / name.lower()).exists()


def test_cleanup_orphans_leaves_live_sessions_of_other_processes(tmp_path):
    """Две открытые программы на одном компьютере: уборка одной не трогает живой сеанс другой, но убирает след мёртвой."""
    from analyst.local import winsandbox as ws

    data = tmp_path / "data"
    live_dir, dead_dir = tmp_path / "live_sess", tmp_path / "dead_sess"
    live_dir.mkdir()
    dead_dir.mkdir()
    # «другая программа»: настоящий живой процесс, создавший профиль и запись
    code = (
        "import sys, time, pathlib\n"
        "sys.path.insert(0, 'src')\n"
        "from analyst.local import winsandbox as ws\n"
        "sb = ws.Sandbox(rw_dirs=[], ro_dirs=[], data_dir=pathlib.Path(sys.argv[1]))\n"
        "sb.extra_cleanup.append(pathlib.Path(sys.argv[2]))\n"
        "sb._create_profile(); sb.grant(pathlib.Path(sys.argv[2]), 'M')\n"
        "print(sb.name, flush=True)\n"
        "sys.stdin.readline()\n"
        "sb.close()\n"
    )
    import subprocess
    import sys as _sys

    other = subprocess.Popen([_sys.executable, "-c", code, str(data), str(live_dir)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                             cwd=str(Path(__file__).resolve().parents[2]))
    try:
        live_name = other.stdout.readline().strip()
        assert live_name.startswith("Provenum.")
        dead = ws.Sandbox(rw_dirs=[], ro_dirs=[], data_dir=data)
        dead.extra_cleanup.append(dead_dir)
        dead._create_profile()
        dead.grant(dead_dir, "M")
        rec = data / "profiles" / f"{dead.name}.json"
        info = json.loads(rec.read_text(encoding="utf8"))
        info["pid"] = 99999999  # владелец мёртв
        rec.write_text(json.dumps(info), encoding="utf8")
        removed = ws.cleanup_orphans(data)
        assert removed == [dead.name] and not dead_dir.exists()
        assert live_dir.exists() and (data / "profiles" / f"{live_name}.json").exists()
        assert (Path(os.environ["LOCALAPPDATA"]) / "Packages" / live_name.lower()).exists()  # профиль живой программы цел
        # и номер процесса, занятый уже другим процессом (повторное использование), не спасает запись мёртвой программы
        info2 = json.loads((data / "profiles" / f"{live_name}.json").read_text(encoding="utf8"))
        assert info2["started"]
    finally:
        other.communicate("\n", timeout=60)
    assert ws.cleanup_orphans(data) == [] and not list((data / "profiles").glob("*.json"))
