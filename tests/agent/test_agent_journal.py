from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from analyst.agent.journal import Journal, MemoryJournal, read_journal

CLOCK = lambda: datetime(2026, 12, 25, tzinfo=timezone.utc)  # noqa: E731


def test_append_only_and_numbered(tmp_path):
    j = Journal(tmp_path / "a.jsonl", "t1", CLOCK)
    j.append("turn.start", task="q")
    j.append("tool.call", name="x", arguments={"k": "ё"})
    records = read_journal(j.path)
    assert [r["n"] for r in records] == [1, 2]
    assert records[1]["arguments"] == {"k": "ё"} and records[0]["turn"] == "t1" and records[0]["v"] == 1
    assert not hasattr(j, "update") and not hasattr(j, "delete") and not hasattr(j, "rewrite")


def test_reopen_continues_numbering_and_keeps_old_lines(tmp_path):
    path = tmp_path / "a.jsonl"
    Journal(path, "t1", CLOCK).append("turn.start")
    before = path.read_bytes()
    Journal(path, "t1", CLOCK).append("turn.end")
    after = path.read_bytes()
    assert after.startswith(before) and [r["n"] for r in read_journal(path)] == [1, 2]


def test_torn_last_line_is_ignored(tmp_path):
    path = tmp_path / "a.jsonl"
    j = Journal(path, "t1", CLOCK)
    j.append("turn.start")
    with path.open("a", encoding="utf-8") as f:
        f.write('{"n":2,"kind":"tool.ca')
    assert len(read_journal(path)) == 1


def test_damaged_middle_is_an_error(tmp_path):
    path = tmp_path / "a.jsonl"
    j = Journal(path, "t1", CLOCK)
    for _ in range(3):
        j.append("x")
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[0] = "{плохо"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_journal(path)


def test_gap_in_numbers_is_an_error(tmp_path):
    path = tmp_path / "a.jsonl"
    path.write_text(json.dumps({"n": 2, "kind": "x"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_journal(path)


def test_reserved_fields_and_types(tmp_path):
    j = Journal(tmp_path / "a.jsonl", "t1", CLOCK)
    with pytest.raises(ValueError):
        j.append("x", n=5)
    from decimal import Decimal

    j.append("x", money=Decimal("0.5"), when=CLOCK())
    assert read_journal(j.path)[0]["money"] == "0.5"
    with pytest.raises(TypeError):
        j.append("x", obj=object())


def test_memory_journal_has_same_shape():
    m = MemoryJournal()
    m.append("a", x=1)
    assert m.records == [{"n": 1, "kind": "a", "x": 1}]
