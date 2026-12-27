"""0.3.0, пункты 1–4: удаление, копии и переименование анализов и дашбордов. Отмена возвращает всё вместе с числами."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from svc_client import RpcFailure, Service
from test_service_scope import import_csv

pytestmark = pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")


@pytest.fixture
def env(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = svc.op("project.create", {"name": "Копии", "parent": str(tmp_path / "docs"), "timezone": "UTC"})
        f = tmp_path / "rides.csv"
        f.write_text("station;amount\n" + "".join(f"{'Север' if i % 2 else 'Юг'};{100 + i}\n" for i in range(40)), encoding="utf-8")
        import_csv(svc, proj, f, "rides")
        p = proj["path"]
        a = svc.op("analysis.create", {"project": p, "title": "Поездки"})
        a = svc.op("step.save", {"project": p, "analysis": a["id"], "step": {"kind": "sql", "title": "Всего", "sql": "SELECT count(*) AS n FROM main.rides", "source": "local",
                                                                            "chart": {"type": "number", "y": ["n"]}}})
        svc.job(svc.op("step.run", {"project": p, "analysis": a["id"]})["job"], 180)
        d = svc.op("dashboard.create", {"project": p, "title": "Главное"})
        tile = {"id": "t1", "stepId": a["steps"][0]["id"], "analysisId": a["id"], "title": "Поездок", "at": {"x": 0, "y": 0, "w": 3, "h": 3}, "params": {}, "ignores": []}
        svc.op("dashboard.save", {"project": p, "dashboard": d["id"], "tiles": [tile]})
        svc.job(svc.op("dashboard.refresh", {"project": p, "dashboard": d["id"]})["job"], 180)
        yield svc, p, a["id"], d["id"]
    finally:
        svc.close()


def test_deleted_analysis_comes_back_with_its_numbers_and_the_dashboard_says_what_broke(env):
    svc, p, a, d = env
    card = next(x for x in svc.call("project.get", {"project": p})["analyses"] if x["id"] == a)
    assert card["dashboards"] == ["Главное"]
    svc.op("analysis.delete", {"project": p, "analysis": a})
    assert svc.call("project.get", {"project": p})["analyses"] == []
    broken = svc.call("dashboard.get", {"project": p, "dashboard": d})["tiles"][0]
    assert broken["state"] == "blocked" and broken["error"]["code"] == "not_found"
    svc.op("edit.undo", {"project": p})
    back = svc.call("analysis.get", {"project": p, "analysis": a})["steps"][0]
    assert back["result"]["rows"] == 1 and back["stale"] is False
    assert svc.call("dashboard.get", {"project": p, "dashboard": d})["tiles"][0]["preview"] == [[40]]


def test_runs_of_a_deleted_analysis_are_removed_when_the_project_is_opened(env):
    svc, p, a, _ = env
    runs = Path(p) / ".local" / "runs" / a
    assert runs.is_dir()
    svc.op("analysis.delete", {"project": p, "analysis": a})
    assert runs.is_dir()
    svc.call("project.open", {"path": p})
    assert not runs.exists() and (Path(p) / ".local" / "runs" / "_dash").is_dir()


def test_copy_of_an_analysis_has_queries_and_charts_but_no_results(env):
    svc, p, a, _ = env
    one = svc.op("analysis.copy", {"project": p, "analysis": a})
    two = svc.op("analysis.copy", {"project": p, "analysis": a})
    assert [one["title"], two["title"]] == ["Поездки, копия", "Поездки, копия 2"] and len({a, one["id"], two["id"]}) == 3
    s = one["steps"][0]
    assert s["sql"].strip() == "SELECT count(*) AS n FROM main.rides" and s["chart"]["type"] == "number" and s["result"] is None and one["conversation"] == []
    svc.op("step.save", {"project": p, "analysis": one["id"], "step": {"id": s["id"], "kind": "sql", "sql": "SELECT 1 AS n"}})  # правка копии оригинал не трогает
    assert "count" in svc.call("analysis.get", {"project": p, "analysis": a})["steps"][0]["sql"]
    svc.job(svc.op("step.run", {"project": p, "analysis": two["id"]})["job"], 180)
    assert svc.call("analysis.get", {"project": p, "analysis": two["id"]})["steps"][0]["result"]["rows"] == 1


def test_copy_and_rename_of_a_dashboard(env):
    svc, p, _, d = env
    c = svc.op("dashboard.copy", {"project": p, "dashboard": d})
    assert c["title"] == "Главное, копия" and c["tiles"][0]["preview"] == [[40]] and c["tiles"][0]["stale"] is False  # те же шаги, числа уже посчитаны
    svc.op("dashboard.save", {"project": p, "dashboard": c["id"], "title": "Второй"})
    titles = {x["id"]: x["title"] for x in svc.call("project.get", {"project": p})["dashboards"]}
    assert titles == {d: "Главное", c["id"]: "Второй"}
    with pytest.raises(RpcFailure) as e:
        svc.op("dashboard.save", {"project": p, "dashboard": d, "title": "  "})
    assert e.value.code == "bad_request"
    svc.op("dashboard.delete", {"project": p, "dashboard": c["id"]})
    assert svc.call("dashboard.get", {"project": p, "dashboard": d})["tiles"][0]["preview"] == [[40]]
