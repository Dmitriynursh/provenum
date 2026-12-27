"""Файлы: краткое описание для подсказки агента на 20 таблиц, скрытые колонки, нули слева в номерах, дата рождения."""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

from analyst.contracts import FactKind, FactStatus, KnowledgeMode
from analyst.knowledge import KnowledgeStore
from analyst.knowledge.local import learn_local
from analyst.local.executor import LocalExecutor

pytestmark = pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench" / "files_open"))
sys.path.insert(0, str(Path(__file__).parent))
import measure  # noqa: E402


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    work = tmp_path_factory.mktemp("brief")
    files = work / "files"
    shutil.copytree(measure.HERE / "files", files)
    for i, src in enumerate(("loans", "shipments", "ledger"), 1):  # до 20 таблиц
        shutil.copy(files / f"{src}.csv", files / f"{src}_copy{i}.csv")

    async def go():
        ex = LocalExecutor(work / "proj", Path(tempfile.gettempdir()) / "provenum_test_data", require_full=True)
        try:
            await measure.import_all(ex, files, {})
            await learn_local(ex, "local", work / "proj")
        finally:
            await ex.stop()

    asyncio.run(go())
    return work / "proj"


def test_brief_fits_for_20_tables_and_has_no_values(project) -> None:
    st = KnowledgeStore(project, KnowledgeMode.AUTO)
    assert len(st.tables()) >= 20
    text = st.brief(max_chars=12_000)
    assert 0 < len(text) <= 12_000
    assert all(len(line) <= 12_000 // len(st.tables()) for line in text.splitlines()[1:])
    for value in ("Сидорова", "Иванов", "Алматы-Астана", "KZT", "Поставщики", "Касса", "7А", "2024-0", "2015"):
        assert value not in text, value
    assert "visits" in text and "ключа нет" in text  # повторы строк целиком названы


def test_hidden_columns_leave_no_trace(project) -> None:
    hidden = {"main.visits.doctor", "main.visits.visit_date", "main.shipments.amount", "main.shipments.weight_kg"}
    st = KnowledgeStore(project, KnowledgeMode.AUTO, hidden=hidden)
    for f in st.facts("main.visits") + st.facts("main.shipments"):
        assert f.data.get("column") not in ("doctor", "visit_date", "amount", "weight_kg"), f.text
        assert "doctor" not in f.text and "Сидорова" not in f.text and "visit_date" not in f.text
    assert "Сидорова" not in st.brief() and "visit_date" not in st.brief()
    for q in st.questions():
        assert "doctor" not in q.question.text and "visit_date" not in q.question.text


def test_zero_padded_numbers_are_an_assumption_with_a_question_and_a_hint(project, tmp_path) -> None:
    work = tmp_path / "p"
    shutil.copytree(project, work)
    st = KnowledgeStore(work, KnowledgeMode.CONFIRMED)
    (rel,) = [f for f in st.facts("main.visits") if f.kind is FactKind.RELATION]
    assert rel.status is FactStatus.ASSUMED and rel.data["normalize"] == "pad_zeros" and rel.data["pad_to"] == 6
    assert "lpad(patient_no::text, 6, '0') = patient_no" in rel.text and rel.data["join_hint"] in rel.text
    (q,) = [q for q in st.questions() if q.kind == "zero_padded_join"]
    assert "нули" in q.question.text and "100%" in q.question.text
    st.answer(q.id, "same")
    (rel,) = [f for f in KnowledgeStore(work, KnowledgeMode.CONFIRMED).facts("main.visits") if f.kind is FactKind.RELATION]
    assert rel.status is FactStatus.CONFIRMED and rel.data["person_confirmed"] and "так решили вы" in rel.text
    st.answer(q.id, "different")
    assert not [f for f in KnowledgeStore(work, KnowledgeMode.CONFIRMED).facts("main.visits")
                if f.kind is FactKind.RELATION and f.status is not FactStatus.REJECTED]


def test_birth_date_is_not_a_main_date(project) -> None:
    st = KnowledgeStore(project, KnowledgeMode.AUTO)
    (d,) = [f for f in st.facts("main.patients") if f.kind is FactKind.DATE]
    assert d.data["column"] == "birth" and d.data["role"] == "other" and "не считают" in d.text
    # одна строка на объект, но дат на десятилетия нет (приём на работу, 2015…2023): главная дата остаётся
    assert any(f.data.get("role") == "main" for f in st.facts("main.employees") if f.kind is FactKind.DATE)


def test_key_after_dedup_with_doubts(project) -> None:
    st = KnowledgeStore(project, KnowledgeMode.AUTO)
    (d,) = [f for f in st.facts("main.visits") if f.kind is FactKind.TABLE and "duplicate_rows" in f.data]
    assert d.data["key_after_dedup"] == [["visit_id"]] and d.data["key_after_dedup_status"] == "verified"


def test_decisions_on_every_question_of_the_dirty_files(project, tmp_path) -> None:
    from decisions_check import check_decisions

    seen = check_decisions(project, tmp_path)
    assert {"duplicate_rows", "zero_padded_join", "mixed_units", "table_sibling", "table_copy"} <= seen, seen
