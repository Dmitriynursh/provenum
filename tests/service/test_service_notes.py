"""Знания, которые человек пишет сам: сохраняются, правятся, удаляются, отменяются и доходят до модели; о скрытой колонке модель не узнаёт."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from svc_client import RpcFailure, Service

pytestmark = pytest.mark.skipif(os.name != "nt", reason="файлы: Windows")
RULE = "Выручку считаем без возвратов"


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


def notes(svc, path, **kw):
    return [f for f in svc.call("knowledge.list", {"project": path, **kw})["facts"] if f.get("note")]


def sent(svc, path, source, level, **kw):
    return svc.call("source.preview", {"project": path, "source": source, "level": level, **kw}, timeout=60)["schema"]


def test_knowledge_can_be_written_before_any_data_is_added(svc, tmp_path):
    path = svc.op("project.create", {"name": "Пустой", "parent": str(tmp_path / "docs"), "timezone": "UTC"})["path"]
    made = svc.op("knowledge.note", {"project": path, "text": f"  {RULE}\n "})
    assert made == {"id": made["id"], "source": "", "table": "", "kind": "rule", "text": RULE, "status": "confirmed", "basis": "", "affectsNumbers": False, "note": True}
    svc.restart()
    assert notes(svc, path) == [made]
    assert notes(svc, path, search="возврат") == [made] and notes(svc, path, search="нет такого") == []
    assert svc.op("knowledge.note", {"project": path, "id": made["id"], "text": "Другое"})["text"] == "Другое"
    svc.op("edit.undo", {"project": path})
    assert notes(svc, path)[0]["text"] == RULE
    svc.op("knowledge.noteDelete", {"project": path, "id": made["id"]})
    assert notes(svc, path) == []
    svc.op("edit.undo", {"project": path})
    assert notes(svc, path) == [made]


def test_refusals_say_what_is_wrong(svc, tmp_path):
    path = svc.op("project.create", {"name": "Отказы", "parent": str(tmp_path / "docs"), "timezone": "UTC"})["path"]
    for params, code in (({"text": "  "}, "bad_request"), ({"text": "я" * 1001}, "too_large"), ({"text": "x", "id": "n-нет"}, "not_found"),
                         ({"text": "x", "source": "нет", "table": "t"}, "not_found")):
        with pytest.raises(RpcFailure) as e:
            svc.op("knowledge.note", {"project": path, **params})
        assert e.value.code == code, params
    with pytest.raises(RpcFailure):
        svc.op("knowledge.noteDelete", {"project": path, "id": "n-нет"})
    (Path(path) / "knowledge").mkdir(exist_ok=True)
    (Path(path) / "knowledge" / "notes.json").write_text("{", encoding="utf-8")
    with pytest.raises(RpcFailure) as e:
        svc.call("knowledge.list", {"project": path})
    assert "notes.json" in str(e.value)


def test_the_model_reads_it_but_not_at_schema_level_and_not_about_a_hidden_column(svc):
    first = svc.op("project.demo", timeout=120)
    svc.job(first["job"], 300)
    path = first["path"]
    table = next(t for t in svc.call("source.tables", {"project": path}) if any(c["name"] == "amount" for c in t["columns"]))
    stale = lambda: [(a["id"], a["stale"]) for a in svc.call("project.get", {"project": path})["analyses"]]  # noqa: E731
    before = stale()
    svc.op("knowledge.note", {"project": path, "text": RULE})
    col = svc.op("knowledge.note", {"project": path, "text": "Сумма уже со скидкой", "source": table["source"], "table": table["name"], "column": "amount"})
    assert (col["source"], col["table"], col["column"]) == (table["source"], table["name"], "amount")
    assert stale() == before  # текст читает модель, расчёты от него не меняются
    text = sent(svc, path, table["source"], 2)
    assert f"- {RULE}" in text and f"- [{table['name']}.amount] Сумма уже со скидкой" in text
    assert text.index("ДАННЫЕ") < text.index(RULE)  # внутри рамки данных
    assert RULE not in sent(svc, path, table["source"], 1)
    hidden = sent(svc, path, table["source"], 2, hidden=[f"main.{table['name']}.amount"])
    assert RULE in hidden and "со скидкой" not in hidden
    other = next(s["id"] for s in svc.call("project.get", {"project": path})["sources"] if s["id"] != table["source"])
    svc.op("source.remove", {"project": path, "source": table["source"]})
    orphan = next(f for f in notes(svc, path) if f["id"] == col["id"])
    assert orphan["source"] == table["source"] and "удалён" in orphan["basis"]
    after = sent(svc, path, other, 2)
    assert RULE in after and "со скидкой" not in after  # что было скрыто у удалённого источника, уже не узнать: молчим


def test_a_foreign_project_needs_trust_first(svc, tmp_path):
    import shutil

    path = svc.op("project.create", {"name": "Свой", "parent": str(tmp_path / "docs"), "timezone": "UTC"})["path"]
    copy = shutil.copytree(path, tmp_path / "чужой")
    svc.call("project.open", {"path": str(copy)})
    with pytest.raises(RpcFailure) as e:
        svc.op("knowledge.note", {"project": str(copy), "text": RULE})
    assert e.value.code == "not_trusted"
