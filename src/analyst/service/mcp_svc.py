"""Внешние инструменты в службе: настройки, список инструментов и вызов из хода с согласия человека.

Настройки лежат у программы (`appdata/mcp.json`), а не в проекте: чужой проект не может принести с собой команду, которую программа запустит.
Ключи и значения переменных — в хранилище Windows. Описание и схема инструмента запоминаются при проверке: модель видит то, что видел
человек, когда включал инструмент, даже если сервер потом их поменял. До согласия человека сервер в ходе не запускается вовсе.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from analyst.contracts import ToolSpec
from analyst.service.errors import ServiceError
from analyst.service.files import write_json_atomic
from analyst.service.i18n import T

if TYPE_CHECKING:
    from analyst.agent.runtime import ToolOutcome
    from analyst.mcp import McpClient

MAX_SERVERS, MAX_ON, MAX_SCHEMA, MAX_ARGS = 20, 40, 20_000, 20_000
PREFIX = "ext_"


def _path(ctx: Any):
    return ctx.paths.appdata / "mcp.json"


def _read(ctx: Any) -> list[dict[str, Any]]:
    try:
        data = json.loads(_path(ctx).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data["servers"] if isinstance(data, dict) and isinstance(data.get("servers"), list) else []


def _write(ctx: Any, servers: list[dict[str, Any]]) -> None:
    write_json_atomic(_path(ctx), {"v": 1, "servers": servers})


def _secret_name(sid: str) -> str:
    return f"mcp:{sid}"


def _secrets(ctx: Any, sid: str) -> dict[str, Any]:
    try:
        data = json.loads(ctx.secrets.get(_secret_name(sid)) or "{}")
    except ValueError:
        data = {}
    return {"env": data.get("env") or {}, "key": data.get("key") or ""}


def view(ctx: Any) -> dict[str, Any]:
    """Для окна: без ключей и значений переменных, только их имена."""
    out = []
    for s in _read(ctx):
        kept = _secrets(ctx, s["id"])
        out.append({"id": s["id"], "name": s["name"], "kind": s["kind"], "on": bool(s.get("on")), "command": s.get("command", ""), "args": s.get("args", []), "url": s.get("url", ""),
                    "envNames": sorted(kept["env"]), "hasKey": bool(kept["key"]),
                    "tools": [{k: t.get(k, "") for k in ("name", "title", "description")} | {"on": bool(t.get("on")), "changed": bool(t.get("changed"))} for t in s.get("tools", [])]})
    return {"servers": out}


def _one(servers: list[dict[str, Any]], sid: str) -> dict[str, Any]:
    s = next((x for x in servers if x["id"] == sid), None)
    if s is None:
        raise ServiceError("not_found", T("s_mcp_gone"))
    return s


def save(ctx: Any, p: dict[str, Any]) -> dict[str, Any]:
    servers = _read(ctx)
    old = _one(servers, p["id"]) if p.get("id") else None
    if old is None and len(servers) >= MAX_SERVERS:
        raise ServiceError("bad_request", T("s_mcp_too_many"))
    name = p["name"].strip()[:60]
    if not name:
        raise ServiceError("bad_request", T("s_mcp_need_name"))
    sid = old["id"] if old else secrets.token_hex(4)
    kept = _secrets(ctx, sid)
    given = {k.strip(): v for k, v in (p.get("env") or {}).items()}
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k) for k in given):
        raise ServiceError("bad_request", T("s_mcp_bad_env"))
    made: dict[str, Any] = {"id": sid, "name": name, "kind": p["kind"], "on": bool(p.get("on", True))}
    if p["kind"] == "command":
        command = (p.get("command") or "").strip()
        if not command:
            raise ServiceError("bad_request", T("s_mcp_need_command"))
        made.update(command=command, args=[a for a in p.get("args") or [] if a])
        # пустое значение — «оставить сохранённое»; имя, которого в списке нет, удаляется
        env = {k: v or kept["env"].get(k, "") for k, v in given.items()}
        new = {"env": {k: v for k, v in env.items() if v}, "key": ""}
        same = old is not None and all(old.get(k) == made[k] for k in ("kind", "command", "args"))
    else:
        url = (p.get("url") or "").strip()
        key = (p.get("key") or "").strip()
        same = old is not None and old.get("kind") == "http" and old.get("url") == url
        if kept["key"] and not key and not p.get("forgetKey"):
            if old is not None and old.get("kind") == "http" and _host(old.get("url", "")) != _host(url):
                raise ServiceError("bad_request", T("s_model_key_again"))  # сохранённый ключ на другой адрес не уходит
            key = kept["key"]
        _check_url(url, bool(key))
        made["url"] = url
        new = {"env": {}, "key": key}
    # другая команда или адрес — другой сервер: прежние разрешения к нему не относятся
    made["tools"] = old.get("tools", []) if old and same else []
    if new != kept:
        if new["env"] or new["key"]:
            ctx.secrets.set(_secret_name(sid), json.dumps(new, ensure_ascii=False))
        else:
            ctx.secrets.delete(_secret_name(sid))
    _write(ctx, [made if x["id"] == sid else x for x in servers] if old else [*servers, made])
    return {**view(ctx), "id": sid}


def _host(url: str) -> tuple[str, str, int | None]:
    p = urlsplit(url)
    return p.scheme, (p.hostname or "").lower(), p.port


def _check_url(url: str, has_key: bool) -> None:
    from analyst.models.wire import is_loopback

    try:
        p = urlsplit(url)
        fine = p.scheme in ("http", "https") and bool(p.hostname) and not (p.username or p.password or p.fragment) and (p.port is None or p.port > 0)
    except ValueError:
        fine = False
    if not fine:
        raise ServiceError("bad_request", T("s_mcp_bad_url"))
    if has_key and p.scheme == "http" and not is_loopback(url):
        raise ServiceError("bad_request", T("s_mcp_key_http"))


def remove(ctx: Any, sid: str) -> dict[str, Any]:
    servers = _read(ctx)
    _one(servers, sid)
    ctx.secrets.delete(_secret_name(sid))
    _write(ctx, [s for s in servers if s["id"] != sid])
    return view(ctx)


def set_tools(ctx: Any, sid: str, names: list[str]) -> dict[str, Any]:
    servers = _read(ctx)
    s = _one(servers, sid)
    others = sum(1 for x in servers if x is not s for t in x.get("tools", []) if t.get("on"))
    if others + len(set(names)) > MAX_ON:
        raise ServiceError("bad_request", T("s_mcp_many_tools", n=MAX_ON))
    for t in s.get("tools", []):
        t["on"] = t["name"] in names
        t["changed"] = False
    _write(ctx, servers)
    return view(ctx)


def client_for(ctx: Any, s: Mapping[str, Any]) -> McpClient:
    from analyst.mcp import McpClient

    kept = _secrets(ctx, s["id"])
    return McpClient.program(s["command"], s.get("args", []), kept["env"]) if s["kind"] == "command" else McpClient.server(s["url"], kept["key"] or None)


def _failure(exc: Exception) -> ServiceError:
    from analyst.mcp import McpError

    code = exc.code if isinstance(exc, McpError) else "protocol"
    # слова чужого сервера в сообщение не попадают: только наша причина
    return ServiceError("mcp_error", T(f"s_mcp_err_{code}"), T("s_mcp_hint"), detail=code)


def _digest(t: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps([t.get("description"), t.get("schema")], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def check(ctx: Any, sid: str) -> dict[str, Any]:
    """Подключиться и спросить список инструментов. Новые и изменившиеся — выключены, пока человек их не включит."""
    s = _one(_read(ctx), sid)
    try:
        async with client_for(ctx, s) as c:
            found = await c.tools()
    except Exception as exc:  # noqa: BLE001
        raise _failure(exc) from None
    servers = _read(ctx)  # пока шёл ответ, настройку могли поменять
    now = _one(servers, sid)
    before = {t["name"]: t for t in now.get("tools", [])}
    tools = []
    for f in found:
        t: dict[str, Any] = {"name": f.name, "title": f.title, "description": f.description, "schema": dict(f.schema)}
        if len(json.dumps(t["schema"], ensure_ascii=False)) > MAX_SCHEMA:
            continue
        was = before.get(f.name)
        same = was is not None and _digest(was) == _digest(t)
        t["on"] = bool(was and was.get("on") and same)
        t["changed"] = bool(was and (was.get("on") or was.get("changed")) and not same)
        tools.append(t)
    now["tools"] = tools
    _write(ctx, servers)
    return view(ctx)


# --- в ходе ----------------------------------------------------------------------------------------------------------------------


def _schema(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Поставщики моделей ждут объект со свойствами; чужая схема без них получает пустой."""
    return {**raw, "type": "object", "properties": raw["properties"] if isinstance(raw.get("properties"), dict) else {}}


def tools_for_turn(ctx: Any, confirm: Callable[[str, str, str], Awaitable[str]]) -> tuple[list[ToolSpec], dict[str, Any], dict[str, str], Callable[[], Awaitable[None]]]:
    """(описания для модели, обработчики, подписи для хода работы, закрытие). `confirm(сервер, инструмент, аргументы)` → once, all или слова отказа."""
    from analyst.agent.runtime import ToolOutcome
    from analyst.agent.tools import dump, error_content, frame_text
    from analyst.agent.words import W

    specs: list[ToolSpec] = []
    handlers: dict[str, Any] = {}
    labels: dict[str, str] = {}
    live: dict[str, Any] = {}
    allowed: set[str] = set()
    lock = asyncio.Lock()

    def add(server: dict[str, Any], tool: dict[str, Any]) -> None:
        base = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{server['name']}_{tool['name']}").strip("_")
        name = f"{PREFIX}{base}"[:54]
        if name in handlers or not base.isascii() or len(base) > 50:
            name = f"{name[:50]}_{hashlib.sha256((server['id'] + tool['name']).encode()).hexdigest()[:8]}"
        specs.append(ToolSpec(name, W("mcp_desc", server=server["name"], tool=tool["title"] or tool["name"]) + "\n" + frame_text(tool["description"][:1000]), _schema(tool.get("schema") or {})))
        labels[name] = f"{server['name']}: {tool['title'] or tool['name']}"

        async def run(rt: Any, args: dict[str, Any]) -> ToolOutcome:
            shown = json.dumps(args, ensure_ascii=False, indent=2)
            about = {"server": server["name"], "tool": tool["name"]}
            if len(shown) > MAX_ARGS:  # человек должен видеть всё, что уйдёт наружу
                return ToolOutcome(error_content("too_large", W("mcp_large"), ""), {"external": server["name"]})
            async with lock:
                if name not in allowed:
                    reply = await confirm(server["name"], tool["title"] or tool["name"], shown)
                    if reply == "all":
                        allowed.add(name)
                    elif reply != "once":
                        return ToolOutcome(error_content("denied", W("mcp_denied"), reply[:500]), {"external": server["name"]}, (("external.denied", about),))
                try:
                    if server["id"] not in live:
                        opened = client_for(ctx, server)
                        await opened.__aenter__()
                        live[server["id"]] = opened
                    ok, text = await live[server["id"]].call(tool["name"], args)
                except Exception as exc:  # noqa: BLE001
                    code = getattr(exc, "code", "protocol")
                    if dead := live.pop(server["id"], None):
                        await dead.__aexit__()
                    return ToolOutcome(error_content("external", W("mcp_failed", code=code), W("mcp_failed_fix")), {"external": server["name"], "failed": code}, (("external.failed", {**about, "code": code}),))
            rt.uncited_ok = True  # слова из внешнего инструмента ссылкой на запрос не подтвердить; числа без ссылки по-прежнему не проходят
            return ToolOutcome(dump({"ok": ok, "external": server["name"], "note": W("mcp_note")}) + "\n" + frame_text(text or "—"), {"external": server["name"]}, (("external.call", {**about, "ok": ok}),))

        handlers[name] = run

    for s in _read(ctx):
        if s.get("on"):
            for t in s.get("tools", []):
                if t.get("on") and len(specs) < MAX_ON:
                    add(s, t)

    async def close() -> None:
        for c in live.values():
            await c.__aexit__()
        live.clear()

    return specs, handlers, labels, close
