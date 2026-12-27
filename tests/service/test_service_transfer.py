"""Перенос проекта: копия папки на другой компьютер (другие настройки и хранилище секретов) или в другую папку.

Открывается через project.open; файлы внутри проекта работают; у базы пароль запрашивается; доверие подтверждает человек.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from pg_support import pg_cfg, pg_info
from svc_client import RpcFailure, Service

pytestmark = pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")


def build(svc, tmp_path: Path):
    info = pg_info()
    proj = svc.op("project.create", {"name": "Перенос", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    rows = ["day;amount"] + [f"2024-0{1 + i % 6}-{1 + i % 27:02d};{100 + i % 7}" for i in range(60)]
    f = tmp_path / "src" / "rides.csv"
    f.parent.mkdir()
    f.write_text("\n".join(rows) + "\n", encoding="utf-8")
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    spec = {"path": insp["path"], "name": "rides", "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"],
            "answers": {i["id"]: "thousands" for i in insp["issues"] if i["required"]}}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            spec[k] = insp[k]
    svc.op("file.import", {"project": proj["path"], **spec}, timeout=300)
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"], "tables": [],
                              "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Перенос"})
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Сумма", "source": "local", "sql": "SELECT sum(amount) AS total FROM rides"}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    return proj, a, info


def test_a_copied_project_opens_elsewhere_files_work_database_asks_the_password_and_trust_is_confirmed(tmp_path):
    first = Service(tmp_path / "pc1")
    try:
        proj, a, info = build(first, tmp_path / "pc1")
        before = first.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]["result"]["rows"]
    finally:
        first.close()
    copy = tmp_path / "pc2-docs" / "Другая папка" / "Проект"
    shutil.copytree(proj["path"], copy)
    shutil.rmtree(tmp_path / "pc1" / "src")  # исходный файл остался на старом компьютере
    second = Service(tmp_path / "pc2")  # другой компьютер: свои настройки, своё хранилище секретов, доверия нет
    try:
        opened = second.call("project.open", {"path": str(copy)})
        assert opened["path"] == str(copy) and opened["trusted"] is False
        kinds = {s["kind"]: s for s in opened["sources"]}
        assert kinds["file"]["status"] in ("ready", "file_missing")  # файл внутри проекта на месте; исходный путь не нужен
        assert kinds["postgres"]["status"] == "needs_password"  # пароль базы человек вводит заново
        card = next(c for c in second.call("app.info")["projects"] if c["path"] == str(copy))
        assert card["missing"] is False
        # без решения человека ничего не считается
        with pytest.raises(RpcFailure) as e:
            second.op("step.run", {"project": str(copy), "analysis": a["id"]})
        assert e.value.code == "not_trusted"
        trusted = second.op("project.trust", {"project": str(copy)})
        assert trusted["trusted"] is True
        second.job(second.op("step.run", {"project": str(copy), "analysis": a["id"]})["job"], 300)
        step = second.call("analysis.get", {"project": str(copy), "analysis": a["id"]})["steps"][0]
        assert step["result"] and step["result"]["rows"] == before and step["state"] != "blocked" and not step.get("error")
        # база: до пароля отказ с понятным кодом, после пароля работает
        with pytest.raises(RpcFailure) as e2:
            second.call("source.tables", {"project": str(copy), "source": kinds["postgres"]["id"]})
        assert e2.value.code == "needs_password"
        second.op("source.password", {"project": str(copy), "source": kinds["postgres"]["id"], "password": info["reader"]["password"]})
        assert second.call("source.tables", {"project": str(copy), "source": kinds["postgres"]["id"]})
        assert info["reader"]["password"] not in "".join(p.read_text(encoding="utf-8", errors="ignore") for p in copy.rglob("*.yaml"))  # пароль в проект не попал
    finally:
        second.close()
