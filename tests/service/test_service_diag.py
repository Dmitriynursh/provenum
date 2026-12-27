"""0.3.0, технический журнал: только закрытый список полей; метки из чужих данных не попадают ни в файлы журнала, ни в отчёт."""

from __future__ import annotations

import asyncio
import io
import json
import os
import uuid
from pathlib import Path

import pytest
from pg_support import drop_rights_db, make_rights_db, pg_info, sql_as_admin
from svc_client import RpcFailure, Service
from test_service_files import spec, write_csv

from analyst.service import diag
from analyst.service.paths import AppPaths
from analyst.service.rpc import LOADED, REGISTRY, Context, Method, Server
from analyst.service.schema import obj

ALLOWED = set(diag.FIELDS)


def logs_of(root: Path) -> Path:
    return root / "appdata" / "logs"


def log_text(root: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in sorted(logs_of(root).glob("*")) if p.is_file())


def records(root: Path) -> list[dict]:
    out = []
    for p in sorted(logs_of(root).glob("service*.log")):
        out += [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    return out


# --- без процесса: что пишется и что нет ---------------------------------------------------------------------------


@pytest.fixture
def ctx(tmp_path):
    out = io.BytesIO()
    LOADED.set()  # в этом процессе команды подключает сам тест
    c = Context(AppPaths(tmp_path / "appdata", tmp_path / "docs"), out)
    yield c
    diag._dir = None  # noqa: SLF001


def call(ctx: Context, method: str, params: dict | None = None) -> dict:
    out = ctx._out  # noqa: SLF001
    out.seek(0)
    out.truncate()
    asyncio.run(Server(ctx).handle(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, ensure_ascii=False).encode()))
    return json.loads(out.getvalue())


def test_exception_text_and_unknown_command_never_reach_the_log(ctx, tmp_path):
    async def boom(c: Context, p: dict):
        raise RuntimeError("zqmark secret value in message /home/zqmark/file.csv")

    REGISTRY["test.boom"] = Method("test.boom", boom, obj({}, {"text": str}))
    try:
        got = call(ctx, "test.boom", {"text": "zqmark question text"})
        assert got["error"]["data"]["code"] == "internal"
        call(ctx, "zqmark.unknown_command", {"x": "zqmark"})
    finally:
        REGISTRY.pop("test.boom", None)
    text = log_text(tmp_path)
    assert "zqmark" not in text
    recs = records(tmp_path)
    boom_rec = next(r for r in recs if r.get("cmd") == "test.boom")
    assert boom_rec["code"] == "internal" and boom_rec["exc"] == "RuntimeError" and boom_rec["at"].startswith("test_service_diag.py:")
    assert set(boom_rec) <= ALLOWED
    unknown = [r for r in recs if r["ev"] == "call" and r["code"] == "unknown_method"]
    assert unknown and "cmd" not in unknown[0]  # имя неизвестной команды не пишется


def test_only_closed_fields_and_kinds_pass(ctx, tmp_path):
    diag.record("call", cmd="project.open", ms=5, code="ok", extra="zqmark", path="C:/zqmark", q=2, qms=7, n={"tables": 1234, "rows": 99, "zqmark": 1})
    diag.record("call", cmd="Zq Mark; drop", ms="zqmark", code="zqmark", exc="not a class zqmark", at="C:/zqmark/x.py:1", state="zqmark")
    diag.record("zqmark")
    text = log_text(tmp_path)
    assert "zqmark" not in text
    recs = [r for r in records(tmp_path) if r["ev"] == "call"]
    assert recs[0]["n"] == {"tables": 1000, "rows": 10}  # порядком, не точным числом
    assert recs[0]["code"] == "ok" and recs[1]["code"] == "other" and "cmd" not in recs[1] and "exc" not in recs[1] and "at" not in recs[1]


def test_log_failure_does_not_break_work(ctx, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("файл вместо папки", encoding="utf-8")
    diag._dir = blocker / "logs"  # noqa: SLF001 - писать некуда
    got = call(ctx, "app.info")
    assert "result" in got and got["result"]["version"]
    diag.record("call", cmd="app.info", ms=1, code="ok")  # молча
    diag.configure(blocker / "logs")  # папку не создать: тоже не ошибка
    diag.record("call", cmd="app.info", ms=1, code="ok")


def test_up_to_three_files_of_one_megabyte(ctx, tmp_path):
    for i in range(30000):
        diag.record("call", cmd="project.open", ms=i % 5000, code="ok", exc="RuntimeError", at="rpc.py:123", q=i, qms=i, n={"rows": i, "tables": i})
    files = sorted(logs_of(tmp_path).glob("service*.log"))
    assert 2 <= len(files) <= 3 and all(f.stat().st_size <= diag.MAX_BYTES for f in files)
    assert not (logs_of(tmp_path) / "service.3.log").exists()


def test_client_takes_class_and_place_only(ctx, tmp_path):
    assert diag.client("screen", "TypeError", r"C:\Users\zqmark\app\assets\index-ab12.js:10:20")
    assert diag.client("promise", "Error: zqmark value 12345", "http://zqmark.local/a.js:1:2")
    assert diag.client("core", "Error", "zqmark stack text with spaces")
    assert not diag.client("zqmark", "Error", "a.js:1:1")
    text = log_text(tmp_path)
    assert "zqmark" not in text and "Users" not in text and "http" not in text
    c = [r for r in records(tmp_path) if r["ev"] == "client"]
    assert c[0]["exc"] == "TypeError" and c[0]["at"] == "index-ab12.js:10:20" and c[0]["kind"] == "screen"
    assert "exc" not in c[1] and c[1]["at"] == "a.js:1:2" and "at" not in c[2] and set(c[2]) <= ALLOWED


def test_report_adds_only_listed_fields_even_if_the_file_was_tampered(ctx, tmp_path):
    diag.record("call", cmd="project.open", ms=3, code="ok")
    p = logs_of(tmp_path) / "service.log"
    p.write_text(p.read_text(encoding="utf-8") + json.dumps({"t": "2026-01-01T00:00:00.000Z", "ev": "call", "cmd": "x.y", "secret": "zqmark", "ms": 1}) + "\n", encoding="utf-8")
    text = diag.report(lambda key, **kw: key)["text"]
    assert "zqmark" not in text and "project.open" in text


def test_fault_file_has_code_places_only_in_report(ctx, tmp_path):
    (logs_of(tmp_path) / diag.FAULT).write_text(
        'Fatal Python error: Segmentation fault\n\nCurrent thread 0x1 (most recent call first):\n  File "C:\\Users\\zqmark\\app\\analyst\\service\\rpc.py", line 120 in handle\n', encoding="utf-8")
    text = diag.report(lambda key, **kw: key)["text"]
    assert "rpc.py:120 handle" in text and "zqmark" not in text and "Users" not in text


# --- служба целиком ---------------------------------------------------------------------------------------------------


def test_start_stop_state_and_unclean_stop(tmp_path):
    s = Service(tmp_path)
    try:
        s.call("app.info")
        assert (logs_of(tmp_path) / diag.FAULT).exists()  # места падения процесса пишутся в отдельный файл
        s.kill()  # остановка без «до свидания»
        s.restart()
        s.call("app.info")
        s.close()
        states = [(r["ev"], r.get("state")) for r in records(tmp_path) if r["ev"] in ("start", "stop")]
        assert states == [("start", "ok"), ("start", "prev_unclean"), ("stop", "clean")]
        rep = Service(tmp_path)
        try:
            text = rep.call("diag.report")["text"]
        finally:
            rep.close()
        assert "prev_unclean" in text
    finally:
        s.close()


def test_save_writes_exactly_the_report_text_where_the_person_chose(tmp_path):
    s = Service(tmp_path)
    try:
        s.call("app.info")
        got = s.call("diag.report")
        assert got["suggestedName"].startswith("provenum-diag-") and got["suggestedName"].endswith(".txt")
        target = tmp_path / "выбрано" / got["suggestedName"]
        with pytest.raises(RpcFailure) as e:
            s.op("diag.save", {"path": str(target)})  # папки нет
        assert e.value.code == "bad_path"
        target.parent.mkdir()
        assert s.op("diag.save", {"path": str(target)}) == {"path": str(target)}
        saved = target.read_text(encoding="utf-8")
        again = s.call("diag.report")["text"]
        assert saved.splitlines()[:2] == again.splitlines()[:2] and saved.rstrip().endswith(again.rstrip().splitlines()[-1])
        assert "никуда не отправляет" in saved
        s.call("diag.client", {"kind": "screen", "name": "RangeError", "where": "main.js:3:4"})
        assert any(r["ev"] == "client" and r["exc"] == "RangeError" for r in records(tmp_path))
        with pytest.raises(RpcFailure) as e:
            s.call("diag.client", {"kind": "screen", "name": "E", "where": "a.js:1", "message": "zqmark"})  # лишнее поле: отказ
        assert e.value.code == "bad_request"
    finally:
        s.close()


@pytest.fixture(scope="module")
def labeled_db():
    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    label = "zq" + uuid.uuid4().hex[:8]
    db, role, password = make_rights_db(info, label)
    sql_as_admin(info, db, f'create table public.{label}_tbl ({label}_col int, {label}_txt text)', f"insert into public.{label}_tbl values (1, '{label}_value')",
                 f'grant select on public.{label}_tbl to "{role}"', "analyze")
    yield info, label, db, role, password
    drop_rights_db(info, db, role)


def test_labels_in_every_place_never_reach_log_or_report(tmp_path, labeled_db):
    info, label, db, role, password = labeled_db
    s = Service(tmp_path / f"{label}_root")
    root = tmp_path / f"{label}_root"
    try:
        proj = s.op("project.create", {"name": f"{label}_project", "parent": str(root / f"{label}_docs"), "timezone": "Asia/Almaty"}, op_id=f"{label}-op")["path"]
        pg = {"host": info["host"], "port": int(info["port"]), "database": db, "user": role, "ssl": "disable"}
        s.op("source.connect", {"project": proj, "name": f"{label}_source", "pg": pg, "password": password, "tables": [], "trustExtensions": [], "acceptWarnings": True})
        sid = next(x["id"] for x in s.call("project.open", {"path": proj})["sources"])
        s.call("table.list", {"project": proj, "search": f"{label}_col"})
        s.call("table.rows", {"project": proj, "source": sid, "table": f"public.{label}_tbl", "limit": 10})
        with pytest.raises(RpcFailure):
            s.call("table.rows", {"project": proj, "source": sid, "table": f"public.{label}_missing", "limit": 10})
        s.call("source.grant", {"project": proj, "source": sid})
        a = s.op("analysis.create", {"project": proj, "title": f"{label}_analysis"})
        sql = f"select {label}_col as {label}_alias, {label}_txt from public.{label}_tbl where {label}_txt = '{label}_value'"
        s.op("step.save", {"project": proj, "analysis": a["id"], "step": {"kind": "sql", "title": f"{label}_step", "source": sid, "sql": sql}})
        s.op("step.save", {"project": proj, "analysis": a["id"], "step": {"kind": "sql", "title": f"{label}_bad", "source": sid, "sql": f"select * from public.{label}_nothing"}})
        assert "error" not in s.job(s.op("step.run", {"project": proj, "analysis": a["id"]})["job"], 120)
        s.job(s.op("knowledge.scan", {"project": proj, "source": sid, "tables": [f"public.{label}_tbl"]})["job"], 180)
        s.raw(f"{label}.method", {"x": label})
        s.raw("agent.start", {"project": proj, "analysis": a["id"], "text": f"{label} question", "mode": "ask", "attach": [], "opId": f"{label}-agent"})
        s.call("diag.client", {"kind": "core", "name": f"Error: {label} text", "where": f"C:\\Users\\{label}\\x.js:1:2"})
        csv = write_csv(root / f"{label}_file.csv", [f"1;{label}_value;5"], f"id;{label}_col;amount")
        insp = s.call("file.inspect", {"path": str(csv)}, timeout=300)
        s.op("file.import", {"project": proj, **spec(insp, f"{label}_filesrc", {i["id"]: "thousands" for i in insp["issues"] if i["required"]})}, timeout=300)
        s.raw("file.inspect", {"path": str(root / f"{label}_absent.csv")}, timeout=60)
        report = s.call("diag.report")["text"]
        assert any(r.get("q") for r in records(root)), "запросы к источнику считаются"
    finally:
        s.close()
    everything = log_text(root) + "\n" + report
    for mark in (label, password, db, role):
        assert mark not in everything, mark
    for r in records(root):
        assert set(r) <= ALLOWED, r
    assert any(r.get("cmd") == "table.rows" and r.get("n", {}).get("rows") for r in records(root))
