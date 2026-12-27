"""Настройка модели: ключ сразу в хранилище Windows (служба «Provenum»), расход по месяцам, шлюз для хода агента.

Ключ окну не отдаётся никогда и в журнал, `opId` и stderr не попадает. `model.test` — единственный намеренный платный вызов без задачи.
В тестах вместо настоящих шлюзов подключается модуль из `PROVENUM_TEST_MODEL_MODULE` (записанные ответы).
"""

from __future__ import annotations

import importlib
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from analyst.service.errors import ServiceError
from analyst.service.files import write_json_atomic
from analyst.service.i18n import T

KEY_NAME = "model:key"
DEFAULT_TURN = "0.5"
DEFAULT_MONTH = "20"


def _settings_path(ctx: Any):
    return ctx.paths.appdata / "model.json"


def _read(ctx: Any) -> dict[str, Any]:
    p = _settings_path(ctx)
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    return {}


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


def _price_of(cfg: dict[str, Any]) -> dict[str, str] | None:
    from analyst.models.pricing import PriceTable

    if cfg.get("price"):
        return cfg["price"]
    try:
        p = PriceTable.load().price_for(cfg["provider"], cfg["model"])
        return {"input": format(p.input, "f"), "cached": format(p.cache_read, "f"), "output": format(p.output, "f")}
    except Exception:  # noqa: BLE001 - цены нет
        return None


def status(ctx: Any) -> dict[str, Any]:
    cfg = _read(ctx)
    has_key = ctx.secrets.has(KEY_NAME)
    provider, model = cfg.get("provider"), cfg.get("model")
    price = _price_of(cfg) if provider and model else None
    missing: list[str] = []
    if not provider or not model:
        missing.append("model")
    else:
        if not has_key and provider == "anthropic":
            missing.append("key")
        if provider == "openai_compat" and not cfg.get("baseUrl"):
            missing.append("baseUrl")
        if price is None:
            missing.append("price")
    return {
        "configured": not missing, "provider": provider, "model": model, "baseUrl": cfg.get("baseUrl"), "hasKey": has_key,
        "tested": bool(cfg.get("tested")) and not missing, "missing": missing,
        "turnLimit": cfg.get("turnLimit", DEFAULT_TURN), "monthLimit": cfg.get("monthLimit", DEFAULT_MONTH),
        "monthSpent": _money(ledger(ctx).month_total()), "price": price,
    }


def _decimal(v: str, what: str) -> Decimal:
    try:
        d = Decimal(v)
    except InvalidOperation:
        raise ServiceError("bad_request", T("s_model_svc_001", what=what)) from None
    if d <= 0:
        raise ServiceError("bad_request", T("s_model_svc_002", what=what))
    return d


def configure(ctx: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    _decimal(cfg["turnLimit"], T("s_model_svc_003"))
    _decimal(cfg["monthLimit"], T("s_model_svc_004"))
    if cfg["provider"] == "openai_compat" and not (cfg.get("baseUrl") or "").strip():
        raise ServiceError("bad_request", T("s_model_svc_005"))
    price = cfg.get("price")
    if price:
        for k in ("input", "cached", "output"):
            try:
                if Decimal(price[k]) < 0:
                    raise InvalidOperation
            except (KeyError, InvalidOperation, TypeError):
                raise ServiceError("bad_request", T("s_model_svc_006")) from None
    old = _read(ctx)
    stored = {
        "provider": cfg["provider"], "model": cfg["model"].strip(), "baseUrl": (cfg.get("baseUrl") or "").strip() or None,
        "turnLimit": cfg["turnLimit"], "monthLimit": cfg["monthLimit"], "price": price,
        "tested": bool(old.get("tested")) and old.get("provider") == cfg["provider"] and old.get("model") == cfg["model"].strip(),
    }
    if cfg.get("key"):
        ctx.secrets.set(KEY_NAME, cfg["key"])  # сразу в хранилище; дальше он нигде не лежит
        stored["tested"] = False
    write_json_atomic(_settings_path(ctx), stored)
    return status(ctx)


def forget(ctx: Any) -> dict[str, Any]:
    ctx.secrets.delete(KEY_NAME)
    p = _settings_path(ctx)
    if p.is_file():
        p.unlink()
    return status(ctx)


def missing_words(st: dict[str, Any]) -> str:
    """Чего не хватает в настройках модели, словами."""
    return ", ".join(str(T(f"s_model_missing_{m}")) for m in st["missing"])


def gateway(ctx: Any) -> Any:
    """Шлюз к модели. Не настроено — понятный отказ."""
    module = os.environ.get("PROVENUM_TEST_MODEL_MODULE")
    if module:
        return ctx.services.setdefault("test_gateway", importlib.import_module(module).make())
    st = status(ctx)
    if not st["configured"]:
        raise ServiceError("model_not_ready", T("s_model_svc_007"), T("s_model_open_settings") + " " + ", ".join(str(T(f"s_model_missing_{m}")) for m in st["missing"]))
    from analyst.models import AnthropicGateway, OpenAICompatGateway
    from analyst.models.pricing import Price, PriceTable

    cfg = _read(ctx)
    if cfg.get("price"):
        pr = cfg["price"]
        prices = PriceTable({f"{cfg['provider']}/{cfg['model']}": Price(Decimal(pr["input"]), Decimal(pr["cached"]), Decimal(pr["input"]), Decimal(pr["output"]))})
    else:
        prices = PriceTable.load()
    from analyst.models.keys import Secret

    def read_key() -> Secret:
        """Ключ берётся из хранилища в момент запроса и нигде в службе не хранится (ни в полях, ни в журнале, ни в repr)."""
        value = ctx.secrets.get(KEY_NAME)
        if not value:
            raise ServiceError("model_not_ready", T("s_model_key_missing"), T("s_model_open_settings"))
        return Secret(value)

    key = read_key if (cfg["provider"] == "anthropic" or ctx.secrets.has(KEY_NAME)) else None  # свой сервер без ключа бывает
    try:
        if cfg["provider"] == "anthropic":
            return AnthropicGateway(cfg["model"], key=key, prices=prices, **({"base_url": cfg["baseUrl"].rstrip("/")} if cfg.get("baseUrl") else {}))
        return OpenAICompatGateway(cfg["model"], base_url=cfg["baseUrl"] or "", key=key, prices=prices)
    except Exception as exc:  # noqa: BLE001
        from analyst.service.errors import from_exception

        raise from_exception(exc) from None


async def test(ctx: Any) -> dict[str, Any]:
    """Единственный намеренный вызов без задачи: короткая просьба ответить одним словом."""
    from analyst.contracts import ToolSpec  # noqa: F401
    from analyst.service.dbs import JournalDb  # noqa: F401

    gw = gateway(ctx)

    class _Sink:
        def append(self, kind: str, **data: Any) -> int:
            return 0

    gw.bind(_Sink())
    try:
        await gw.complete(T("s_model_svc_008"), [{"role": "user", "content": T("s_model_svc_009")}], [])
        ok = True
    except Exception as exc:  # noqa: BLE001
        from analyst.service.errors import from_exception

        cfg = _read(ctx)
        cfg["tested"] = False
        write_json_atomic(_settings_path(ctx), cfg)
        raise from_exception(exc) from None
    cfg = _read(ctx)
    cfg["tested"] = ok
    write_json_atomic(_settings_path(ctx), cfg)
    return status(ctx)
