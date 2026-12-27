from __future__ import annotations

import json

import pytest
from agent_stubs import call, final, reply

from analyst.agent.journal import read_journal
from analyst.agent.tools import MAX_TOOL_CHARS, TOOL_SPECS, render, validate_args
from analyst.contracts import STAGE0_CHECKS, TurnLimits


def test_exactly_eight_tools_in_fixed_order():
    assert [t.name for t in TOOL_SPECS] == [
        "project_search",
        "source_search",
        "table_describe",
        "column_profile",
        "query_run",
        "result_read",
        "ask_user",
        "plan_update",
    ]
    for spec in TOOL_SPECS:
        assert len(spec.description) > 40 and spec.schema["additionalProperties"] is False
    assert len(STAGE0_CHECKS) == 13


@pytest.mark.parametrize(
    ("name", "args", "ok"),
    [
        ("query_run", {"sql": "SELECT 1"}, True),
        ("query_run", {"sql": ""}, False),
        ("query_run", {}, False),
        ("query_run", {"sql": "x", "zzz": 1}, False),
        ("result_read", {"ref": "r-1", "limit": 51}, False),
        ("result_read", {"ref": "r-1", "limit": 5, "offset": 0}, True),
        ("result_read", {"ref": "r-1", "limit": True}, False),
        ("ask_user", {"question": "q", "options": ["a"], "affects": "x"}, False),
        ("ask_user", {"question": "q", "options": ["a", "b"], "affects": "x"}, True),
        ("plan_update", {"steps": [{"text": "a", "status": "oops"}]}, False),
        ("plan_update", {"steps": []}, True),
        ("table_describe", {"table": "a.b", "detail": "long"}, False),
    ],
)
def test_validate_args(name, args, ok):
    spec = next(t for t in TOOL_SPECS if t.name == name)
    assert (validate_args(spec.schema, args) is None) is ok


def test_render_shrinks_and_names_full_count():
    text = render({"ok": True}, {"items": [{"v": "я" * 100}] * 1000}, ("items",))
    assert len(text) <= MAX_TOOL_CHARS
    head = json.loads(text.splitlines()[0])
    assert head["total"]["items"] == 1000 and head["shown"]["items"] < 1000


def test_render_too_big_without_list():
    out = json.loads(render({"ok": True, "x": "я" * (MAX_TOOL_CHARS + 1)}))
    assert out["error"]["code"] == "too_big"


def test_table_describe_unknown_table_suggests(rig):
    r = rig([reply(call("table_describe", table="dwh.purchase")), final("мусор")])
    result = r.ask(limits=TurnLimits(steps=2))
    content = json.loads([x for x in read_journal(result.journal) if x["kind"] == "tool.result"][0]["content"])
    assert content["ok"] is False and "dwh.purchases" in content["error"]["message"]


def test_source_search_and_describe_and_project_search(rig):
    r = rig(
        [
            reply(call("source_search", "a", query="supplier"), call("table_describe", "b", table="dwh.purchases", detail="full"), call("project_search", "c", query="закупки")),
            final("мусор"),
        ]
    )
    result = r.ask(limits=TurnLimits(steps=2))
    res = {x["name"]: x["content"] for x in read_journal(result.journal) if x["kind"] == "tool.result"}
    assert json.loads(res["source_search"].splitlines()[0])["tables_in_source"] == 2
    assert "dwh.purchases" in res["source_search"] and "amount" in res["table_describe"]
    assert "Закупки по поставщикам" in res["project_search"]
