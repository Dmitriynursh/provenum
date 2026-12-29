"""0.6.0: подключения моделей — перенос настройки 0.5.0, несколько подключений, смена модели, список, ключи. Живых вызовов нет."""

from __future__ import annotations

import http.server
import json
import threading

import pytest
from svc_client import RpcFailure, Service

OLD = {"provider": "openai_compat", "model": "qwen", "baseUrl": "http://127.0.0.1:9/v1", "turnLimit": "1", "monthLimit": "7", "price": None, "tested": True}


class Models:
    """Заглушка поставщика: список моделей и короткий ответ; запоминает ключи."""

    def __init__(self) -> None:
        self.keys: list = []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def reply(self, body):
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                outer.keys.append(self.headers.get("authorization"))
                self.reply({"data": [{"id": "m1"}, {"id": "m2"}]})

            def do_POST(self):  # noqa: N802
                outer.keys.append(self.headers.get("authorization"))
                self.rfile.read(int(self.headers["content-length"]))
                self.reply({"choices": [{"message": {"content": "готов"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"


@pytest.fixture
def world(tmp_path):
    stubs, svcs = [], []

    def make(old=None, keys=None):
        if old:
            (tmp_path / "appdata").mkdir(parents=True, exist_ok=True)
            (tmp_path / "appdata" / "model.json").write_text(json.dumps(old), encoding="utf-8")
        if keys:
            (tmp_path / "secrets").mkdir(parents=True, exist_ok=True)
            (tmp_path / "secrets" / "store.json").write_text(json.dumps(keys), encoding="utf-8")
        svcs.append(Service(tmp_path))
        stubs.append(Models())
        return svcs[-1], stubs[-1]

    yield make
    for s in svcs:
        s.close()
    for s in stubs:
        s.server.shutdown()
        s.server.server_close()


def test_settings_of_050_move_by_themselves(world):
    svc, _ = world({**OLD, "provider": "anthropic", "model": "claude-sonnet-5-5", "baseUrl": None}, {"model:key": "OLD-KEY"})
    st = svc.call("model.status")
    assert st["configured"] and st["tested"] and st["model"] == "claude-sonnet-5-5" and st["turnLimit"] == "1" and st["active"] == {"connection": "main", "model": "claude-sonnet-5-5"}
    assert st["connections"][0]["kind"] == "anthropic" and st["connections"][0]["hasKey"] and "OLD-KEY" not in json.dumps(st)
    st = svc.op("model.limits", {"turnLimit": "2", "monthLimit": "9"})
    assert st["turnLimit"] == "2" and st["configured"]


@pytest.mark.parametrize("url, kind, missing", [("http://127.0.0.1:9/v1", "local", []), ("https://llm.example/v1", "custom", ["price"])])
def test_old_compatible_server_gets_the_right_kind(world, url, kind, missing):
    svc, _ = world({**OLD, "baseUrl": url})
    st = svc.call("model.status")
    assert st["connections"][0]["kind"] == kind and st["missing"] == missing


def test_two_connections_switch_and_remove(world):
    svc, stub = world(OLD)
    st = svc.op("model.save", {"kind": "local", "name": "Мой", "baseUrl": stub.url, "key": "K2", "models": [{"id": "m1"}, {"id": "m2"}]})
    new = st["connections"][1]["id"]
    assert st["active"]["connection"] == "main" and st["connections"][1]["models"][0]["price"] == {"input": "0", "cached": "0", "output": "0"}
    st = svc.call("model.test", {"connection": new, "model": "m2"})
    assert stub.keys == ["Bearer K2"] and [m["tested"] for m in st["connections"][1]["models"]] == [False, True] and st["active"]["connection"] == "main"
    st = svc.op("model.use", {"connection": new, "model": "m2"})
    assert (st["model"], st["tested"], st["configured"]) == ("m2", True, True)
    with pytest.raises(RpcFailure):
        svc.op("model.use", {"connection": new, "model": "нет"})
    # правка без ключа его не теряет, проверка остаётся; убранная действующая модель сменяется оставшейся
    st = svc.op("model.save", {"id": new, "kind": "local", "baseUrl": stub.url, "models": [{"id": "m1"}]})
    assert st["connections"][1]["hasKey"] and st["model"] == "m1"
    st = svc.op("model.remove", {"connection": new})
    assert st["active"] == {"connection": "main", "model": "qwen"} and len(st["connections"]) == 1
    st = svc.op("model.remove", {"connection": "main"})
    assert st["configured"] is False and st["missing"] == ["model"] and st["active"] is None


def test_saved_key_never_goes_to_another_address(world):
    svc, stub = world()
    other = Models()
    price = {"input": "1", "cached": "1", "output": "1"}
    st = svc.op("model.save", {"kind": "custom", "baseUrl": stub.url, "key": "K1", "models": [{"id": "m1", "price": price}]})
    cid = st["connections"][0]["id"]
    try:
        assert [m["id"] for m in svc.call("model.list", {"id": cid, "kind": "custom", "baseUrl": stub.url})["models"]] == ["m1", "m2"] and stub.keys == ["Bearer K1"]
        svc.call("model.list", {"id": cid, "kind": "custom", "baseUrl": other.url})
        assert other.keys == [None]
        with pytest.raises(RpcFailure, match="ключ заново"):
            svc.op("model.save", {"id": cid, "kind": "custom", "baseUrl": other.url, "models": [{"id": "m1", "price": price}]})
        svc.op("model.save", {"id": cid, "kind": "custom", "baseUrl": other.url, "key": "K9", "models": [{"id": "m1", "price": price}]})
        svc.call("model.test")
        assert other.keys == [None, "Bearer K9"]
    finally:
        other.server.shutdown()
        other.server.server_close()


@pytest.mark.parametrize("over", [{"kind": "local", "baseUrl": "http://10.1.1.1/v1"}, {"kind": "custom", "baseUrl": ""}, {"kind": "custom", "baseUrl": "https://u:p@x.example/v1"},
                                  {"kind": "custom", "baseUrl": "ftp://x"}, {"models": []}, {"models": [{"id": "a"}, {"id": " a"}]}, {"models": [{"id": "a", "price": {"input": "-1", "cached": "0", "output": "0"}}]}])
def test_bad_connections_are_refused(world, over):
    svc, _ = world()
    r = svc.raw("model.save", {"kind": "anthropic", "models": [{"id": "claude-sonnet-5-5"}], "opId": "x", **over})
    assert r["error"]["data"]["code"] == "bad_request" and svc.call("model.status")["connections"] == []


def test_known_provider_needs_only_a_key(world):
    svc, _ = world()
    st = svc.op("model.save", {"kind": "deepseek", "models": [{"id": "deepseek-flash"}]})
    assert st["missing"] == ["key"] and st["price"]["output"] == "1.20"
    st = svc.op("model.save", {"id": st["connections"][0]["id"], "kind": "deepseek", "key": "K", "models": [{"id": "deepseek-flash"}]})
    assert st["configured"] is True
