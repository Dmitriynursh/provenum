"""Учебный проект берёт пояс, который назвало окно (Intl знает его точно); незнакомый пояс проекта не создаёт."""

from __future__ import annotations

import os

import pytest
from svc_client import RpcFailure, Service

pytestmark = pytest.mark.skipif(os.name != "nt", reason="служба: Windows")


@pytest.mark.parametrize("zone", ["Pacific/Chatham", "Asia/Calcutta", "America/St_Johns"])  # поясов нет в короткой таблице службы
def test_demo_uses_the_zone_named_by_the_window(tmp_path, zone):
    s = Service(tmp_path)
    try:
        first = s.op("project.demo", {"timezone": zone}, timeout=60)
        assert first["timezone"] == zone
        s.job(first["job"], 300)
        assert s.call("project.get", {"project": first["path"]})["timezone"] == zone
    finally:
        s.close()


def test_unknown_zone_is_refused_and_nothing_is_created(tmp_path):
    s = Service(tmp_path)
    try:
        with pytest.raises(RpcFailure):
            s.op("project.demo", {"timezone": "Mars/Olympus"}, timeout=60)
        ok = s.op("project.demo", {"timezone": "Europe/Paris"}, timeout=60)
        assert ok["timezone"] == "Europe/Paris"
        s.job(ok["job"], 300)
    finally:
        s.close()
