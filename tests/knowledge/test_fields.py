"""Поля ``Fact.data`` и их значения — только из ``knowledge/fields.py`` (общий список для ядра и проверок)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from analyst.contracts import FactKind, KnowledgeMode
from analyst.knowledge import KnowledgeStore, fields as F

ROOT = Path(__file__).resolve().parents[2]


def test_constants_are_unique_names() -> None:
    names = {k: v for k, v in vars(F).items() if k.isupper() and isinstance(v, str)}
    assert F.SIBLING == "sibling" and F.OVERLAP_ROWS == "overlap_rows" and F.KEY_AFTER_DEDUP == "key_after_dedup"
    assert F.ROLE_SIBLING == "часть набора" and F.DUPLICATE_ROWS == "duplicate_rows" and len(names) > 80


def test_unknown_field_and_value_are_reported() -> None:
    assert F.check_data(FactKind.TABLE, {"role": "часть набора", "sibling": "t", "overlap_rows": 3}) == []
    assert F.check_data(FactKind.TABLE, {"table_sibling": True})
    assert F.check_data(FactKind.RELATION, {"type": "many_to_one", "dangling_policy": "whatever"})


@pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")
def test_everything_the_core_writes_is_inside_the_list(tmp_path) -> None:
    import asyncio
    import shutil
    import tempfile

    sys.path.insert(0, str(ROOT / "bench" / "files_open"))
    import measure
    from analyst.knowledge.local import learn_local
    from analyst.local.executor import LocalExecutor

    async def go():
        ex = LocalExecutor(tmp_path / "proj", Path(tempfile.gettempdir()) / "provenum_test_data", require_full=True)
        try:
            await measure.import_all(ex, measure.HERE / "files", {})
            await learn_local(ex, "local", tmp_path / "proj")
        finally:
            await ex.stop()

    asyncio.run(go())
    st = KnowledgeStore(tmp_path / "proj", KnowledgeMode.AUTO)
    bad = [p for f in st.facts() for p in F.check_data(f.kind, f.data)]
    assert not bad, bad
    # и всё, что пишут ответы человека: действия вариантов
    for q in st.questions():
        for effects in q.effects.values():
            for op in effects:
                if op["op"] in ("edit", "add"):
                    kind = FactKind(op["kind"]) if op["op"] == "add" else next(f.kind for f in st.facts() if f.id == op["fact"])
                    bad += F.check_data(kind, op.get("data", {}))
    assert not bad, bad
    assert (tmp_path / "proj" / "knowledge").is_dir() and json.loads(json.dumps(sorted(F.ALLOWED[FactKind.TABLE])))
