"""Файлы как источники: осмотр, загрузка, замена (читает `analyst.local.files.FileService`, разбор — в изолированном процессе).

Источник-файл: запись в project.yaml (`type: file`) и `sources/<id>.import.yaml` (как прочитан файл, 4.10). Таблица лежит в `.local/tables`,
список таблиц — в `.local/tables/files.json`, чтобы после перезапуска службы таблицы подключались заново. Ответы человека на вопросы
по файлу хранятся в import.yaml и применяются при замене файла.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from analyst.service import analyses as an
from analyst.service import knowledge_svc as ks
from analyst.service import learn_svc
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service import yamlio
from analyst.service.errors import ServiceError
from analyst.service.files import write_json_atomic
from analyst.service.rpc import Context
from analyst.service.util import now, slug, unique
from analyst.service import i18n
from analyst.service.i18n import T

IMPORT_ORDER = ("format", "file", "shape", "sheet", "header_row", "encoding", "delimiter", "decimal", "answers", "header_names", "columns", "table")


def import_path(source_id: str) -> str:
    return f"sources/{source_id}.import.yaml"


def registry_path(root: Path) -> Path:
    return root / ".local" / "tables" / "files.json"


def registry(root: Path) -> dict[str, dict[str, Any]]:
    p = registry_path(root)
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


def file_fingerprints(root: Path) -> dict[str, str]:
    return {k: v.get("fingerprint", "") for k, v in sorted(registry(root).items())}


def _remember(root: Path, entry: Any) -> None:
    reg = registry(root)
    reg[entry.name.lower()] = {"path": str(entry.path), "fingerprint": entry.fingerprint, "rows": entry.rows}
    write_json_atomic(registry_path(root), reg)


def _forget(root: Path, table: str) -> None:
    reg = registry(root)
    if reg.pop(table.lower(), None) is not None:
        write_json_atomic(registry_path(root), reg)


async def restore(ex: Any, root: Path) -> None:
    """После перезапуска службы таблицы файлов подключаются заново (один раз на исполнителя)."""
    if getattr(ex, "_provenum_restored", False):
        return
    for name, info in registry(root).items():
        p = Path(info["path"])
        if p.is_file():
            await ex.add_table(name, p, kind="file")
    ex._provenum_restored = True  # noqa: SLF001


async def scratch_service(ctx: Context) -> Any:
    """Осмотр файла не привязан к проекту: отдельный исполнитель в папке данных программы."""
    import os

    from analyst.local.executor import LocalExecutor
    from analyst.local.files import FileService
    cache = ctx.services.setdefault("file_scratch", {})
    if "svc" not in cache:
        data = Path(os.environ.get("PROVENUM_LOCAL_DATA") or ctx.paths.appdata / "local")
        proj = ctx.paths.appdata / "file-inspect"
        proj.mkdir(parents=True, exist_ok=True)
        cache["ex"] = LocalExecutor(proj, data, "local", require_full=os.environ.get("PROVENUM_LOCAL_REQUIRE_FULL", "1") != "0",
                                    on_progress=an.local_progress(ctx))
        cache["svc"] = FileService(cache["ex"])
    await an.start_local(cache["ex"])
    return cache["svc"]


async def project_service(ctx: Context, root: Path) -> Any:
    from analyst.local.files import FileService

    ex = await an.local_executor(ctx, root)
    return FileService(ex)


def view(ctx: Context, root: Path, entry: dict[str, Any]) -> dict[str, Any]:
    path = entry["file"]["path"]
    missing = not Path(path).is_file()
    lim = entry.get("limits") or sv.DEFAULT_LIMITS
    warnings = [i18n.render_stored(w) for w in (entry.get("warnings") or [])]
    f: dict[str, Any] = {"path": path, "rows": int(entry["file"].get("rows", 0))}
    if entry["file"].get("sheet"):
        f["sheet"] = entry["file"]["sheet"]
    return {
        "id": entry["id"], "name": entry["name"], "kind": "file", "status": "file_missing" if missing else "ready",
        "statusText": T("s_file_svc_001") if missing else T("s_file_svc_002"), "level": int(entry.get("send_level", 2)),
        "tables": 1, "hidden": list(entry.get("hidden") or []), "dataUntil": ks.data_until(root, entry["id"]),
        "limits": {"seconds": int(lim.get("seconds", 60)), "rows": int(lim.get("rows", 1_000_000))},
        "readOnly": "yes", "warnings": warnings, "file": f, "favorites": list(entry.get("favorites") or []), "access": None,
    }


SAMPLE_LIMIT = 40
SAMPLE_BATCH = 2000


def first_values(root: Path, table: str, names: list[str]) -> dict[str, str | None]:
    """Первое непустое значение каждой колонки таблицы файла, коротко обрезанное: только для показа человеку.
    Нигде не сохраняется (ни в знаниях, ни в журнале), модели не уходит. Читаются первые строки готового файла таблицы, не весь."""
    from analyst.service.util import fmt_value

    reg = registry(root).get(table.lower())
    out: dict[str, str | None] = dict.fromkeys(names)
    if not reg or not reg.get("fingerprint"):
        return out
    path = root / ".local" / "tables" / f"{table.lower()}.{str(reg['fingerprint'])[:10]}.parquet"
    try:
        import pyarrow.parquet as pq

        want = set(names)
        for batch in pq.ParquetFile(path).iter_batches(batch_size=SAMPLE_BATCH, columns=names):
            for name in list(want):
                for v in batch.column(name).to_pylist():
                    if v is None or (isinstance(v, str) and not v.strip()):
                        continue
                    text = v.strip() if isinstance(v, str) else fmt_value(v)
                    out[name] = text if len(text) <= SAMPLE_LIMIT else text[: SAMPLE_LIMIT - 1] + "…"
                    want.discard(name)
                    break
            if not want:
                break
    except Exception:  # noqa: BLE001 - образец только украшение: нет файла или формат не прочитался, значит пусто
        return dict.fromkeys(names)
    return out


def import_record(root: Path, entry: dict[str, Any]) -> dict[str, Any]:
    """Запись о загрузке файла (колонки и типы), без чтения самих данных."""
    text = pj.files_of(root).read(entry["import"])
    rec = yamlio.load(text) if text else {}
    return rec if isinstance(rec, dict) else {}


def table_infos(root: Path, entry: dict[str, Any]) -> list[dict[str, Any]]:
    rec = import_record(root, entry)
    hidden = set(entry.get("hidden") or [])
    raw = (rec or {}).get("columns", [])
    sample = first_values(root, entry["table"], [c["name"] for c in raw])
    cols = [{"name": c["name"], "type": c["type"], "unit": None, "hidden": f"main.{entry['table']}.{c['name']}" in hidden, "note": "", "sample": sample.get(c["name"])} for c in raw]
    learned = learn_svc.learned_view(root, f"main.{entry['table']}", learn_svc.LOCAL, {learn_svc.LOCAL, entry["id"]})
    return [{"name": entry["table"], "source": entry["id"], "rows": int(entry["file"].get("rows", 0)), "selected": True, "comment": entry["name"], "columns": cols, **learned}]


def _warnings(res: Any) -> list[Any]:
    """Предупреждения о загрузке хранятся ключом и параметрами: слова показываются на нынешнем языке."""
    out: list[Any] = []
    if res.errors:
        out.append(i18n.stored(T("s_file_svc_003", errors=res.errors)))
    if res.dropped_totals:
        out.append(i18n.stored(T("s_file_svc_004", dropped_totals=res.dropped_totals)))
    return out


def _record_doc(record: dict[str, Any], res: Any, root: Path) -> str:
    rec = dict(record)
    if res.errors:
        rec["errors"] = {"rows": res.errors, "path": str(res.errors_path.relative_to(root)).replace("\\", "/") if res.errors_path else None}
    return yamlio.dump(yamlio.ordered(rec, IMPORT_ORDER))


def free_name(doc: dict[str, Any], name: str) -> str:
    """Свободное имя источника: «имя (2)», «имя (3)» … Имя и имя таблицы, которая из него получается, не заняты."""
    from analyst.local.files import table_name

    names = {e["name"].lower() for e in sv.entries(doc)}
    tables = {e.get("table") for e in sv.entries(doc)}
    for n in range(2, 1000):
        cand = f"{name} ({n})"[:80]
        if cand.lower() not in names and table_name(cand) not in tables:
            return cand
    return name


async def import_file(ctx: Context, root: Path, p: dict[str, Any]) -> dict[str, Any]:
    doc = pj.load_doc(root)
    name = p["name"].strip()
    if not name or len(name) > 80:
        raise ServiceError("bad_request", T("s_file_svc_005"))
    from analyst.local.files import table_name

    tname = table_name(p.get("table_base") or name)  # внутреннее имя таблицы (учебный проект даёт своё), человеку показывается имя источника
    taken_name = any(e["name"].lower() == name.lower() for e in sv.entries(doc))
    if taken_name or any(e.get("table") == tname for e in sv.entries(doc)):
        free = free_name(doc, name)  # понятный отказ с готовым свободным именем
        raise ServiceError("exists", T("s_file_svc_006" if taken_name else "s_file_svc_007"), T("s_file_name_free", name=free), detail=free)
    fs = await project_service(ctx, root)
    spec = {k: p[k] for k in ("path", "name", "sheet", "headerRow", "encoding", "delimiter", "decimal", "columns", "answers", "view") if k in p}
    if p.get("table_base"):
        spec["name"] = p["table_base"]
    res = await fs.import_file(spec)  # отказ без ответа на обязательный вопрос приходит как needs_answer
    sid = unique(slug(name, "file"), {e["id"] for e in sv.entries(doc)})
    entry = {
        "id": sid, "name": name, "type": "file", "table": res.entry.name, "send_level": 2, "hidden": [],
        "limits": dict(sv.DEFAULT_LIMITS), "import": import_path(sid),
        "file": {"path": str(Path(p["path"])), "rows": res.rows, **({"sheet": p["sheet"]} if p.get("sheet") else {})},
        "warnings": _warnings(res),
    }
    if res.errors:
        entry["errors"] = {"rows": res.errors, "path": str(res.errors_path.relative_to(root)).replace("\\", "/") if res.errors_path else None}
    sv.entries(doc).append(entry)
    _remember(root, res.entry)
    was = pj.trust_store(ctx).is_trusted(root)
    pj.files_of(root).apply({"project.yaml": pj.dump_doc(doc), import_path(sid): _record_doc(res.record, res, root)}, T("s_file_svc_008", name=name), now())
    pj.trust_store(ctx).refresh_if(root, was)
    ctx.emit({"type": "project.changed", "project": str(root)})
    return view(ctx, root, entry)


async def replace_file(ctx: Context, root: Path, source: str, path: str, accept: bool) -> dict[str, Any]:
    doc = pj.load_doc(root)
    entry = sv.find(doc, source)
    if entry.get("type") != "file":
        raise ServiceError("bad_request", T("s_file_svc_009"))
    text = pj.files_of(root).read(entry["import"])
    saved = yamlio.load(text) if text else None
    if not isinstance(saved, dict):
        raise ServiceError("bad_request", T("s_file_svc_010"), T("s_file_svc_011"))
    fs = await project_service(ctx, root)
    res, diffs = await fs.replace(saved, path, accept_changes=accept)
    if res is None:  # форма файла изменилась: сначала человек видит отличия
        return {"source": view(ctx, root, entry), "differences": diffs}
    entry["file"] = {**entry["file"], "path": str(Path(path)), "rows": res.rows}
    entry["warnings"] = _warnings(res)
    if res.errors:
        entry["errors"] = {"rows": res.errors, "path": str(res.errors_path.relative_to(root)).replace("\\", "/") if res.errors_path else None}
    else:
        entry.pop("errors", None)
    record = dict(res.record)
    record["answers"] = saved.get("answers") or record.get("answers") or {}
    _remember(root, res.entry)
    was = pj.trust_store(ctx).is_trusted(root)
    pj.files_of(root).apply({"project.yaml": pj.dump_doc(doc), entry["import"]: _record_doc(record, res, root)}, T("s_file_svc_012", name=entry['name']), now())
    pj.trust_store(ctx).refresh_if(root, was)
    learn_svc.drop_cache(ctx, root, learn_svc.LOCAL)
    learn_svc.mark_changed(root, {f"main.{entry['table']}"})  # данные другие: таблица изучится заново, когда понадобится
    ctx.emit({"type": "project.changed", "project": str(root)})
    return {"source": view(ctx, root, entry), "differences": diffs}


async def remove_file(ctx: Context, root: Path, doc: dict[str, Any], entry: dict[str, Any]) -> None:
    sv.entries(doc).remove(entry)
    was = pj.trust_store(ctx).is_trusted(root)
    pj.files_of(root).apply({"project.yaml": pj.dump_doc(doc), entry["import"]: None}, T("s_file_svc_013", name=entry['name']), now())
    pj.trust_store(ctx).refresh_if(root, was)
    _forget(root, entry["table"])
    from analyst.service import knowledge_svc as ks

    learn_svc.forget(root, {f"main.{entry['table']}"})
    cached = ctx.services.get("local_executors", {}).get(str(root))
    if cached is not None:
        await cached.drop_table(entry["table"])
