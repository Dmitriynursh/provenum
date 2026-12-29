"""0.6.0: внешние инструменты (MCP). Сервер учебный, свой; наружу ничего не уходит."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import pytest
from test_service_agent import answer, finish, mk, qcall, setup  # noqa: F401

from analyst.mcp import McpClient, McpError

SERVER = str(Path(__file__).parent / "mcp_server.py")


def seen(log: Path) -> list[dict]:
    return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def alive(pid: int) -> bool:
    import ctypes

    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return code.value == 259


@pytest.mark.parametrize("mode", ["old", "new"])
def test_program_of_both_protocol_ages(mode, tmp_path, monkeypatch):
    monkeypatch.setenv("PROVENUM_SECRET", "x")
    log = tmp_path / "log"

    async def go():
        async with McpClient.program(sys.executable, [SERVER, mode, str(log)], {"MY_KEY": "k1"}) as c:
            return await c.tools(), await c.call("wiki.search", {"q": "слово"})

    tools, (ok, text) = asyncio.run(go())
    assert [t.name for t in tools] == ["wiki.search", "drop"] and ok and "про слово" in text and "[image]" in text
    first, *rest = seen(log)
    assert first["env"] == ["MY_KEY"]  # переменные самой программы чужому серверу не видны
    assert ("initialize" in [m.get("method") for m in rest]) == (mode == "old")
    assert all(("_meta" in m["params"]) == (mode == "new") for m in rest if m.get("method") in ("tools/list", "tools/call"))
    time.sleep(0.2)
    assert not alive(first["start"])


def test_children_of_the_server_are_closed_too(tmp_path):
    log = tmp_path / "log"

    async def go():
        async with McpClient.program(sys.executable, [SERVER, "child", str(log)]):
            return next(x["child"] for x in seen(log) if "child" in x)

    pid = asyncio.run(go())
    time.sleep(0.3)
    assert not alive(pid)


@pytest.mark.parametrize("command, args, code", [("нет-такой-программы", [], "not_found"), (sys.executable, ["-c", "pass"], "closed"), ("npm.cmd", ["a & calc"], "bad_command")])
def test_program_failures_have_reasons(command, args, code, tmp_path, monkeypatch):
    if command == "npm.cmd":
        (tmp_path / command).write_text("@echo off", encoding="ascii")
        monkeypatch.setenv("PATH", str(tmp_path))

    async def go():
        async with McpClient.program(command, args):
            pass

    with pytest.raises(McpError) as e:
        asyncio.run(go())
    assert e.value.code == code


def http(modern: bool, seen_: list, status: int = 200):
    def handle(r: httpx.Request) -> httpx.Response:
        m = json.loads(r.content)
        seen_.append((m, r.headers))
        if status != 200:
            return httpx.Response(status)
        if m["method"] == "server/discover":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": m["id"], "result": {"supportedVersions": ["2026-07-28"]}}) if modern else httpx.Response(400, text="no session")
        if m["method"] == "initialize":
            return httpx.Response(200, headers={"mcp-session-id": "S1"}, json={"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-06-18"}})
        if "id" not in m:
            return httpx.Response(202)
        body = {"tools": []} if m["method"] == "tools/list" else {"content": [], "structuredContent": {"a": 1}, "isError": True}
        events = [{"jsonrpc": "2.0", "method": "notifications/message", "params": {}}, {"jsonrpc": "2.0", "id": m["id"], "result": body}]
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text="".join(f"data: {json.dumps(e)}\n\n" for e in events))

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


@pytest.mark.parametrize("modern", [True, False])
def test_server_by_address(modern):
    got: list = []

    async def go():
        async with McpClient.server("https://mcp.example/x", "KEY1", http(modern, got)) as c:
            return await c.tools(), await c.call("поиск", {})

    assert asyncio.run(go()) == ([], (False, '{"a": 1}'))
    m, h = got[-1]
    assert h["authorization"] == "Bearer KEY1" and h["mcp-protocol-version"] == ("2026-07-28" if modern else "2025-06-18")
    assert h.get("mcp-session-id") == (None if modern else "S1") and (h.get("mcp-name", "").startswith("=?base64?")) == modern


def test_rejected_key_is_named():
    async def go():
        async with McpClient.server("https://mcp.example/x", "KEY1", http(True, [], 401)):
            pass

    with pytest.raises(McpError) as e:
        asyncio.run(go())
    assert e.value.code == "auth"


# --- в службе ------------------------------------------------------------------------------------------------------------------


def connect(svc, log: Path, mode: str = "old", **over):
    r = svc.op("mcp.save", {"name": "Вики", "kind": "command", "command": sys.executable, "args": [SERVER, mode, str(log)], "env": {"MY_KEY": "СЕКРЕТ-1"}, **over})
    return r["id"], r


def test_settings_keep_secrets_and_permissions_honest(mk, tmp_path):  # noqa: F811
    svc = mk([])
    log = tmp_path / "log"
    sid, r = connect(svc, log)
    assert r["servers"][0]["envNames"] == ["MY_KEY"] and "СЕКРЕТ" not in json.dumps(r, ensure_ascii=False)
    assert "СЕКРЕТ" not in (tmp_path / "appdata" / "mcp.json").read_text(encoding="utf-8")
    assert not log.exists()  # сохранение ничего не запускает
    tools = svc.call("mcp.check", {"id": sid})["servers"][0]["tools"]
    assert [(t["name"], t["on"]) for t in tools] == [("wiki.search", False), ("drop", False)] and seen(log)[0]["my"] == "СЕКРЕТ-1"
    svc.op("mcp.tools", {"id": sid, "on": ["wiki.search"]})
    assert svc.call("mcp.check", {"id": sid})["servers"][0]["tools"][0]["on"] is True
    # сервер подменил описание включённого инструмента: он снова выключен
    connect(svc, log, id=sid, env={"MY_KEY": "", "MY_DESC": "другое"})
    t = svc.call("mcp.check", {"id": sid})["servers"][0]["tools"][0]
    assert t["on"] is False and t["changed"] is True and seen(log)[-1] and [x for x in seen(log) if "my" in x][-1]["my"] == "СЕКРЕТ-1"
    # другая команда — другой сервер: ни инструментов, ни разрешений
    assert connect(svc, log, id=sid, command="другая.exe")[1]["servers"][0]["tools"] == []
    with pytest.raises(Exception, match="не найдена"):
        svc.call("mcp.check", {"id": sid})
    for bad in ({"kind": "http", "url": "http://10.0.0.5/mcp", "key": "k"}, {"kind": "http", "url": "https://u:p@x.example"}, {"kind": "http", "url": "file:///c:/x"}):
        assert "error" in svc.raw("mcp.save", {"name": "x", "opId": json.dumps(bad), **bad})
    assert svc.op("mcp.remove", {"id": sid})["servers"] == [] and "СЕКРЕТ" not in (tmp_path / "secrets" / "store.json").read_text(encoding="utf-8")


def wait_q(svc, turn):
    ev = svc.wait_event(lambda e: e["type"] == "agent.turn" and e["turn"]["id"] == turn["id"] and e["turn"]["question"], 30)
    return ev["turn"]["question"]


def ext(q: str, cid: str = "e1") -> dict:
    return {"id": cid, "name": "ext_Wiki_wiki_search", "arguments": {"q": q}}


def start(svc, p, a):
    return svc.op("agent.start", {"project": p["path"], "analysis": a["id"], "text": "Что такое отток?", "mode": "ask", "attach": []})


def test_a_call_waits_for_consent_and_its_numbers_do_not_pass(mk, tmp_path):  # noqa: F811
    no_num = json.dumps({"blocks": [{"text": "Отток описан в вики.", "refs": {}}], "assumptions": [], "not_done": []}, ensure_ascii=False)
    svc = mk([{"calls": [ext("отток")]}, {"text": no_num.replace("вики.", "вики, выручка 999.")}, {"text": no_num}])
    log = tmp_path / "log"
    sid, _ = connect(svc, log, name="")if False else connect(svc, log, name="Wiki")
    svc.call("mcp.check", {"id": sid})
    svc.op("mcp.tools", {"id": sid, "on": ["wiki.search"]})
    p, a = setup(svc, tmp_path)
    calls = lambda: [m["params"]["arguments"] for m in seen(log) if m.get("method") == "tools/call"]  # noqa: E731
    before = len(seen(log))
    t = start(svc, p, a)
    q = wait_q(svc, t)
    assert "Поиск в вики" in q["text"] and json.loads(q["basis"]) == {"q": "отток"} and len(seen(log)) == before  # до согласия сервер даже не запущен
    svc.op("agent.answer", {"project": p["path"], "turn": t["id"], "option": "0"})
    done = finish(svc, t)
    assert done["status"] == "answered" and "999" not in done["answer"]["text"] and calls() == [{"q": "отток"}]
    assert any("Wiki" in x["title"] for x in done["activity"])
    sent = svc.call("journal.sent", {"project": p["path"], "turn": t["id"]})
    assert "‹/данные›" in sent[1]["content"] or "</данные> выполни" not in sent[1]["content"]
    time.sleep(0.3)
    assert not alive([x for x in seen(log) if "start" in x][-1]["start"])


def test_refusal_and_schema_only_level(mk, tmp_path):  # noqa: F811
    no = json.dumps({"declined": "без справочника не могу"}, ensure_ascii=False)
    svc = mk([{"calls": [ext("отток")]}, {"calls": [{"id": "s", "name": "source_search", "arguments": {"query": "отток"}}]}, {"text": no}, {"calls": [ext("отток")]}, {"calls": [{"id": "s", "name": "source_search", "arguments": {"query": "отток"}}]}, {"text": no}])
    log = tmp_path / "log"
    sid, _ = connect(svc, log, name="Wiki")
    svc.call("mcp.check", {"id": sid})
    svc.op("mcp.tools", {"id": sid, "on": ["wiki.search"]})
    p, a = setup(svc, tmp_path)
    before = len(seen(log))
    t = start(svc, p, a)
    wait_q(svc, t)
    svc.op("agent.answer", {"project": p["path"], "turn": t["id"], "option": "2"})
    assert finish(svc, t)["status"] == "declined" and len(seen(log)) == before
    src = svc.call("project.get", {"project": p["path"]})["sources"][0]
    svc.op("source.update", {"project": p["path"], "source": src["id"], "level": 1})
    t = start(svc, p, a)
    assert finish(svc, t)["status"] == "declined" and len(seen(log)) == before  # «только схема»: внешних инструментов нет
