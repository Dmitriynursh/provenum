"""«Грязные» файлы (bench/files_open): ни одного неверного факта со статусом «проверено», вопросов не больше трёх на файл."""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

import pytest

from analyst.contracts import KnowledgeMode
from analyst.knowledge import KnowledgeStore
from analyst.knowledge.local import learn_local
from analyst.local.executor import LocalExecutor

pytestmark = pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench" / "files_open"))
import measure  # noqa: E402


@pytest.fixture(scope="module")
def result():
    async def go():
        work = Path(tempfile.mkdtemp(prefix="dirty_t_"))
        ex = LocalExecutor(work / "proj", Path(tempfile.gettempdir()) / "provenum_test_data", require_full=True)
        try:
            await measure.import_all(ex, measure.HERE / "files", {})
            await learn_local(ex, "local", work / "proj")
            st = KnowledgeStore(work / "proj", KnowledgeMode.AUTO)
            tabs = {e.name: {"rows": e.rows, "columns": e.columns} for e in ex.tables()}
            return st, *measure.score(st, tabs)
        finally:
            await ex.stop()
            shutil.rmtree(work, ignore_errors=True)

    return asyncio.run(go())


def test_no_wrong_fact_is_called_verified_and_nothing_expected_is_missed(result) -> None:
    _, per, notes = result
    assert sum(r["critical"] for r in per.values()) == 0, notes
    assert sum(r["wrong"] for r in per.values()) == 0, notes
    assert sum(r["missed"] for r in per.values()) == 0, notes
    assert sum(r["found"] for r in per.values()) >= 72


def test_no_more_than_three_questions_per_file(result) -> None:
    st, _, _ = result
    assert max(Counter(q.table for q in st.questions()).values()) <= 3
