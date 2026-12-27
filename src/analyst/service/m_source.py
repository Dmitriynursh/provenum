"""Команды источников: source.*."""

from __future__ import annotations

from typing import Any

from analyst.service import analyses as an
from analyst.service import learn_svc
from analyst.service import projects as pj
from analyst.service import sources as sv
from analyst.service import views
from analyst.service.errors import ServiceError
from analyst.service.rpc import Context, rpc
from analyst.service.schema import enum, list_of, obj
from analyst.service.util import unique
from analyst.service.i18n import T

PG = obj({"host": str, "port": int, "database": str, "user": str, "ssl": enum("disable", "prefer", "require", "verify-full")})


def _check_pg(pg: dict[str, Any]) -> None:
    if not pg["host"].strip() or not pg["database"].strip() or not pg["user"].strip():
        raise ServiceError("bad_request", T("s_m_source_001"))
    if not (1 <= pg["port"] <= 65535):
        raise ServiceError("bad_request", T("s_m_source_002"))


@rpc("source.test", obj({"pg": PG, "password": str}))
async def source_test(ctx: Context, p: dict[str, Any]) -> Any:
    _check_pg(p["pg"])
    return await sv.test_connection(ctx, p["pg"], p["password"])


@rpc("source.connect", obj({"project": str, "name": str, "pg": PG, "password": str, "tables": list_of(str),
                            "trustExtensions": list_of(str), "acceptWarnings": bool}), op=True)
async def source_connect(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    pj.require_trusted(ctx, root)
    _check_pg(p["pg"])
    name = p["name"].strip()
    if not name or len(name) > 80:
        raise ServiceError("bad_request", T("s_m_source_003"))
    if any(e["name"].lower() == name.lower() for e in sv.entries(doc)):
        raise ServiceError("exists", T("s_m_source_004"))
    report = await sv.test_connection(ctx, p["pg"], p["password"], p["trustExtensions"])
    if not report["ok"]:
        err = report["error"]
        raise ServiceError(err["code"], err["message"], err.get("hint"))
    warnings = list(report["warnings"])
    if (warnings or report["readOnly"] != "yes") and not p["acceptWarnings"]:
        raise ServiceError(
            "warnings_not_accepted",
            T("s_m_source_warn_head") + " " + " ".join(warnings or [T("s_m_source_005")]),
            T("s_m_source_006"),
        )
    known = {t["name"] for t in report["tables"]}
    missing = [t for t in p["tables"] if t not in known]
    if missing:
        raise ServiceError("bad_request", T("s_m_source_007", join=', '.join(missing[:5])))
    ext_known = {e["name"] for e in report["extensions"]}
    bad_ext = [e for e in p["trustExtensions"] if e not in ext_known]
    if bad_ext:
        raise ServiceError("bad_request", T("s_m_source_008", join=', '.join(bad_ext)))
    taken = {e["id"] for e in sv.entries(doc)}
    sid = unique(slug_id(name), taken)
    entry = {
        "id": sid, "name": name, "type": "postgres",
        "pg": {k: p["pg"][k] for k in ("host", "port", "database", "user", "ssl")},
        "tables": list(p["tables"] or sorted(known)), "trust_extensions": list(p["trustExtensions"]),
        "send_level": 2, "hidden": [], "limits": dict(sv.DEFAULT_LIMITS),
        "read_only": report["readOnly"], "warnings": warnings,
    }
    ctx.secrets.set(sv.secret_name(doc, sid), p["password"])  # пароль сразу в хранилище Windows, в проект не попадает
    sv.entries(doc).append(entry)
    pj.save_doc(ctx, root, doc, T("s_m_source_009", name=name))
    sv.mark_down(ctx, doc, sid, None)
    ctx.emit({"type": "project.changed", "project": str(root)})
    return sv.view(ctx, doc, entry, root=root)


def slug_id(name: str) -> str:
    from analyst.service.util import slug

    return slug(name, "source")


@rpc("source.password", obj({"project": str, "source": str, "password": str}, {"user": str, "acceptWarnings": bool}), op=True)
async def source_password(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    entry = sv.find(doc, p["source"])
    sv.require_postgres(entry)
    user = p.get("user", entry["pg"]["user"]).strip()
    changed = user != entry["pg"]["user"]
    if not user or len(user) > 128:
        raise ServiceError("bad_request", T("s_acc_bad_user"))
    report = await sv.test_connection(ctx, {**entry["pg"], "user": user}, p["password"], entry.get("trust_extensions") or [])
    if not report["ok"]:
        err = report["error"]
        raise ServiceError(err["code"], err["message"], err.get("hint"))
    warnings = list(report["warnings"])
    if changed and (warnings or report["readOnly"] != "yes") and not p.get("acceptWarnings"):
        raise ServiceError("warnings_not_accepted", T("s_m_source_warn_head") + " " + " ".join(warnings or [T("s_m_source_005")]), T("s_m_source_006"))
    if changed:  # сервер и база прежние: анализы, знания и дашборды остаются, права и видимые строки могли стать другими
        entry["pg"] = {**entry["pg"], "user": user}
        entry["read_only"], entry["warnings"] = report["readOnly"], warnings
        pj.save_doc(ctx, root, doc, T("s_acc_label", name=entry["name"]))
        learn_svc.account_changed(ctx, root, doc, entry["id"])
        ctx.emit({"type": "project.changed", "project": str(root)})
    ctx.secrets.set(sv.secret_name(doc, entry["id"]), p["password"])
    sv.drop_executor(ctx, root, entry["id"])
    sv.mark_down(ctx, doc, entry["id"], None)
    return sv.view(ctx, doc, entry, root=root)


@rpc("source.preview", obj({"project": str, "source": str, "level": enum(1, 2, 3)}, {"hidden": list_of(str)}))
async def source_preview(ctx: Context, p: dict[str, Any]) -> Any:
    from analyst.service import preview_svc

    root = pj.norm(p["project"])
    bad = [h for h in p.get("hidden", []) if not sv.COLUMN_PATH.match(h)]
    if bad:
        raise ServiceError("bad_request", T("s_m_source_014", p1=bad[0]))
    return await preview_svc.preview(ctx, root, p["source"], p["level"], p.get("hidden"))


@rpc("source.update", obj({"project": str, "source": str}, {
    "name": str, "level": enum(1, 2, 3), "hidden": list_of(str), "tables": list_of(str), "favorites": list_of(str),
    "limits": obj({"seconds": int, "rows": int}),
}), op=True)
async def source_update(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    entry = sv.find(doc, p["source"])
    if "level" in p:
        entry["send_level"] = int(p["level"])
    if "name" in p:
        name = p["name"].strip()
        if not name or len(name) > 80:
            raise ServiceError("bad_request", T("s_m_source_012"))
        if any(e["name"].lower() == name.lower() and e["id"] != entry["id"] for e in sv.entries(doc)):
            raise ServiceError("exists", T("s_m_source_013"))
        entry["name"] = name
    was_hidden = list(entry.get("hidden") or [])
    if "hidden" in p:
        bad = [h for h in p["hidden"] if not sv.COLUMN_PATH.match(h)]
        if bad:
            raise ServiceError("bad_request", T("s_m_source_014", p1=bad[0]))
        entry["hidden"] = sorted(dict.fromkeys(p["hidden"]))
    if "tables" in p:
        entry["tables"] = list(dict.fromkeys(p["tables"]))
    if "favorites" in p:
        from analyst.service import table_svc

        entry["favorites"] = table_svc.check_favorites(entry, p["favorites"])
    if "limits" in p:
        lim = p["limits"]
        if not (1 <= lim["seconds"] <= 3600) or not (1 <= lim["rows"] <= 10_000_000):
            raise ServiceError("bad_request", T("s_m_source_015"))
        entry["limits"] = {"seconds": lim["seconds"], "rows": lim["rows"]}
    pj.save_doc(ctx, root, doc, T("s_m_source_016", name=entry['name']))
    if "hidden" in p:
        learn_svc.visibility_changed(ctx, root, entry["id"], was_hidden, entry["hidden"])
    sv.drop_executor(ctx, root, entry["id"])
    ctx.emit({"type": "project.changed", "project": str(root)})
    if entry.get("type") == "file":
        from analyst.service import file_svc

        return file_svc.view(ctx, root, entry)
    return sv.view(ctx, doc, entry, root=root)


@rpc("source.remove", obj({"project": str, "source": str}), op=True)
async def source_remove(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    entry = sv.find(doc, p["source"])
    if entry.get("type") == "file":
        from analyst.service import file_svc

        await file_svc.remove_file(ctx, root, doc, entry)
        ctx.emit({"type": "project.changed", "project": str(root)})
        return views.project_view(ctx, root)
    sv.entries(doc).remove(entry)
    pj.save_doc(ctx, root, doc, T("s_m_source_017", name=entry['name']))
    ctx.secrets.delete(sv.secret_name(doc, entry["id"]))
    sv.drop_executor(ctx, root, entry["id"])
    import shutil

    shutil.rmtree(sv.results_dir(root, entry["id"]), ignore_errors=True)
    ctx.emit({"type": "project.changed", "project": str(root)})
    return views.project_view(ctx, root)


@rpc("source.tables", obj({"project": str}, {"source": str, "search": str}))
async def source_tables(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    doc = pj.load_doc(root)
    pj.require_trusted(ctx, root)
    chosen = [sv.find(doc, p["source"])] if p.get("source") else list(sv.entries(doc))
    needle = (p.get("search") or "").strip().lower()
    out: list[dict[str, Any]] = []
    for entry in chosen:
        if entry.get("type") == "file":
            from analyst.service import file_svc

            out.extend({**t, "access": True} for t in file_svc.table_infos(root, entry) if not needle or needle in t["name"].lower() or any(needle in c["name"].lower() for c in t["columns"]))
            continue
        ex = await sv.get_executor(ctx, root, doc, entry)
        hidden = set(entry.get("hidden") or [])
        await learn_svc.catalog(ctx, root, doc, entry["id"])  # по нему проверка до запуска говорит, какие таблицы ещё не изучены
        sv.mark_down(ctx, doc, entry["id"], None)  # источник ответил: отметка «недоступен» больше не верна
        selected = set(entry.get("tables") or [])
        tables: dict[str, dict[str, Any]] = {}
        for r in await sv.catalog_columns(ex):
            name = f"{r['schema_name']}.{r['table_name']}"
            t = tables.setdefault(name, {
                "name": name, "source": entry["id"], "rows": r["rows_estimate"] if (r["rows_estimate"] or -1) >= 0 else None,
                "selected": (not selected) or name in selected, "comment": r["table_comment"] or "", "columns": [],
            })
            t["access"] = bool(r.get("can_read", True))
            t["columns"].append({
                "name": r["column_name"], "type": an.column_type(r["column_type"]), "typeName": r["column_type"], "unit": None,
                "hidden": f"{name}.{r['column_name']}" in hidden, "note": r["column_comment"] or "",
            })
        for t in tables.values():
            if needle and needle not in t["name"].lower() and not any(needle in c["name"].lower() for c in t["columns"]):
                continue
            out.append({**t, **learn_svc.learned_view(root, t["name"], entry["id"], {learn_svc.LOCAL})})
    return out
