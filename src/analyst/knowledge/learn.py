"""Изучение базы целиком: найти, записать файлы, сообщить время и число запросов."""

from __future__ import annotations

import json
from pathlib import Path

from analyst.contracts import AnalystError, ErrorCode
from analyst.knowledge.discover import DiscoverConfig, Discoverer, Learned, Probe
from analyst.knowledge.model import FORMAT, fact_to_json
from analyst.knowledge.sqlfiles import SqlEvidence, read_sql_dir
from analyst.knowledge.store import KnowledgeStore


async def learn_project(
    executor: Probe,
    source: str,
    project: Path,
    *,
    sql_dir: Path | None = None,
    config: DiscoverConfig | None = None,
) -> Learned:
    """Читает базу через ``executor`` (автор CHECK), при наличии — папку ``.sql``; пишет ``<project>/knowledge/``."""
    cfg = config or DiscoverConfig()
    evidence: SqlEvidence | None = None
    if sql_dir is not None:
        # список колонок нужен для разбора .sql: берём из каталога тем же закрытым запросом
        from analyst.knowledge.schema import read_schema

        local_schema = getattr(executor, "schema", None)
        schema = await local_schema() if local_schema is not None else await read_schema(executor)
        evidence = read_sql_dir(sql_dir, {t.name: {c.name.lower() for c in t.columns} for t in schema.values()})
    try:
        learned = await Discoverer(executor, source, cfg, evidence).learn()
    finally:
        purge = getattr(executor, "purge_service", None)
        if purge is not None:
            purge()  # в конце работы служебных результатов на диске не остаётся
    if learned.status == "failed":
        # пустые знания поверх прежних хуже, чем явная неудача: ничего не пишем
        first = (learned.report.get("skipped") or [{}])[0]
        raise AnalystError(
            ErrorCode.INTERNAL,
            "Изучение не удалось: запросы к данным не выполнились"
            + (f" ({first.get('step', '?')}: {first.get('message', first.get('code', '?'))})" if first else "")
            + ". Прежние знания не тронуты.",
            "Повторите изучение; если повторится, посмотрите журнал.",
            retryable=True,
        )
    write_learned(project, learned)
    return learned


def write_learned(project: Path, learned: Learned) -> None:
    kd = Path(project) / "knowledge"
    auto = kd / "auto"
    auto.mkdir(parents=True, exist_ok=True)
    keep = set()
    not_learned = set(learned.report.get("not_learned", ()))
    for name, out in learned.tables.items():
        if name in not_learned:
            keep.add(f"{name}.json")  # таблица не изучена в этот раз: прежние знания остаются
            continue
        t = out.schema
        payload = {
            "format": FORMAT,
            "table": name,
            "kind": t.kind,
            "comment": t.comment,
            "rows_estimate": t.rows_estimate,
            "fingerprint": t.fingerprint,
            "checked_at": out.checked_at,
            "columns": [
                {"name": c.name, "type": c.type, "nullable": c.nullable, "comment": c.comment} for c in t.columns
            ],
            "facts": [fact_to_json(f) for f in out.facts],
        }
        fn = f"{name}.json"
        keep.add(fn)
        (auto / fn).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf8")
    for old in auto.glob("*.json"):
        if old.name not in keep:
            old.unlink()  # таблицы больше нет
    qs = [q.to_json() for q in learned.questions]
    old_q = kd / "questions.json"
    if not_learned and old_q.is_file():  # вопросы по неизученным таблицам тоже остаются
        try:
            qs += [x for x in json.loads(old_q.read_text(encoding="utf8"))["questions"] if x.get("table") in not_learned]
        except (OSError, ValueError, KeyError):
            pass
    (kd / "questions.json").write_text(
        json.dumps({"format": FORMAT, "questions": qs}, ensure_ascii=False, indent=1),
        encoding="utf8",
    )
    (kd / "report.json").write_text(json.dumps(learned.report, ensure_ascii=False, indent=1, default=str), encoding="utf8")
    _write_data_until(Path(project), learned, not_learned)
    if not (kd / "human.toml").is_file():
        KnowledgeStore(project)._append_human("")  # создаёт шаблон для живого аналитика


def open_knowledge(project: Path, mode: str = "auto") -> KnowledgeStore:
    from analyst.contracts import KnowledgeMode

    return KnowledgeStore(project, KnowledgeMode(mode))


def _write_data_until(project: Path, learned: Learned, not_learned: set[str]) -> None:
    """Точные последние дни дат таблиц: ``<проект>/.local/data_until.json`` (рядом со scan.json). В знания и в выдачу агенту не попадают."""
    path = project / ".local" / "data_until.json"
    tables: dict[str, dict[str, str]] = {}
    if path.is_file() and not_learned:  # частичное изучение: у неизученных таблиц прежние значения
        try:
            old = json.loads(path.read_text(encoding="utf8")).get("tables", {})
            tables = {k: v for k, v in old.items() if k in not_learned}
        except (OSError, ValueError):
            tables = {}
    tables.update(learned.date_max)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"format": FORMAT, "tables": tables}, ensure_ascii=False, indent=1), encoding="utf8")
