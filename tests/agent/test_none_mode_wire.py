"""Режим «без знаний» доказан по самому телу запроса, которое уходит модели (заглушка на 127.0.0.1): ни комментарии, ни факты,
ни точная дата, ни решения человека, ни заметки в него не попадают. В режимах «авто» и «подтверждено» то, что положено, уходит."""

from __future__ import annotations

import asyncio
import http.server
import json
import threading
from datetime import date
from decimal import Decimal

import pytest
from agent_stubs import ScriptedHuman
from test_app_cli import _project, paths  # noqa: F401 - фикстура paths

from analyst import app as app_mod
from analyst.app import Paths, SourceSettings
from analyst.contracts import KnowledgeMode, SendLevel, TurnLimits
from analyst.models import OpenAICompatGateway
from analyst.models.keys import Secret
from analyst.models.pricing import Price, PriceTable

EXACT_DATE = "2024-07-29"
NEEDLES_FACTS = ("СЕКРЕТНЫЙ-КОММЕНТАРИЙ", "СЕКРЕТНОЕ-ЗНАНИЕ", "Приход", "777")
DECISION = "РЕШЕНИЕ-ЧЕЛОВЕКА-ПРО-ТАБЛИЦУ"
NOTE = "ЗАМЕТКА-ЧЕЛОВЕКА-ИЗ-ДРУГОЕ"


def knowledge_project(base):
    root = _project(base)
    (root / ".local").mkdir(parents=True, exist_ok=True)
    (root / ".local" / "data_until.json").write_text(json.dumps({"format": 1, "tables": {"public.dok": {"dt": EXACT_DATE}}}), encoding="utf-8")
    answers = {"format": 1, "answers": {"q-test0001": {
        "kind": "note", "subject": "public.dok", "table": "public.dok", "option": "other", "label": "другое", "note": NOTE, "at": "2026-01-01T00:00:00+00:00",
        "effects": [{"op": "add", "fact": "k-human0001", "table": "public.dok", "kind": "rule", "text": DECISION, "data": {}, "status": "confirmed"}],
        "fingerprints": {}}}}
    (root / "knowledge" / "answers.json").write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
    return root


class Wire:
    def __init__(self) -> None:
        self.bodies: list[str] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                outer.bodies.append(self.rfile.read(int(self.headers.get("content-length", 0))).decode("utf-8"))
                body = json.dumps({"choices": [{"message": {"role": "assistant", "content": "мусор"}, "finish_reason": "stop"}],
                                   "usage": {"prompt_tokens": 10, "completion_tokens": 2}}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def wire():
    w = Wire()
    yield w
    w.server.shutdown()


def run_mode(tmp_path, paths, wire, mode):
    project = knowledge_project(tmp_path / f"project-{mode.value}")
    gw = OpenAICompatGateway("stub-model", base_url=wire.url, key=lambda: Secret("sk-test-wire"),
                             prices=PriceTable({"openai_compat/stub-model": Price(Decimal(1), Decimal(1), Decimal(1), Decimal(1))}))
    application = app_mod.Application(
        gateway=gw, paths=Paths(tmp_path / f"own-{mode.value}", paths.shared), project_for=lambda s: project, today=lambda: date(2026, 1, 1),
        settings_for=lambda n: SourceSettings(n, "127.0.0.1", 1, "d", "u", "pw", "disable", "UTC"),
    )
    start = len(wire.bodies)
    result = asyncio.run(application.run("Вопрос", source="demo", knowledge=mode, level=SendLevel.AGGREGATES, human=ScriptedHuman(), limits=TurnLimits(steps=3)))
    return "\n".join(wire.bodies[start:]), f"{result.status.value}: {result.reason}"


def test_none_mode_sends_no_knowledge_in_the_request_body(tmp_path, paths, wire):
    body, outcome = run_mode(tmp_path, paths, wire, KnowledgeMode.NONE)
    assert body, f"запрос не дошёл до заглушки; ход: {outcome}"
    for needle in (*NEEDLES_FACTS, EXACT_DATE, DECISION, NOTE):
        assert needle not in body, f"в режиме none в запросе есть {needle}; ход: {outcome}"
    assert "public.dok" in body and "vid" in body  # схема (имена и типы) уходит всегда


@pytest.mark.parametrize("mode", [KnowledgeMode.AUTO, KnowledgeMode.CONFIRMED])
def test_other_modes_send_knowledge_but_never_the_exact_date(tmp_path, paths, wire, mode):
    body, outcome = run_mode(tmp_path, paths, wire, mode)
    for needle in NEEDLES_FACTS:
        assert needle in body, f"в режиме {mode.value} нет {needle}; ход: {outcome}"
    assert EXACT_DATE not in body  # точный день хранится только в .local и модели не уходит
    if mode is KnowledgeMode.CONFIRMED:
        assert DECISION in body, outcome  # решение человека — в режиме «подтверждено»
    else:
        assert DECISION not in body  # в режиме «авто» решений человека нет


def test_instructions_ask_for_unit_and_filter_and_treat_confirmed_knowledge_as_decisions():
    from analyst.agent.context import load_instructions

    text = load_instructions()
    assert "называй единицу" in text and "отбор" in text and "а не просто" in text  # единица и отбор в тексте ответа
    assert "не выбирай молча: спроси через ask_user" in text  # несколько прочтений — спросить
    assert "confirmed — решения человека" in text and "Это не предположения" in text  # решения человека не подаются как предположения
    assert "assumed — предположение" in text


def test_tool_descriptions_follow_the_dialect_and_postgres_text_is_untouched():
    from analyst.agent.tools import TOOL_SPECS, TOOL_SPECS_WORK, specs_for

    assert specs_for("PostgreSQL", False) is TOOL_SPECS and specs_for("PostgreSQL", True) is TOOL_SPECS_WORK  # для базы ни байта не изменилось
    duck = specs_for("DuckDB", True)
    blob = json.dumps([[s.name, s.description, s.schema] for s in duck], ensure_ascii=False)
    assert "PostgreSQL" not in blob and "DuckDB" in blob and [s.name for s in duck] == [s.name for s in TOOL_SPECS_WORK]


def test_level_one_context_has_no_notes_rules_row_counts_or_facts_and_names_the_dialect():
    from analyst.agent.context import ContextInputs, schema_text
    from analyst.contracts import Column, Fact, FactKind, FactStatus, Table

    t = Table("main.rides", (Column("amount", "DECIMAL(18,2)"),), comment="Таблица с тайной 12345", rows_estimate=999)
    rule = Fact("k-rule0001", "main.rides", FactKind.RULE, "статус = 'закрыт'", {}, FactStatus.CONFIRMED, (), True)
    base = dict(instructions="x", project_notes="ЗАМЕТКА-С-ЗНАЧЕНИЕМ-777", source="local", mode=KnowledgeMode.CONFIRMED, tables=(t,), facts=(rule,), task="", dialect="DuckDB")
    one = schema_text(ContextInputs(level=SendLevel.SCHEMA, **base))
    two = schema_text(ContextInputs(level=SendLevel.AGGREGATES, **base))
    for secret in ("тайной 12345", "999", "ЗАМЕТКА-С-ЗНАЧЕНИЕМ-777", "закрыт", "Подтверждённые правила"):
        assert secret not in one, secret
        assert secret in two, secret  # на уровне 2 заметки, комментарии, число строк и правила остаются
    assert "Диалект: DuckDB" in one and "main.rides: amount DECIMAL(18,2)" in one and "Значений из данных ты не видишь" in one
