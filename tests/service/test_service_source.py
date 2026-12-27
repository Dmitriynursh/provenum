"""Источники PostgreSQL через настоящую службу и учебный сервер."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pg_support import pg_cfg, pg_info
from svc_client import RpcFailure, Service


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


@pytest.fixture
def info():
    return pg_info()


@pytest.fixture
def proj(svc, tmp_path):
    return svc.op("project.create", {"name": "Источники", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})


def connect(svc, proj, info, name="Склад", role="reader", accept=False, **kw):
    return svc.op("source.connect", {
        "project": proj["path"], "name": name, "pg": pg_cfg(info, role), "password": info[role]["password"],
        "tables": kw.get("tables", []), "trustExtensions": [], "acceptWarnings": accept,
    })


def test_test_report_for_a_read_only_account(svc, info):
    r = svc.call("source.test", {"pg": pg_cfg(info), "password": info["reader"]["password"]})
    assert r["ok"] and r["readOnly"] == "yes" and r["warnings"] == []
    names = {t["name"] for t in r["tables"]}
    assert {"public.customers", "public.orders"} <= names and "error" not in r


def test_writable_account_is_reported_with_the_reasons_and_a_safe_role(svc, info):
    r = svc.call("source.test", {"pg": pg_cfg(info, "writer"), "password": info["writer"]["password"]})
    assert r["ok"] and r["readOnly"] == "no" and r["warnings"] and "safeRoleSql" in r
    assert "provenum_reader" in r["safeRoleSql"] and info["writer"]["password"] not in r["safeRoleSql"]


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"password": "неверный-пароль"}, "pg_auth"),
        ({"pg": {"port": 1}}, "pg_network"),
        ({"pg": {"database": "нет_такой_базы"}}, None),
        ({"pg": {"ssl": "verify-full"}}, None),
    ],
)
def test_failures_have_distinct_reasons(svc, info, change, code):
    pg = {**pg_cfg(info), **change.get("pg", {})}
    r = svc.call("source.test", {"pg": pg, "password": change.get("password", info["reader"]["password"])}, timeout=60)
    assert r["ok"] is False and r["error"]["code"].startswith("pg_") and r["error"]["message"]
    if code:
        assert r["error"]["code"] == code
    assert info["reader"]["password"] not in str(r)


def test_connect_stores_the_password_only_in_the_store_and_lists_tables(svc, info, proj, tmp_path):
    src = connect(svc, proj, info, tables=["public.customers", "public.orders"])
    assert src["id"] == "склад" and src["status"] == "ready" and src["readOnly"] == "yes" and src["tables"] == 2 and src["level"] == 2
    doc = yaml.safe_load((Path(proj["path"]) / "project.yaml").read_text(encoding="utf-8"))
    entry = doc["sources"][0]
    assert entry["pg"]["user"] == info["reader"]["user"] and "password" not in str(entry).lower().replace("passwords", "")
    secret = info["reader"]["password"]
    svc.close()
    for f in list((tmp_path / "docs").rglob("*")) + list((tmp_path / "appdata").rglob("*")):
        if f.is_file():
            assert secret.encode() not in f.read_bytes(), f
    assert secret not in svc.stderr()
    assert secret in (tmp_path / "secrets" / "store.json").read_text(encoding="utf-8")  # в хранилище он есть
    svc.restart()
    got = svc.call("project.get", {"project": proj["path"]})
    assert got["sources"][0]["status"] == "ready"
    cards = svc.call("app.info")["projects"]
    assert cards[0]["kind"] == "database"


def test_warnings_must_be_accepted_and_the_agent_will_not_work_on_a_writable_connection(svc, info, proj):
    with pytest.raises(RpcFailure) as e:
        connect(svc, proj, info, role="writer")
    assert e.value.code == "warnings_not_accepted" and "safeRoleSql" in e.value.data["hint"] or "роль" in e.value.data["hint"]
    src = connect(svc, proj, info, name="Запись", role="writer", accept=True)
    assert src["readOnly"] == "no" and src["warnings"]


def test_wrong_password_is_not_saved_and_reasons_are_codes(svc, info, proj):
    with pytest.raises(RpcFailure) as e:
        svc.op("source.connect", {"project": proj["path"], "name": "Плохой", "pg": pg_cfg(info), "password": "не тот", "tables": [],
                                  "trustExtensions": [], "acceptWarnings": True})
    assert e.value.code == "pg_auth"
    assert svc.call("project.get", {"project": proj["path"]})["sources"] == []


def test_unknown_table_and_duplicate_name(svc, info, proj):
    with pytest.raises(RpcFailure) as e:
        connect(svc, proj, info, tables=["public.нет_такой"])
    assert e.value.code == "bad_request"
    connect(svc, proj, info)
    with pytest.raises(RpcFailure) as e:
        connect(svc, proj, info)
    assert e.value.code == "exists"


def test_missing_password_after_the_store_is_cleared_asks_for_it_and_repairs(svc, info, proj, tmp_path):
    connect(svc, proj, info)
    (tmp_path / "secrets" / "store.json").write_text("{}", encoding="utf-8")
    got = svc.call("project.get", {"project": proj["path"]})
    assert got["sources"][0]["status"] == "needs_password"
    with pytest.raises(RpcFailure) as e:
        svc.op("source.password", {"project": proj["path"], "source": "склад", "password": "не тот"})
    assert e.value.code == "pg_auth"
    fixed = svc.op("source.password", {"project": proj["path"], "source": "склад", "password": info["reader"]["password"]})
    assert fixed["status"] == "ready"


def test_update_hidden_columns_limits_tables_and_the_level_gate(svc, info, proj):
    connect(svc, proj, info)
    s = svc.op("source.update", {"project": proj["path"], "source": "склад", "hidden": ["public.customers.email", "public.customers.email"],
                                 "tables": ["public.orders"], "limits": {"seconds": 30, "rows": 5000}, "name": "Склад 2"})
    assert s["hidden"] == ["public.customers.email"] and s["limits"] == {"seconds": 30, "rows": 5000} and s["name"] == "Склад 2" and s["tables"] == 1
    for level in (1, 3, 2):  # уровни отправки 1 и 3 приняты: у источника хранится настоящий
        assert svc.op("source.update", {"project": proj["path"], "source": "склад", "level": level})["level"] == level
        assert svc.call("project.get", {"project": proj["path"]})["sources"][0]["level"] == level
    for bad in ({"hidden": ["email"]}, {"limits": {"seconds": 0, "rows": 1}}):
        with pytest.raises(RpcFailure) as e:
            svc.op("source.update", {"project": proj["path"], "source": "склад", **bad})
        assert e.value.code == "bad_request"
    tables = svc.call("source.tables", {"project": proj["path"], "source": "склад", "search": "customers"})
    assert [t["name"] for t in tables] == ["public.customers"]
    email = next(c for c in tables[0]["columns"] if c["name"] == "email")
    assert email["hidden"] is True and tables[0]["selected"] is False
    assert next(t for t in svc.call("source.tables", {"project": proj["path"]}) if t["name"] == "public.orders")["selected"] is True


def test_remove_clears_the_secret_and_the_entry(svc, info, proj, tmp_path):
    connect(svc, proj, info)
    after = svc.op("source.remove", {"project": proj["path"], "source": "склад"})
    assert after["sources"] == []
    assert info["reader"]["password"] not in (tmp_path / "secrets" / "store.json").read_text(encoding="utf-8")


def test_untrusted_project_does_not_connect(svc, info, proj):
    (Path(proj["path"]) / "PROJECT.md").write_text("изменено снаружи\n", encoding="utf-8")
    with pytest.raises(RpcFailure) as e:
        connect(svc, proj, info)
    assert e.value.code == "not_trusted"
