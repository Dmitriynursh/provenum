"""Проект, созданный выпущенной версией 0.1.0, открывается новой: все экраны читаются, заметка человека на месте, расчёт повторяется.

tests/fixtures/project-0.1.0.zip — учебный проект, записанный настоящей программой 0.1.0 (вместо папки стоят метки @ROOT@);
catalog-0.1.0.json — ключи текстов той версии и их параметры: они лежат внутри проектов людей.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
from pathlib import Path

import pytest
from svc_client import Service
from test_service_language import read_everything

from analyst.text import CATALOGS, placeholders, render

FIX = Path(__file__).parents[1] / "fixtures"


def unpack(to: Path, name: str = "project-0.1.0.zip") -> Path:
    to.mkdir(parents=True)
    js = json.dumps(str(to), ensure_ascii=False)[1:-1]
    with zipfile.ZipFile(FIX / name) as z:
        for n in z.namelist():
            b = z.read(n)
            if n.endswith((".json", ".yaml", ".md")):
                b = b.replace(b"@ROOT_JSON2@", js.replace("\\", "\\\\").encode()).replace(b"@ROOT_JSON@", js.encode()).replace(b"@ROOT@", str(to).encode())
            f = to / n
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b)
    return to


def test_texts_saved_by_the_released_version_still_have_their_parameters():
    """Под старым ключом нельзя требовать новый параметр: в проектах людей его нет. Новый смысл — новый ключ."""
    old = json.loads((FIX / "catalog-0.1.0.json").read_text(encoding="utf-8"))
    bad = {}
    for lang, cat in CATALOGS.items():
        for key, params in old.items():
            if key not in cat:
                bad[f"{lang}:{key}"] = "ключ исчез"
            elif extra := placeholders(cat[key]) - set(params):
                bad[f"{lang}:{key}"] = sorted(extra)
    assert not bad, bad


def test_a_missing_parameter_or_key_never_breaks_the_screen():
    assert "…" in render("aff_duplicates", "ru", {})
    assert render("такого_ключа_нет", "en", {}) == "…"


@pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")
@pytest.mark.parametrize("lang", ["ru", "en"])
def test_a_project_made_by_0_1_0_opens_reads_and_recalculates(tmp_path, lang):
    root = unpack(tmp_path / "documents" / "Учебный проект")
    svc = Service(tmp_path)
    try:
        svc.op("app.settings", {"language": lang})
        p = svc.call("project.open", {"path": str(root)}, timeout=60)
        path = p["path"]
        svc.op("project.trust", {"project": path})
        everything = read_everything(svc, tmp_path, path)
        whole = json.dumps(everything, ensure_ascii=False)
        assert re.search(r"Проверка закрытия \d+", whole), "заметка человека пропала"
        assert everything["knowledge"]["questions"] and everything["knowledge"]["facts"]
        assert "…" not in " ".join(q["text"] + str(q.get("why", "")) for q in everything["knowledge"]["questions"])
        for a in [v for k, v in everything.items() if k.startswith("analysis:")]:
            done = svc.job(svc.op("step.run", {"project": path, "analysis": a["id"]})["job"], 300)
            assert not done.get("error"), done
            fresh = svc.call("analysis.get", {"project": path, "analysis": a["id"]})
            assert not [s for s in fresh["steps"] if s["kind"] == "sql" and not s["result"]]
    finally:
        svc.close()
