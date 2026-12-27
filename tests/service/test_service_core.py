"""Каркас службы через настоящий stdin и stdout: схема, коды отказов, opId, события, задания, stderr."""

from __future__ import annotations

import json

import pytest
from svc_client import RpcFailure, Service


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


def test_app_info_and_settings(svc):
    info = svc.call("app.info")
    assert info["version"] and info["settings"]["language"] in ("ru", "en") and info["projects"] == []
    assert info["model"]["configured"] is False
    s = svc.op("app.settings", {"language": "en", "theme": "dark"})
    want = {"language": "en", "theme": "dark", "textSize": "normal", "style": "night", "followDark": False, "zoom": 100}
    assert s == want
    svc.restart()
    assert svc.call("app.info")["settings"] == want


def test_style_and_zoom_are_stored_and_checked(svc):
    s = svc.call("app.info")["settings"]
    assert (s["style"], s["followDark"], s["zoom"]) == ("signal", True, 100)
    want = {"style": "polosa", "followDark": False, "zoom": 90}
    s = svc.op("app.settings", want)
    assert {k: s[k] for k in want} == want
    svc.restart()
    s = svc.call("app.info")["settings"]
    assert {k: s[k] for k in want} == want
    for bad in ({"zoom": 37}, {"style": "neon"}):
        assert svc.raw("app.settings", {**bad, "opId": f"bad-{next(iter(bad))}"})["error"]["data"]["code"] == "bad_request"


def test_unknown_method_and_bad_requests_have_stable_codes(svc):
    assert svc.raw("no.such")["error"]["data"]["code"] == "unknown_method"
    for params in ({"name": "x", "extra": 1, "opId": "a"}, {"opId": "a"}, {"name": 5, "opId": "a"}, {"name": "x"}):
        msg = svc.raw("project.create", params)
        assert msg["error"]["code"] == -32000 and msg["error"]["data"]["code"] == "bad_request", params
        assert msg["error"]["data"]["message"]


def test_broken_input_does_not_stop_the_service(svc):
    svc.send_raw(b"not json\n")
    svc.send_raw(b'{"jsonrpc":"2.0","id":5,"method":"app.info","params":[]}\n')
    assert svc.wait(5)["error"]["data"]["code"] == "bad_request"
    assert svc.call("app.info")["version"]


def test_message_over_8mb_is_refused_and_service_lives(svc):
    svc.send_raw(b'{"jsonrpc":"2.0","id":1,"method":"app.info","params":{"x":"' + b"a" * (8 * 1024 * 1024 + 10) + b'"}}\n')
    assert svc.wait(None, 60)["error"]["data"]["code"] == "too_large"
    assert svc.call("app.info")["version"]


def test_op_id_repeat_returns_the_same_answer_without_second_run(svc, tmp_path):
    a = svc.call("project.create", {"name": "Один", "parent": str(tmp_path / "p"), "timezone": "Asia/Almaty", "opId": "same"})
    b = svc.call("project.create", {"name": "Один", "parent": str(tmp_path / "p"), "timezone": "Asia/Almaty", "opId": "same"})  # без opId дало бы «exists»
    assert a == b
    # и после перезапуска
    svc.restart()
    assert svc.call("project.create", {"name": "Один", "parent": str(tmp_path / "p"), "timezone": "Asia/Almaty", "opId": "same"}) == a
    with pytest.raises(RpcFailure) as e:
        svc.call("project.rename", {"project": a["path"], "name": "Другое", "opId": "same"})
    assert e.value.code == "conflict"


def test_error_answers_are_remembered_too(svc, tmp_path):
    p = {"name": "Два", "parent": str(tmp_path / "p"), "timezone": "Asia/Almaty"}
    svc.call("project.create", {**p, "opId": "first"})
    with pytest.raises(RpcFailure) as e1:
        svc.call("project.create", {**p, "opId": "second"})
    with pytest.raises(RpcFailure) as e2:
        svc.call("project.create", {**p, "opId": "second"})
    assert e1.value.code == e2.value.code == "exists"


def test_concurrent_requests_and_cancel_do_not_wait_in_queue(svc):
    ids = [svc.send("app.info") for _ in range(20)]
    assert all(svc.wait(i)["result"]["version"] for i in ids)
    with pytest.raises(RpcFailure) as e:
        svc.call("job.cancel", {"job": "j-нет"})
    assert e.value.code == "not_found"


def test_stderr_has_no_values_or_secrets(svc, tmp_path):
    secret = "ОЧЕНЬ-СЕКРЕТНОЕ-ЗНАЧЕНИЕ-123"
    svc.raw("project.create", {"name": secret, "parent": str(tmp_path / "p"), "timezone": "Asia/Almaty", "opId": "x", "extra": secret})
    svc.raw("no.such", {"password": secret})
    svc.close()
    err = svc.stderr()
    assert secret not in err and "project.create" in err and "no.such" in err


def test_schema_covers_every_method_of_the_contract():
    """Каждая команда договора types.ts зарегистрирована (иначе окно получит unknown_method)."""
    import re
    from pathlib import Path

    from analyst.service import methods  # noqa: F401
    from analyst.service.rpc import REGISTRY

    ts = (Path(__file__).resolve().parents[2] / "app" / "src" / "api" / "types.ts").read_text(encoding="utf-8")
    block = ts[ts.index("export interface Methods"): ts.index("export type Method")]
    names = set(re.findall(r'^\s*"([a-zA-Z.]+)":', block, flags=re.M))
    assert len(names) >= 55 and names - set(REGISTRY) == set(), sorted(names - set(REGISTRY))
    assert set(REGISTRY) - names == set(), sorted(set(REGISTRY) - names)


def test_computer_zone_maps_windows_names_and_falls_back_to_utc_with_a_mark(monkeypatch):
    from analyst.service.util import computer_timezone

    monkeypatch.setenv("PROVENUM_TEST_WINDOWS_ZONE", "Central Asia Standard Time")
    assert computer_timezone() == ("Asia/Almaty", True)
    monkeypatch.setenv("PROVENUM_TEST_WINDOWS_ZONE", "Выдуманный пояс")
    assert computer_timezone() == ("UTC", False)


def test_app_info_answers_before_the_other_commands_and_they_wait_for_loading(tmp_path):
    svc = Service(tmp_path)
    try:
        svc.call("app.info")
        assert svc.call("model.status")["configured"] is False  # команда из позже подключаемого модуля дожидается загрузки, а не «неизвестна»
    finally:
        svc.close()
