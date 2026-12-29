"""Сертификаты: системное хранилище, набор certifi не используется, проверка сертификата и имени узла полная. В сеть не ходим."""

from __future__ import annotations

import asyncio
import os
import ssl
import subprocess
import sys
from pathlib import Path

import pytest

from analyst.models.wire import new_client

SRC = str(Path(__file__).resolve().parents[2] / "src")


def _verify_context(client) -> ssl.SSLContext:
    pool = client._transport._pool
    return pool._ssl_context


def test_client_context_is_strict_and_from_the_standard_library():
    client = new_client()
    ctx = _verify_context(client)
    ref = ssl.create_default_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    assert ctx.options == ref.options and ctx.minimum_version == ref.minimum_version


def test_client_works_without_the_certifi_package():
    """Пакета certifi нет (в сборку он не входит): клиент создаётся, запрос проходит, взять набор certifi нельзя."""
    code = r'''
import asyncio, sys
class NoCertifi:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] == "certifi": raise ModuleNotFoundError(name)
sys.meta_path.insert(0, NoCertifi())
from analyst.models.wire import new_client
async def main():
    async def handle(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\nConnection: close\r\n\r\n{\"ok\":true}\n")
        await writer.drain(); writer.close()
    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with new_client() as client:
        r = await client.post(f"http://127.0.0.1:{port}/v1", content=b"{}")
        assert r.status_code == 200 and r.json() == {"ok": True}
    server.close()
    import certifi
    try: certifi.where()
    except RuntimeError: print("ok")
asyncio.run(main())
'''
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": SRC}, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr[-800:]


def test_gateway_default_client_comes_from_new_client(monkeypatch):
    from analyst.contracts import ToolSpec
    from analyst.models import AnthropicGateway, Secret, wire

    created = []
    original = wire.new_client

    def spy(url=""):
        c = original(url)
        created.append(c)
        return c

    monkeypatch.setattr(wire, "new_client", spy)

    class Sink:
        def append(self, kind, **data):
            return 1

    gw = AnthropicGateway("claude-sonnet-5-5", key=lambda: Secret("sk-test-123456"), base_url="http://127.0.0.1:9")
    gw.bind(Sink())
    with pytest.raises(Exception):  # сервера нет: важно, что клиент создан нашим способом
        asyncio.run(gw.complete("s", [{"role": "user", "content": "в"}], [ToolSpec("t", "d", {"type": "object"})]))
    assert len(created) == 1
    assert _verify_context(created[0]).check_hostname is True
