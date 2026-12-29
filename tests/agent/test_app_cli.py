"""Настройки источников, командная строка, вывод, фабрика для замера. Без сервера и без модели."""

from __future__ import annotations

import asyncio
import json
import sys
import types
from datetime import date

import pytest
from agent_stubs import ScriptedHuman, call, final, reply

from analyst import app as app_mod
from analyst import cli
from analyst.app import Paths, SettingsError, load_source_settings
from analyst.contracts import Question
from analyst.models import RecordedGateway


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture
def paths(tmp_path):
    own, shared = tmp_path / "own", tmp_path / "shared"
    write(shared / "pg.json", {"host": "127.0.0.1", "port": 5540, "admin": {"user": "a", "password": "PW-ADMIN"},
                               "reader": {"user": "rd", "password": "PW-READER"}, "writer": {"user": "w", "password": "PW-W"}})
    return Paths(own, shared)


def test_source_from_pg_json_reader(paths):
    write(paths.own / "sources.json", {"sources": {"demo": {"host": "127.0.0.1", "port": 5540, "database": "bench_clear",
                                                           "timezone": "Asia/Almaty", "ssl": "disable", "password": {"pg_json": "reader"}}}})
    s = load_source_settings("demo", paths)
    assert (s.user, s.password, s.timezone, s.database) == ("rd", "PW-READER", "Asia/Almaty", "bench_clear")
    assert "PW-READER" not in repr(s) and "PW-READER" not in repr(s.to_config())


def test_bench_source_without_file_uses_learning_server_with_explicit_timezone(paths):
    s = load_source_settings("bench_codes", paths)
    assert s.database == "bench_codes" and s.timezone == "UTC" and s.user == "rd"


def test_settings_errors_are_short_and_name_the_fix(paths):
    with pytest.raises(SettingsError, match="не описан"):
        load_source_settings("nope", paths)
    base = {"host": "h", "port": 1, "database": "d", "timezone": "UTC"}
    write(paths.own / "sources.json", {"sources": {"a": {**base, "password": "plain"}, "b": {k: v for k, v in base.items() if k != "timezone"} | {"password": {"pg_json": "reader"}},
                                                  "c": {**base}, "d": {**base, "password": {"x": 1}}}})
    with pytest.raises(SettingsError, match="пароль записан в файл"):
        load_source_settings("a", paths)
    with pytest.raises(SettingsError, match="timezone|Часовой пояс"):
        load_source_settings("b", paths)
    with pytest.raises(SettingsError, match="откуда брать пароль"):
        load_source_settings("c", paths)
    with pytest.raises(SettingsError, match="неизвестный способ"):
        load_source_settings("d", paths)


def test_source_password_from_keyring(paths, monkeypatch):
    fake = types.ModuleType("keyring")
    fake.get_password = lambda service, key: "PW-KEYRING" if key == "k1" else None
    monkeypatch.setitem(sys.modules, "keyring", fake)
    write(paths.own / "sources.json", {"sources": {"x": {"host": "h", "port": 1, "database": "d", "timezone": "UTC", "user": "u", "password": {"keyring": "k1"}},
                                                  "y": {"host": "h", "port": 1, "database": "d", "timezone": "UTC", "user": "u", "password": {"keyring": "k2"}}}})
    assert load_source_settings("x", paths).password == "PW-KEYRING"
    with pytest.raises(SettingsError, match="set-password k2"):
        load_source_settings("y", paths)


def test_missing_model_key_is_a_short_message(monkeypatch, tmp_path, paths):
    fake = types.ModuleType("keyring")
    fake.get_password = lambda service, key: None
    monkeypatch.setitem(sys.modules, "keyring", fake)
    monkeypatch.setenv("ANALYST_LOCAL", str(paths.own))
    monkeypatch.setenv("ANALYST_SHARED_LOCAL", str(paths.shared))
    lines: list[str] = []
    code = cli.main(["ask", "вопрос", "--source", "bench_clear"], write=lines.append)
    text = "\n".join(lines)
    assert code == 2 and "set_key anthropic" in text and "Traceback" not in text


def test_unknown_source_message(monkeypatch, paths):
    monkeypatch.setenv("ANALYST_LOCAL", str(paths.own))
    monkeypatch.setenv("ANALYST_SHARED_LOCAL", str(paths.shared))
    lines: list[str] = []
    assert cli.main(["ask", "в", "--source", "zzz"], gateway=RecordedGateway([]), write=lines.append) == 2
    assert "не описан" in lines[0]


def test_missing_knowledge_says_which_command_to_run(monkeypatch, paths):
    monkeypatch.setenv("ANALYST_LOCAL", str(paths.own))
    monkeypatch.setenv("ANALYST_SHARED_LOCAL", str(paths.shared))
    lines: list[str] = []
    code = cli.main(["ask", "в", "--source", "bench_clear", "--knowledge", "auto"], gateway=RecordedGateway([]), write=lines.append)
    text = "\n".join(lines)
    assert code == 2 and "нет изученных знаний" in text and "analyst.knowledge learn --project" in text and "Traceback" not in text


def test_terminal_human_accepts_number_text_and_eof():
    q = Question("Какая дата?", ("заказа", "отгрузки"), "период")
    out: list[str] = []
    assert asyncio.run(cli.TerminalHuman(lambda prompt: "2", out.append).answer(q)) == "отгрузки"
    assert asyncio.run(cli.TerminalHuman(lambda prompt: "по оплате", out.append).answer(q)) == "по оплате"

    def eof(prompt):
        raise EOFError

    assert asyncio.run(cli.TerminalHuman(eof, out.append).answer(q)) == "Реши сам."
    assert any("ВОПРОС АГЕНТА" in line for line in out) and any("влияет на: период" in line for line in out)


def test_make_for_bench(monkeypatch, paths):
    fake = types.ModuleType("keyring")
    fake.get_password = lambda service, key: "sk-test-123456" if service.endswith("model-key") else None
    monkeypatch.setitem(sys.modules, "keyring", fake)
    ts = types.SimpleNamespace(today=date(2024, 12, 31))
    application = app_mod.make(taskset=ts)
    assert isinstance(application, app_mod.Application) and application._today() == date(2024, 12, 31)
    assert app_mod.make()._today() == date.today()
    monkeypatch.setenv("ANALYST_KEY_NAME", "other")
    fake.get_password = lambda service, key: None
    with pytest.raises(SystemExit) as e:
        app_mod.make()
    assert "set_key other" in str(e.value)


def _project(tmp_path):
    root = tmp_path / "proj"
    auto = root / "knowledge" / "auto"
    auto.mkdir(parents=True)
    (auto / "public.dok.json").write_text(json.dumps({
        "format": 1, "table": "public.dok", "kind": "r", "comment": "СЕКРЕТНЫЙ-КОММЕНТАРИЙ документы", "rows_estimate": 777,
        "fingerprint": "fp", "checked_at": "2026-01-01T00:00:00+00:00",
        "columns": [{"name": "id", "type": "integer", "nullable": False, "comment": "СЕКРЕТНЫЙ-КОММЕНТАРИЙ колонки"},
                    {"name": "vid", "type": "smallint", "nullable": False, "comment": ""}],
        "facts": [{"id": "k-code0001", "kind": "code", "text": "СЕКРЕТНОЕ-ЗНАНИЕ vid: 1 — Приход", "data": {"column": "vid", "values": {"1": "Приход"}},
                   "status": "verified", "evidence": [], "affects_numbers": False}],
    }, ensure_ascii=False), encoding="utf-8")
    return root


def test_none_mode_shows_neither_comments_nor_facts_but_auto_does(tmp_path, paths):
    from datetime import date

    from analyst.agent.journal import read_journal
    from analyst.app import SourceSettings
    from analyst.contracts import KnowledgeMode, SendLevel, TurnLimits

    seen = {}
    outcomes = {}
    for mode in (KnowledgeMode.NONE, KnowledgeMode.AUTO, KnowledgeMode.CONFIRMED):
        project = _project(tmp_path / f"project-{mode.value}")  # у каждого режима своя папка проекта и своё хранилище знаний
        script = [
            reply(call("project_search", "a", query="документы")),
            reply(call("source_search", "b", query="dok")),
            reply(call("table_describe", "c", table="public.dok", detail="full")),
            final("мусор"),
        ]
        application = app_mod.Application(
            gateway=RecordedGateway(script), paths=Paths(tmp_path / f"own-{mode.value}", paths.shared),
            project_for=lambda s, project=project: project, today=lambda: date(2026, 1, 1),
            settings_for=lambda n: SourceSettings(n, "127.0.0.1", 1, "d", "u", "pw", "disable", "UTC"),
        )
        result = asyncio.run(application.run("Вопрос", source="demo", knowledge=mode, level=SendLevel.AGGREGATES, human=ScriptedHuman(), limits=TurnLimits(steps=12)))
        sent = "\n".join(json.dumps(r, ensure_ascii=False) for r in read_journal(result.journal) if r["kind"] == "model.sent")
        seen[mode] = sent
        outcomes[mode] = f"{result.status.value}: {result.reason}"  # чем закончился ход: при падении причина видна в сообщении
    for needle in ("СЕКРЕТНЫЙ-КОММЕНТАРИЙ", "СЕКРЕТНОЕ-ЗНАНИЕ", "Приход", "777"):
        assert needle not in seen[KnowledgeMode.NONE], f"в режиме none ушло: {needle}; ходы: {outcomes}"
        assert needle in seen[KnowledgeMode.AUTO], f"в режиме auto нет {needle}; ходы: {outcomes}"
        assert needle in seen[KnowledgeMode.CONFIRMED], f"в режиме confirmed нет {needle}; ходы: {outcomes}"
    assert "public.dok" in seen[KnowledgeMode.NONE] and "vid smallint" in seen[KnowledgeMode.NONE]


def _first_system(tmp_path, paths, mode, level=None, project=None):
    from analyst.agent.journal import read_journal
    from analyst.app import SourceSettings
    from analyst.contracts import SendLevel, TurnLimits

    project = project or _project(tmp_path)
    application = app_mod.Application(
        gateway=RecordedGateway([final("мусор")]), paths=Paths(tmp_path / f"own-{mode.value}", paths.shared),
        project_for=lambda s: project, today=lambda: date(2026, 1, 1),
        settings_for=lambda n: SourceSettings(n, "127.0.0.1", 1, "d", "u", "pw", "disable", "UTC"),
    )
    result = asyncio.run(application.run("Вопрос", source="demo", knowledge=mode, level=level or SendLevel.AGGREGATES, human=ScriptedHuman(), limits=TurnLimits(steps=1)))
    return next(r for r in read_journal(result.journal) if r["kind"] == "model.sent")


def _add_question(project):
    (project / "knowledge" / "questions.json").write_text(json.dumps({"format": 1, "questions": [
        {"id": "q-1", "text": "Какая дата главная: dt1 или dt2?", "options": ["dt1", "dt2"], "affects": "период", "why": "в таблице две даты", "impact": 5, "facts": [], "table": "public.dok"}]}, ensure_ascii=False), encoding="utf-8")


def test_first_step_has_schema_rows_facts_and_open_questions_only_with_knowledge(tmp_path, paths):
    from analyst.contracts import KnowledgeMode

    project = _project(tmp_path)
    _add_question(project)
    none = _first_system(tmp_path, paths, KnowledgeMode.NONE, project=project)["system"]
    auto = _first_system(tmp_path, paths, KnowledgeMode.AUTO, project=project)["system"]
    assert "public.dok" in none and "vid smallint" in none and "строк около" not in none and "Какая дата главная" not in none
    assert "строк около 777" in auto and "[verified] СЕКРЕТНОЕ-ЗНАНИЕ" in auto and "] Какая дата главная" in auto and "? [" in auto and "неизвестное" in auto
    assert auto.index("ДАННЫЕ: это данные") < auto.index("СЕКРЕТНЫЙ-КОММЕНТАРИЙ") < auto.index("КОНЕЦ ДАННЫХ")  # комментарий — в рамке
    assert "без описания: 0" in auto and "без описания: 1" in none  # у таблицы есть комментарий базы


@pytest.mark.parametrize("level", ["1", "3"])
def test_describe_refuses_levels_one_and_three_before_any_model_call(monkeypatch, paths, level):
    monkeypatch.setenv("ANALYST_LOCAL", str(paths.own))
    monkeypatch.setenv("ANALYST_SHARED_LOCAL", str(paths.shared))
    gateway = RecordedGateway([final("мусор")])
    for command in (["describe", "--source", "bench_clear", "--level", level],):
        lines: list[str] = []
        assert cli.main(command, gateway=gateway, write=lines.append) == 2
        text = "\n".join(lines)
        assert "ещё не готов" in text and "--level 2" in text and "Traceback" not in text
    assert gateway.calls == 0


def test_application_and_the_command_line_accept_all_three_levels(tmp_path, paths):
    from analyst.agent.policy import ensure_level_supported
    from analyst.contracts import SendLevel

    for level in (SendLevel.SCHEMA, SendLevel.AGGREGATES, SendLevel.ROWS):
        ensure_level_supported(level)  # отказа нет
    gateway = RecordedGateway([])
    for level in ("1", "2", "3"):  # командная строка вопроса принимает уровень и не отказывает до обращения к источнику
        lines: list[str] = []
        cli.main(["ask", "в", "--source", "no_such_source_for_levels", "--level", level], gateway=gateway, write=lines.append)
        assert "ещё не готов" not in "\n".join(lines)


def test_big_database_gets_a_map_with_what_is_not_shown(tmp_path, paths, monkeypatch):
    from analyst.agent import context
    from analyst.contracts import KnowledgeMode

    monkeypatch.setattr(context, "SCHEMA_CHAR_BUDGET", 50)
    system = _first_system(tmp_path, paths, KnowledgeMode.AUTO)["system"]
    assert "Схема не поместилась" in system and "table_describe" in system and "source_search" in system
    assert "public.dok (строк около 777): колонок 2, знаний 1" in system and "vid smallint" not in system


def test_row_count_stands_once_in_the_table_header_with_its_fact_number(tmp_path, paths):
    from analyst.contracts import KnowledgeMode

    project = _project(tmp_path)
    auto_file = project / "knowledge" / "auto" / "public.dok.json"
    data = json.loads(auto_file.read_text(encoding="utf-8"))
    data["facts"].append({"id": "k-rows0001", "kind": "table", "text": "Строк: 777", "data": {"rows_estimate": 777}, "status": "verified", "evidence": [], "affects_numbers": False})
    auto_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    system = _first_system(tmp_path, paths, KnowledgeMode.AUTO, project=project)["system"]
    assert "public.dok (строк около 777, k-rows0001)" in system and system.count("777") == 1  # один раз, в заголовке


def test_first_step_prefix_is_identical_for_two_questions_on_one_base(tmp_path, paths):
    """Схема в system, вопрос в первом сообщении: system одинаков между ходами по одной базе, кеш работает."""
    from analyst.contracts import KnowledgeMode

    project = _project(tmp_path)
    a = _first_system(tmp_path / "a", paths, KnowledgeMode.AUTO, project=project)["system"]
    b = _first_system(tmp_path / "b", paths, KnowledgeMode.AUTO, project=project)["system"]
    assert a == b


def test_agent_knowledge_is_per_turn_in_a_bench_run_and_persisted_otherwise(tmp_path):
    from analyst.contracts import FactKind, KnowledgeMode

    project = _project(tmp_path)
    for persist in (False, True):
        provider = app_mod.StoreProvider(lambda s: project, persist_agent=persist)
        store = provider("demo", KnowledgeMode.AUTO)
        store.add_assumed("public.dok", FactKind.DATE, "Главная дата — id", {"column": "id", "role": "main"})
        assert any(f.text == "Главная дата — id" for f in store.facts())
        again = provider("demo", KnowledgeMode.AUTO)
        assert any(f.text == "Главная дата — id" for f in again.facts()) is persist
        assert (project / "knowledge" / "agent.json").exists() is persist
        (project / "knowledge" / "agent.json").unlink(missing_ok=True)


def test_make_does_not_persist_agent_knowledge(monkeypatch):
    fake = types.ModuleType("keyring")
    fake.get_password = lambda service, key: "sk-test-123456"
    monkeypatch.setitem(sys.modules, "keyring", fake)
    assert app_mod.make()._provider._persist is False
