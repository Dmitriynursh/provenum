"""Тексты знаний и вопросов: ключ и параметры в файлах, показ на двух языках, старые файлы читаются, вариантов не меньше двух."""

from __future__ import annotations

import json
import re

import pytest

from analyst.contracts import KnowledgeMode
from analyst.knowledge import KnowledgeStore, learn_project

pytestmark = pytest.mark.anyio


@pytest.fixture
async def project(executor, tmp_path):
    p = tmp_path / "proj"
    await learn_project(executor, "s", p)
    return p


async def test_files_keep_key_and_params_and_store_shows_both_languages(project) -> None:
    ru = KnowledgeStore(project, KnowledgeMode.AUTO)
    en = KnowledgeStore(project, KnowledgeMode.AUTO, lang="en")
    raw = [json.loads(p.read_text(encoding="utf8")) for p in (project / "knowledge" / "auto").glob("*.json")]
    assert all("msg" in f and "key" in f["msg"] for d in raw for f in d["facts"])
    assert [f.id for f in ru.facts()] == [f.id for f in en.facts()]
    assert any(a.text != b.text for a, b in zip(ru.facts(), en.facts(), strict=True))
    assert not any(re.search("[а-яё]", f.text, re.I) for f in en.facts() if f.kind.value in ("grain", "table"))
    qs_ru, qs_en = ru.questions(), en.questions()
    assert qs_ru and len(qs_ru) == len(qs_en) and qs_ru[0].question.text != qs_en[0].question.text


async def test_old_files_with_ready_text_still_read(project) -> None:
    for p in (project / "knowledge" / "auto").glob("*.json"):
        d = json.loads(p.read_text(encoding="utf8"))
        for f in d["facts"]:
            f.pop("msg")
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf8")
    q = project / "knowledge" / "questions.json"
    d = json.loads(q.read_text(encoding="utf8"))
    for x in d["questions"]:
        x.pop("msg")
    q.write_text(json.dumps(d, ensure_ascii=False), encoding="utf8")
    st = KnowledgeStore(project, KnowledgeMode.AUTO, lang="en")
    assert st.facts() and all(f.text for f in st.facts())  # готовый (русский) текст показывается как есть
    assert st.questions() and all(x.question.text for x in st.questions())


async def test_no_question_has_a_single_option(project) -> None:
    for q in KnowledgeStore(project, KnowledgeMode.AUTO).questions():
        assert len(q.question.options) >= 2, q.question.text


async def test_texts_for_a_human_have_no_service_words_or_zero_tails(project) -> None:
    st = KnowledgeStore(project, KnowledgeMode.AUTO)
    texts = [f.text for f in st.facts()] + [q.question.text + " " + q.why + " " + q.question.affects for q in st.questions()]
    bad = ("довод", "признаки данных", "сущност", "ISO", ".0%", "100.0", "public.")
    assert not [t for t in texts for b in bad if b in t]
