"""Технический журнал: diag.report, diag.save, diag.client. Журнал пишет сама служба (`diag.py`), эти команды его только показывают."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from analyst.service import diag
from analyst.service.errors import ServiceError
from analyst.service.i18n import T
from analyst.service.rpc import Context, rpc
from analyst.service.schema import enum, obj


def _report() -> dict[str, str]:
    return diag.report(lambda key, **kw: T(key, **kw))


@rpc("diag.report", obj())
async def diag_report(ctx: Context, p: dict[str, Any]) -> Any:
    return _report()


@rpc("diag.save", obj({"path": str}), op=True)
async def diag_save(ctx: Context, p: dict[str, Any]) -> Any:
    """Пишет тот же текст, что вернул diag.report, туда, куда выбрал человек. Никуда больше он не уходит."""
    target = Path(p["path"])
    if not target.is_absolute() or not target.parent.is_dir() or target.is_dir():
        raise ServiceError("bad_path", T("s_exports_008"), T("s_exports_009"))
    text = _report()["text"]
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise ServiceError("bad_path", T("s_diag_save_failed")) from None
    return {"path": str(target)}


@rpc("diag.client", obj({"kind": enum("screen", "promise", "core"), "name": str, "where": str}))
async def diag_client(ctx: Context, p: dict[str, Any]) -> Any:
    diag.client(p["kind"], p["name"], p["where"])
    return {}
