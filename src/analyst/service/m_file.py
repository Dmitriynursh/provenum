"""file.inspect, file.import, file.replace"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from analyst.service import file_svc as fsv
from analyst.service import i18n
from analyst.service import projects as pj
from analyst.service.rpc import Context, rpc
from analyst.service.util import in_language
from analyst.service.schema import enum, list_of, map_of, obj, opt
from analyst.service.util import cell

COLUMN = obj({"name": str, "type": enum("text", "integer", "decimal", "float", "date", "datetime", "boolean", "other"), "include": bool})
DECIMAL = enum(",", ".")


_in_language = in_language


@rpc("file.inspect", obj({"path": str}, {"sheet": str, "headerRow": int, "encoding": str, "delimiter": str, "decimal": DECIMAL, "answers": map_of(str)}))
async def file_inspect(ctx: Context, p: dict[str, Any]) -> Any:
    fs = await fsv.scratch_service(ctx)
    res = await fs.inspect(p["path"], **{k: p[k] for k in ("sheet", "headerRow", "encoding", "delimiter", "decimal", "answers") if k in p})
    res = _in_language(res)
    if len(res.get("sheets") or []) > 1 and res.get("sheet"):  # книга с несколькими листами: имя по умолчанию называет лист, листы одной книги не спорят за имя
        res["name"] = f"{Path(p['path']).stem} — {res['sheet']}"
    res["preview"] = [[cell(v) for v in row] for row in res.get("preview", [])]
    if res.get("loaded") is not None:
        res["loaded"] = [None if row is None else [cell(v) for v in row] for row in res["loaded"]]
    return res


@rpc("file.import", obj({"project": str, "path": str, "name": str, "sheet": opt(str), "headerRow": int,
                          "columns": list_of(COLUMN), "answers": map_of(str)},
                         {"encoding": str, "delimiter": str, "decimal": DECIMAL, "view": str}), op=True)
async def file_import(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    pj.require_trusted(ctx, root)
    return _in_language(await fsv.import_file(ctx, root, p))


@rpc("file.replace", obj({"project": str, "source": str, "path": str}, {"acceptChanges": bool}), op=True)
async def file_replace(ctx: Context, p: dict[str, Any]) -> Any:
    root = pj.norm(p["project"])
    pj.load_doc(root)
    pj.require_trusted(ctx, root)
    return _in_language(await fsv.replace_file(ctx, root, p["source"], p["path"], bool(p.get("acceptChanges"))))
