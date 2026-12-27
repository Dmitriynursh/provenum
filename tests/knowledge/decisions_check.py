"""Общая проверка: ответ на любой вариант любого вопроса называет решение в тексте знания, в изменённых фактах и в кратком описании
(по-русски и по-английски), разные ответы дают разные тексты, отмена возвращает прежнее."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from analyst.contracts import KnowledgeMode
from analyst.knowledge import KnowledgeStore
from analyst.text import from_json


def snapshot(project, lang="ru"):
    st = KnowledgeStore(project, KnowledgeMode.CONFIRMED, lang=lang)
    return {f.id: (f.status.value, json.dumps(f.data, sort_keys=True, default=str), f.text) for f in st.facts()}


def check_decisions(project: Path, tmp_path: Path) -> set[str]:
    base_ru, base_en = snapshot(project), snapshot(project, "en")
    seen: set[str] = set()
    for q in KnowledgeStore(project, KnowledgeMode.CONFIRMED)._questions:  # все вопросы, не только первые десять
        seen.add(q.kind)
        texts: dict[str, tuple[str, ...]] = {}
        for oid in q.option_ids:
            if oid == "other":
                continue
            work = tmp_path / f"d_{q.id}_{re.sub('[^A-Za-z0-9]', '_', oid)}"
            shutil.copytree(project, work)
            s2 = KnowledgeStore(work, KnowledgeMode.CONFIRMED)
            s2.answer(q.id, oid)
            after = snapshot(work)
            changed = {fid: v[2] for fid, v in after.items() if base_ru.get(fid, (None, None, None))[2] != v[2]}
            assert changed, (q.kind, oid)
            decision = s2.answers()[q.id]["decision"]
            assert decision is not None, (q.kind, oid)
            ru, en = from_json(decision, "ru"), from_json(decision, "en")
            assert "решили вы" in ru and "decided by you" in en and en != ru, (q.kind, oid, ru, en)
            assert any(ru in t for t in changed.values()), (q.kind, oid, changed, ru)
            assert ru in KnowledgeStore(work, KnowledgeMode.CONFIRMED).brief(max_chars=60_000), (q.kind, oid)
            assert en in KnowledgeStore(work, KnowledgeMode.CONFIRMED, lang="en").brief(max_chars=60_000), (q.kind, oid)
            assert "Подтверждено вами" not in " ".join(changed.values())
            texts[oid] = tuple(sorted(changed.values()))
            s2.unanswer(q.id)
            assert snapshot(work) == base_ru and snapshot(work, "en") == base_en, (q.kind, oid)
        assert len(set(texts.values())) == len(texts), (q.kind, "разные ответы дали одинаковые тексты", texts)
    return seen
