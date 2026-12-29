"""Настройка модели: ключ сразу в хранилище Windows (служба «Provenum»), расход по месяцам, шлюз для хода агента.

Ключ окну не отдаётся никогда и в журнал, `opId` и stderr не попадает. `model.test` — единственный намеренный платный вызов без задачи.
В тестах вместо настоящих шлюзов подключается модуль из `PROVENUM_TEST_MODEL_MODULE` (записанные ответы).
"""

from __future__ import annotations

import importlib
import json
import os
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from analyst.service.errors import ServiceError
from analyst.service.files import write_json_atomic
from analyst.service.i18n import T

KEY_NAME = "model:key"  # ключ подключения, перенесённого из 0.5.0; у остальных к имени добавлен номер подключения
MAIN = "main"
DEFAULT_TURN = "0.5"
DEFAULT_MONTH = "20"
KINDS = ("anthropic", "openai", "deepseek", "local", "custom")
BASE_URLS = {"anthropic": "https://api.anthropic.com", "openai": "https://api.openai.com/v1", "deepseek": "https://api.deepseek.com"}
FREE = {"input": "0", "cached": "0", "output": "0"}
MAX_CONNECTIONS, MAX_MODELS = 20, 30


def key_name(cid: str) -> str:
    return KEY_NAME if cid == MAIN else f"{KEY_NAME}:{cid}"


def _settings_path(ctx: Any):
    return ctx.paths.appdata / "model.json"


def _loopback(url: str | None) -> bool:
    from analyst.models.wire import is_loopback

    return is_loopback(url or "")


def _host(url: str) -> str:
    """Куда уйдёт ключ: схема, имя и порт."""
    p = urlsplit(url)
    return f"{p.scheme}://{(p.hostname or '').lower()}:{p.port or (443 if p.scheme == 'https' else 80)}"


def _from_old(old: dict[str, Any]) -> dict[str, Any]:
    """Настройка 0.5.0 и раньше: одно подключение. Ключ остаётся на своём месте в хранилище, вводить его заново не нужно."""
    url = (old.get("baseUrl") or "").strip() or None
    kind = "anthropic" if old["provider"] == "anthropic" else "local" if _loopback(url) else "custom"
    out: dict[str, Any] = {"v": 2, "turnLimit": old.get("turnLimit", DEFAULT_TURN), "monthLimit": old.get("monthLimit", DEFAULT_MONTH), "connections": [], "active": None}
    model = {"id": old.get("model") or "", "price": old.get("price"), "tested": bool(old.get("tested"))}
    out["connections"].append({"id": MAIN, "kind": kind, "name": "", "baseUrl": url, "models": [model] if model["id"] else []})
    out["active"] = {"connection": MAIN, "model": model["id"]}
    return out


def _read(ctx: Any) -> dict[str, Any]:
    p = _settings_path(ctx)
    data: Any = {}
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            data = {}
    if not isinstance(data, dict):
        data = {}
    if data.get("provider") and "connections" not in data:
        return _from_old(data)
    return {"v": 2, "turnLimit": data.get("turnLimit", DEFAULT_TURN), "monthLimit": data.get("monthLimit", DEFAULT_MONTH),
            "connections": data.get("connections") or [], "active": data.get("active")}


def _write(ctx: Any, cfg: dict[str, Any]) -> None:
    write_json_atomic(_settings_path(ctx), cfg)


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


class Ledger:
    """Расход по ходам: одна строка на ход, месяц считается суммой."""

    def __init__(self, path: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=30)
        self._con.execute("pragma journal_mode=wal")
        self._con.execute("create table if not exists spent (turn text primary key, month text not null, money text not null)")
        self._lock = threading.Lock()

    def add(self, turn: str, money: Decimal) -> None:
        with self._lock:
            self._con.execute("insert or replace into spent (turn, month, money) values (?, ?, ?)", (turn, _month(), str(money)))

    def month_total(self) -> Decimal:
        with self._lock:
            rows = self._con.execute("select money from spent where month = ?", (_month(),)).fetchall()
        return sum((Decimal(r[0]) for r in rows), Decimal(0))


def ledger(ctx: Any) -> Ledger:
    return ctx.services.setdefault("ledger", Ledger(ctx.paths.appdata / "usage.db"))


def _money(v: Decimal) -> str:
    return format(v.quantize(Decimal("0.0001")), "f")


def _table_key(conn: dict[str, Any], model: str) -> tuple[str, str]:
    return (conn["kind"] if conn["kind"] in BASE_URLS else "openai_compat", model)


def _price_of(conn: dict[str, Any], model: dict[str, Any]) -> dict[str, str] | None:
    from analyst.models.pricing import PriceTable

    if model.get("price"):
        return model["price"]
    if conn["kind"] == "local" and _loopback(conn.get("baseUrl")):
        return FREE  # модель на этом компьютере: платить некому
    try:
        p = PriceTable.load().price_for(*_table_key(conn, model["id"]))
        return {"input": format(p.input, "f"), "cached": format(p.cache_read, "f"), "output": format(p.output, "f")}
    except Exception:  # noqa: BLE001 - цены нет
        return None


def _find(cfg: dict[str, Any], cid: str | None, model: str | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    conn = next((c for c in cfg["connections"] if c["id"] == cid), None)
    return conn, next((m for m in (conn or {}).get("models", ()) if m["id"] == model), None)


def _active(cfg: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    a = cfg.get("active") or {}
    return _find(cfg, a.get("connection"), a.get("model"))


def _missing(conn: dict[str, Any] | None, model: dict[str, Any] | None, has_key: bool, price: dict[str, str] | None) -> list[str]:
    if conn is None or model is None:
        return ["model"]
    out = []
    if not has_key and conn["kind"] in BASE_URLS:
        out.append("key")
    if conn["kind"] not in BASE_URLS and not conn.get("baseUrl"):
        out.append("baseUrl")
    if price is None:
        out.append("price")
    return out


def _conn_view(ctx: Any, conn: dict[str, Any]) -> dict[str, Any]:
    has_key = ctx.secrets.has(key_name(conn["id"]))
    models = []
    for m in conn["models"]:
        price = _price_of(conn, m)
        missing = _missing(conn, m, has_key, price)
        models.append({"id": m["id"], "price": price, "ownPrice": bool(m.get("price")), "tested": bool(m.get("tested")) and not missing, "missing": missing})
    return {"id": conn["id"], "kind": conn["kind"], "name": conn.get("name") or "", "baseUrl": conn.get("baseUrl"), "hasKey": has_key, "models": models}


def status(ctx: Any) -> dict[str, Any]:
    """Действующая модель (поля верхнего уровня, как в 0.5.0) и все подключения."""
    cfg = _read(ctx)
    conn, model = _active(cfg)
    views = [_conn_view(ctx, c) for c in cfg["connections"]]
    has_key = next((v["hasKey"] for v in views if conn and v["id"] == conn["id"]), False)
    price = _price_of(conn, model) if conn and model else None
    missing = _missing(conn, model, has_key, price)
    return {
        "configured": not missing, "provider": (conn["kind"] if conn["kind"] == "anthropic" else "openai_compat") if conn else None, "model": model["id"] if model else None,
        "baseUrl": conn.get("baseUrl") if conn else None, "hasKey": has_key,
        "tested": bool(model and model.get("tested")) and not missing, "missing": missing,
        "turnLimit": cfg["turnLimit"], "monthLimit": cfg["monthLimit"],
        "monthSpent": _money(ledger(ctx).month_total()), "price": price,
        "connections": views, "active": {"connection": conn["id"], "model": model["id"]} if conn and model else None,
    }


def _decimal(v: str, what: str) -> Decimal:
    try:
        d = Decimal(v)
    except InvalidOperation:
        raise ServiceError("bad_request", T("s_model_svc_001", what=what)) from None
    if d <= 0:
        raise ServiceError("bad_request", T("s_model_svc_002", what=what))
    return d


def _check_price(price: dict[str, str] | None) -> dict[str, str] | None:
    if not price:
        return None
    for k in ("input", "cached", "output"):
        try:
            d = Decimal(price[k])
            if not d.is_finite() or d < 0:
                raise InvalidOperation
        except (KeyError, InvalidOperation, TypeError):
            raise ServiceError("bad_request", T("s_model_svc_006")) from None
    return {k: price[k] for k in ("input", "cached", "output")}


def _check_url(kind: str, url: str | None) -> str | None:
    url = (url or "").strip().rstrip("/") or None
    if url is None:
        if kind in BASE_URLS:
            return None
        raise ServiceError("bad_request", T("s_model_svc_005"))
    try:
        p = urlsplit(url)
        fine = p.scheme in ("http", "https") and bool(p.hostname) and (p.port is None or p.port > 0) and not (p.username or p.password or p.query or p.fragment)
    except ValueError:
        fine = False
    if not fine:
        raise ServiceError("bad_request", T("s_model_bad_address"))
    if kind == "local" and not _loopback(url):  # «без цен» — только про этот компьютер: чужой сервер может быть платным
        raise ServiceError("bad_request", T("s_model_not_local"))
    return url


def set_limits(ctx: Any, turn: str, month: str) -> dict[str, Any]:
    _decimal(turn, T("s_model_svc_003"))
    _decimal(month, T("s_model_svc_004"))
    cfg = _read(ctx)
    cfg.update(turnLimit=turn, monthLimit=month)
    _write(ctx, cfg)
    return status(ctx)


def save(ctx: Any, p: dict[str, Any]) -> dict[str, Any]:
    """Новое подключение или правка прежнего. Ключ сразу уходит в хранилище; сохранённый ключ не уходит на другой адрес."""
    cfg = _read(ctx)
    old = next((c for c in cfg["connections"] if c["id"] == p.get("id")), None)
    if p.get("id") and old is None:
        raise ServiceError("not_found", T("s_model_no_connection"))
    if old is None and len(cfg["connections"]) >= MAX_CONNECTIONS:
        raise ServiceError("bad_request", T("s_model_too_many"))
    kind = old["kind"] if old else p["kind"]
    url = _check_url(kind, p.get("baseUrl"))
    names = [m["id"].strip() for m in p["models"]]
    if not names or not all(names) or len(set(names)) != len(names) or len(names) > MAX_MODELS:
        raise ServiceError("bad_request", T("s_model_need_model"))
    cid = old["id"] if old else secrets.token_hex(4)
    key = (p.get("key") or "").strip()
    base = lambda u: _host(u or BASE_URLS.get(kind, ""))  # noqa: E731
    moved = old is not None and base(old.get("baseUrl")) != base(url)
    if moved and not key and ctx.secrets.has(key_name(cid)):
        raise ServiceError("bad_request", T("s_model_key_again"))
    before = {m["id"]: m for m in old["models"]} if old else {}
    same = old is not None and not key and old.get("baseUrl") == url
    models = []
    for m, name in zip(p["models"], names, strict=True):
        was = before.get(name, {}) if same else {}
        models.append({"id": name, "price": _check_price(m.get("price")), "tested": bool(was.get("tested")), **({"stream": False} if was.get("stream") is False else {})})
    conn = {"id": cid, "kind": kind, "name": (p.get("name") or "").strip()[:60], "baseUrl": url, "models": models}
    if key:
        ctx.secrets.set(key_name(cid), key)  # сразу в хранилище; дальше он нигде не лежит
    cfg["connections"] = [conn if c["id"] == cid else c for c in cfg["connections"]] if old else [*cfg["connections"], conn]
    if _active(cfg)[1] is None:
        cfg["active"] = {"connection": cid, "model": names[0]}
    _write(ctx, cfg)
    return status(ctx)


def use(ctx: Any, cid: str, model: str) -> dict[str, Any]:
    """Какая модель отвечает на следующие вопросы. Идущий ответ заканчивает та, что начала."""
    cfg = _read(ctx)
    if _find(cfg, cid, model)[1] is None:
        raise ServiceError("not_found", T("s_model_no_connection"))
    cfg["active"] = {"connection": cid, "model": model}
    _write(ctx, cfg)
    return status(ctx)


def remove(ctx: Any, cid: str) -> dict[str, Any]:
    cfg = _read(ctx)
    if not any(c["id"] == cid for c in cfg["connections"]):
        raise ServiceError("not_found", T("s_model_no_connection"))
    ctx.secrets.delete(key_name(cid))
    cfg["connections"] = [c for c in cfg["connections"] if c["id"] != cid]
    if (cfg.get("active") or {}).get("connection") == cid:
        cfg["active"] = next(({"connection": v["id"], "model": m["id"]} for v in (_conn_view(ctx, c) for c in cfg["connections"]) for m in v["models"] if not m["missing"]), None)
    _write(ctx, cfg)
    return status(ctx)


async def available(ctx: Any, p: dict[str, Any]) -> dict[str, Any]:
    """Модели поставщика. Запрос бесплатный, в нём только ключ; сохранённый ключ уходит лишь на адрес, для которого его ввели."""
    from analyst.models.catalog import list_models
    from analyst.models.keys import Secret

    cfg = _read(ctx)
    conn = next((c for c in cfg["connections"] if c["id"] == p.get("id")), None)
    kind = conn["kind"] if conn else p["kind"]
    url = _check_url(kind, p.get("baseUrl")) or BASE_URLS[kind]
    key = (p.get("key") or "").strip() or None
    if key is None and conn is not None and _host(conn.get("baseUrl") or BASE_URLS.get(kind, "")) == _host(url):
        key = ctx.secrets.get(key_name(conn["id"]))
    if key is None and kind in BASE_URLS:
        raise ServiceError("model_not_ready", T("s_model_key_missing"))
    try:
        found = await list_models(kind, url, Secret(key) if key else None)
    except Exception as exc:  # noqa: BLE001
        from analyst.service.errors import from_exception

        raise from_exception(exc) from None
    probe = {"kind": kind, "baseUrl": url}
    return {"models": [{**m, "price": _price_of(probe, {"id": m["id"]})} for m in found]}


async def local(ctx: Any) -> dict[str, Any]:
    from analyst.models.catalog import find_local

    return {"servers": [{**s, "models": [{**m, "price": FREE} for m in s["models"]]} for s in await find_local()]}


def configure(ctx: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    """Прежний вид настройки (одно подключение целиком): правит действующее подключение или создаёт первое."""
    _decimal(cfg["turnLimit"], T("s_model_svc_003"))
    _decimal(cfg["monthLimit"], T("s_model_svc_004"))
    url = (cfg.get("baseUrl") or "").strip() or None
    if cfg["provider"] == "openai_compat" and url is None:
        raise ServiceError("bad_request", T("s_model_svc_005"))
    price, now = _check_price(cfg.get("price")), _read(ctx)
    conn, _ = _active(now)
    cid = conn["id"] if conn else MAIN
    made = _from_old({**cfg, "baseUrl": url, "model": cfg["model"].strip(), "price": price})["connections"][0]
    made["id"] = cid
    was = next((m for m in (conn or {}).get("models", ()) if m["id"] == cfg["model"].strip()), None)
    if was and not cfg.get("key") and conn and conn["kind"] == made["kind"] and conn.get("baseUrl") == url:
        made["models"][0]["tested"] = bool(was.get("tested"))
    if cfg.get("key"):
        ctx.secrets.set(key_name(cid), cfg["key"])  # сразу в хранилище; дальше он нигде не лежит
    now.update(turnLimit=cfg["turnLimit"], monthLimit=cfg["monthLimit"], active={"connection": cid, "model": cfg["model"].strip()})
    now["connections"] = [made if c["id"] == cid else c for c in now["connections"]] if conn else [made, *(c for c in now["connections"] if c["id"] != MAIN)]
    _write(ctx, now)
    return status(ctx)


def forget(ctx: Any) -> dict[str, Any]:
    conn, _ = _active(_read(ctx))
    if conn is not None:
        return remove(ctx, conn["id"])
    ctx.secrets.delete(KEY_NAME)
    return status(ctx)


def missing_words(st: dict[str, Any]) -> str:
    """Чего не хватает в настройках модели, словами."""
    return ", ".join(str(T(f"s_model_missing_{m}")) for m in st["missing"])


def gateway(ctx: Any, cid: str | None = None, name: str | None = None) -> Any:
    """Шлюз к действующей (или названной) модели. Не настроено — понятный отказ."""
    module = os.environ.get("PROVENUM_TEST_MODEL_MODULE")
    if module:
        return ctx.services.setdefault("test_gateway", importlib.import_module(module).make())
    cfg = _read(ctx)
    conn, model = _find(cfg, cid, name) if cid else _active(cfg)
    has_key = bool(conn) and ctx.secrets.has(key_name(conn["id"]))
    price = _price_of(conn, model) if conn and model else None
    if missing := _missing(conn, model, has_key, price):
        raise ServiceError("model_not_ready", T("s_model_svc_007"), T("s_model_open_settings") + " " + missing_words({"missing": missing}))
    assert conn and model and price
    from analyst.models import AnthropicGateway, OpenAICompatGateway
    from analyst.models.keys import Secret
    from analyst.models.openai_responses import OpenAIResponsesGateway
    from analyst.models.pricing import Price, PriceTable

    kind, table = conn["kind"], _table_key(conn, model["id"])
    if model.get("price") or price is FREE:
        prices = PriceTable({"/".join(table): Price(Decimal(price["input"]), Decimal(price["cached"]), Decimal(price["input"]), Decimal(price["output"]))})
    else:
        prices = PriceTable.load()

    def read_key() -> Secret:
        """Ключ берётся из хранилища в момент запроса и нигде в службе не хранится (ни в полях, ни в журнале, ни в repr)."""
        value = ctx.secrets.get(key_name(conn["id"]))
        if not value:
            raise ServiceError("model_not_ready", T("s_model_key_missing"), T("s_model_open_settings"))
        return Secret(value)

    url = (conn.get("baseUrl") or BASE_URLS.get(kind, "")).rstrip("/")
    common: dict[str, Any] = {"base_url": url, "prices": prices, "stream": model.get("stream") is not False}
    try:
        if kind == "anthropic":
            return AnthropicGateway(model["id"], key=read_key, **common)
        if kind == "openai":
            return OpenAIResponsesGateway(model["id"], key=read_key, **common)
        if kind == "deepseek":  # у шлюза поставщик «openai_compat», цены лежат под своим именем
            common["prices"] = PriceTable({f"openai_compat/{model['id']}": prices.price_for(*table)})
        host = urlsplit(url).hostname or ""
        return OpenAICompatGateway(model["id"], key=read_key if has_key else None,  # свой сервер без ключа бывает
                                   echo_reasoning=host == "deepseek.com" or host.endswith(".deepseek.com"), **common)
    except Exception as exc:  # noqa: BLE001
        from analyst.service.errors import from_exception

        raise from_exception(exc) from None


def model_label(ctx: Any) -> str:
    """Имя модели, которая отвечает: видно под ответом и в журнале."""
    return (_read(ctx).get("active") or {}).get("model") or ""


async def test(ctx: Any, cid: str | None = None, name: str | None = None) -> dict[str, Any]:
    """Единственный намеренный вызов без задачи: короткая просьба ответить одним словом."""
    gw = gateway(ctx, cid, name)
    if cid is None:
        active = _read(ctx).get("active") or {}
        cid, name = active.get("connection"), active.get("model")

    class _Sink:
        def append(self, kind: str, **data: Any) -> int:
            return 0

    def note(ok: bool) -> None:
        cfg = _read(ctx)
        model = _find(cfg, cid, name)[1]
        if model is not None:
            model["tested"] = ok
            model.pop("stream", None)
            if ok and getattr(gw, "stream", True) is False:
                model["stream"] = False  # сервер потока не умеет: в работе его больше не просим
            _write(ctx, cfg)

    gw.bind(_Sink())
    say = (T("s_model_svc_008"), [{"role": "user", "content": T("s_model_svc_009")}], [])
    try:
        try:
            await gw.complete(*say)
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "code", "") != "no_usage":
                raise
            await gw.complete(*say)
    except Exception as exc:  # noqa: BLE001
        from analyst.service.errors import from_exception

        note(False)
        raise from_exception(exc) from None
    note(True)
    return status(ctx)
