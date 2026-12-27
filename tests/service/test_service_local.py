"""Местные шаги: граф зависимостей, выполнение в закрытом процессе, «устарел», наследование скрытия."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from pg_support import pg_cfg, pg_info
from svc_client import Service

pytestmark = pytest.mark.skipif(os.name != "nt", reason="расчёты по файлам: Windows")


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


def test_pg_result_feeds_a_local_step_stale_propagates_and_hiding_is_inherited(svc, tmp_path):
    info = pg_info()
    proj = svc.op("project.create", {"name": "Цепочка", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    svc.op("source.update", {"project": proj["path"], "source": "база", "hidden": ["public.orders.total_amount"]})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Цепочка"})
    save = lambda **s: svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": s})  # noqa: E731
    save(kind="sql", title="Orders", source="база", sql="SELECT order_id, total_amount AS amount FROM public.orders")
    got = save(kind="sql", title="Doubled", source="local", sql="SELECT order_id, amount * 2 AS twice FROM orders")
    assert [s["name"] for s in got["steps"]] == ["orders", "doubled"]

    def run(step=None):
        job = svc.op("step.run", {"project": proj["path"], "analysis": a["id"], **({"step": step} if step else {})})["job"]
        done = svc.job(job, 240)
        assert "error" not in done, done
        return svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})

    first = run("s2")  # запуск местного шага сначала выполняет устаревшую зависимость
    s1, s2 = first["steps"]
    assert s1["result"] and s2["result"] and s2["result"]["rows"] == s1["result"]["rows"] and not s1["stale"] and not s2["stale"]
    assert s2["result"]["ref"].startswith("local:")
    runs = Path(proj["path"]) / ".local" / "runs" / a["id"]
    r1, r2 = (json.loads((runs / f"{s}.json").read_text(encoding="utf-8")) for s in ("s1", "s2"))
    assert r1["hidden"] == ["amount"] and r2["hidden"] == ["twice"]  # скрытие прошло через шаг и производную колонку
    page = svc.call("result.page", {"project": proj["path"], "ref": s2["result"]["ref"], "offset": 0, "limit": 3})
    assert len(page["rows"]) == 3
    # зависимость перезапущена: местный шаг устарел без правки
    again = run("s1")
    assert again["steps"][0]["stale"] is False and again["steps"][1]["stale"] is True
    assert run()["steps"][1]["stale"] is False
