"""0.4.0, пункт 9: прежние проекты открываются без изменений файлов; копия дашборда и отмена работают с новыми полями."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
import yaml
from dash_support import add_steps, pg_project, refresh, tile
from svc_client import Service
from test_service_old_project import FIX, unpack

NEW_TILE_KEYS = {"kind", "text", "view", "compare"}
NEW_DASH_KEYS = {"filters"}


def tracked(root: Path) -> dict[str, str]:
    """Всё, что человек видит в папке проекта (без .local): путь -> отпечаток содержимого."""
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and ".local" not in p.relative_to(root).parts:
            out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


@pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")
def test_project_of_the_first_release_opens_reads_and_exports_without_touching_its_files(tmp_path):
    root = unpack(tmp_path / "documents" / "Учебный проект")
    svc = Service(tmp_path)
    try:
        before = tracked(root)
        p = svc.call("project.open", {"path": str(root)}, timeout=60)
        path = p["path"]
        svc.op("project.trust", {"project": path})
        after_trust = tracked(root)
        assert {k: v for k, v in after_trust.items() if k in before} == {k: v for k, v in before.items() if k in after_trust}
        proj = svc.call("project.get", {"project": path})
        for d in proj["dashboards"]:
            v = svc.call("dashboard.get", {"project": path, "dashboard": d["id"]})
            assert v["filters"] == []  # фильтров нет, вид прежний
            for t in v["tiles"]:
                assert not (NEW_TILE_KEYS | {"filters", "comparison", "compare"}) & set(t) or t.get("kind") is None
            svc.call("export.preview", {"project": path, "what": {"dashboard": d["id"]}, "format": "html"})
            svc.call("period.presets", {"project": path})
        assert tracked(root) == after_trust  # чтение ничего не записало
    finally:
        svc.close()


def test_files_of_the_previous_version_are_written_as_before_and_new_fields_appear_only_when_used(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        a, steps = add_steps(svc, proj, "Прежний", [{"title": "Всего", "sql": "SELECT count(*) AS n FROM public.orders", "chart": {"type": "number", "y": ["n"]}}])
        d = svc.op("dashboard.create", {"project": proj["path"], "title": "Прежний"})
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "tiles": [tile(1, steps[0], a["id"])]})
        root = Path(proj["path"])
        doc = yaml.safe_load((root / "dashboards" / f"{d['id']}.yaml").read_text(encoding="utf-8"))
        assert set(doc) == {"format", "title", "params", "tiles"}
        assert set(doc["tiles"][0]) == {"id", "analysis", "step", "title", "at", "params", "ignores"}
        an = yaml.safe_load((root / "analyses" / a["id"] / "analysis.yaml").read_text(encoding="utf-8"))
        assert an["steps"][0]["chart"] == {"type": "number", "y": ["n"]}
        # открытие и чтение файл не меняют; запись без новых полей возвращает тот же текст
        text = (root / "dashboards" / f"{d['id']}.yaml").read_text(encoding="utf-8")
        svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "tiles": [tile(1, steps[0], a["id"])]})
        assert (root / "dashboards" / f"{d['id']}.yaml").read_text(encoding="utf-8") == text
    finally:
        svc.close()


def test_copy_and_undo_carry_filters_views_texts_and_comparisons(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        period = {"name": "period", "type": "date_range", "value": {"start": "2025-03-01", "end": "2025-04-01"}}
        a, steps = add_steps(svc, proj, "Новое", [{"title": "Число", "sql": "SELECT count(*) AS n FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}}", "chart": {"type": "number", "y": ["n"]}}], [period])
        d = svc.op("dashboard.create", {"project": proj["path"], "title": "Новое"})
        flt = [{"id": "f", "label": "Статус", "targets": [{"source": "база", "table": "public.orders", "column": "status"}], "values": ["shipped", None]}]
        own = {"type": "number", "y": ["n"], "look": {"format": {"decimals": 1}, "goal": {"value": "10"}}}
        tiles = [tile(1, steps[0], a["id"], view=own, compare={"with": "year"}),
                 {"id": "tx", "kind": "text", "stepId": "", "analysisId": "", "title": "Т", "text": "Текст", "at": {"x": 0, "y": 5, "w": 6, "h": 1}, "params": {}, "ignores": []}]
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [period], "tiles": tiles, "filters": flt})
        refresh(svc, proj, d["id"])
        cp = svc.op("dashboard.copy", {"project": proj["path"], "dashboard": d["id"]})
        assert cp["filters"] == flt and cp["tiles"][0]["view"] == own and cp["tiles"][0]["compare"] == {"with": "year"} and cp["tiles"][1]["text"] == "Текст"
        # копия сразу с числами и сравнением: посчитанное лежит по отпечатку
        assert cp["tiles"][0]["stale"] is False and cp["tiles"][0]["preview"] == svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})["tiles"][0]["preview"]
        assert cp["tiles"][0]["comparison"]["state"] != "not_checked" or cp["tiles"][0]["comparison"].get("delta") is not None or cp["tiles"][0]["comparison"].get("reason")
        svc.op("edit.undo", {"project": proj["path"]})  # отмена копии
        assert [c["id"] for c in svc.call("project.get", {"project": proj["path"]})["dashboards"]] == [d["id"]]
        svc.op("edit.redo", {"project": proj["path"]})
        assert len(svc.call("project.get", {"project": proj["path"]})["dashboards"]) == 2
        svc.op("edit.undo", {"project": proj["path"]})
        # отмена правки вида, фильтров и текста
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "filters": [], "tiles": tiles[:1]})
        got = svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})
        assert got["filters"] == [] and len(got["tiles"]) == 1
        svc.op("edit.undo", {"project": proj["path"]})
        got = svc.call("dashboard.get", {"project": proj["path"], "dashboard": d["id"]})
        assert got["filters"] == flt and [t.get("kind", "step") for t in got["tiles"]] == ["step", "text"] and got["tiles"][0]["view"] == own
        # копия анализа переносит новый вид графика
        svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"id": steps[0]["id"], "kind": "sql", "chart": {"type": "number", "y": ["n"], "look": {"labels": "all"}}}})
        ac = svc.op("analysis.copy", {"project": proj["path"], "analysis": a["id"]})
        assert ac["steps"][0]["chart"]["look"] == {"labels": "all"}
    finally:
        svc.close()


@pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")
def test_project_made_by_0_3_0_shows_the_same_numbers_and_marks_before_and_after_refresh(tmp_path):
    """Проект записан настоящей службой 0.3.0 (учебный дашборд и дашборд, собранный по таблице); снимок чисел и отметок — тоже её."""
    root = unpack(tmp_path / "documents" / "Учебный проект", "project-0.3.0.zip")
    old = json.loads((FIX / "project-0.3.0.json").read_text(encoding="utf-8"))
    svc = Service(tmp_path)
    try:
        path = svc.call("project.open", {"path": str(root)}, timeout=60)["path"]
        svc.op("project.trust", {"project": path})
        before = tracked(root)

        def dashboards():
            out = {}
            for did in old["dash"]:
                v = svc.call("dashboard.get", {"project": path, "dashboard": did})
                out[did] = [[t["title"], t["state"], t.get("stale"), (t.get("result") or {}).get("rows")] for t in v["tiles"]]
            return json.loads(json.dumps(out, default=str))

        assert dashboards() == old["dash"]  # открыли — ничего не устарело и не изменилось
        for did in old["dash"]:
            assert not svc.job(svc.op("dashboard.refresh", {"project": path, "dashboard": did})["job"], 300).get("error")
        assert dashboards() == old["dash"]
        assert tracked(root) == before
    finally:
        svc.close()
