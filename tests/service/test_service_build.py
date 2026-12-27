"""0.3.0: дашборд по таблице без модели. Предложение по знаниям и типам, сборка анализа и плиток, одна отмена."""

from __future__ import annotations

import json
import os
import uuid
from datetime import date
from pathlib import Path

import pytest
import yaml
from pg_support import drop_rights_db, make_rights_db, pg_cfg, pg_info
from svc_client import RpcFailure, Service
from test_service_files import spec, write_csv

from analyst.service import build_svc


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


def connect_bench(svc, tmp_path, database):
    info = pg_info()
    proj = svc.op("project.create", {"name": "Сборка", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})["path"]
    svc.op("source.connect", {"project": proj, "name": "lead", "pg": pg_cfg(info, database=database), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    return proj


def get_options(svc, proj, source, table):
    n = len(svc.events)
    job = svc.op("dashboard.options", {"project": proj, "source": source, "table": table})["job"]
    done = svc.job(job, 300)
    assert "error" not in done, done
    ev = [e for e in svc.events if e["type"] in ("build.options", "job.done") and e.get("job") == job]
    assert [e["type"] for e in ev] == ["build.options", "job.done"]  # предложение приходит до конца задания
    return ev[0]["options"]


def plan_of(opts, **over):
    plan = {"date": opts["dates"][0]["column"] if opts["dates"] else None, "grain": None, "period": None,
            "measures": [{"column": None, "agg": "count"}] + [{"column": m["column"], "agg": m["agg"]} for m in opts["measures"] if m["suggested"]],
            "dims": [d["column"] for d in opts["dims"] if d["suggested"]]}
    plan.update(over)
    return plan


def build(svc, proj, source, table, plan, title="Сборка"):
    r = svc.op("dashboard.build", {"project": proj, "source": source, "table": table, "title": title, "plan": plan}, timeout=120)
    assert "error" not in svc.job(r["job"], 600)
    return r, svc.call("dashboard.get", {"project": proj, "dashboard": r["dashboard"]["id"]})


def run_findings(proj):
    out = []
    for f in sorted((Path(proj) / ".local" / "runs" / "_dash").glob("*.json")):
        rr = json.loads(f.read_text(encoding="utf-8"))
        out.append((rr["sql"], [x for x in rr.get("findings", []) if x["result"] != "clean"], rr.get("error")))
    return out


def test_options_from_knowledge_units_and_nothing_written_but_knowledge(svc, tmp_path):
    proj = connect_bench(svc, tmp_path, "bench_stock")
    opts = get_options(svc, proj, "lead", "public.movements")
    assert opts["table"] == "public.movements" and opts["source"] == "lead" and opts["grain"] == "month"
    assert [d["column"] for d in opts["dates"]] == ["mv_date"] and opts["dates"][0]["until"] == "2025-12-31"
    ms = {m["column"]: m for m in opts["measures"]}
    assert "" not in ms and ms["amount"]["agg"] == "sum" and ms["amount"]["suggested"]
    assert "mv_type" in [d["column"] for d in opts["dims"]]
    assert "currency" not in [m for m in ms] and any("currency" in w for w in opts["warnings"])  # валюта не показатель; разбиение названо
    assert len(svc.call("project.open", {"path": proj})["analyses"]) == 0 and svc.call("project.open", {"path": proj})["dashboards"] == []
    flat = get_options(svc, proj, "lead", "public.stock_balance")  # остатки: среднее, а не сумма
    q = {m["column"]: m for m in flat["measures"]}["qty"]
    assert q["agg"] == "avg" and "sum" not in q["aggs"] and q["note"]


def test_keys_codes_and_ratios_are_not_summed(svc, tmp_path):
    proj = connect_bench(svc, tmp_path, "bench_clear")
    opts = get_options(svc, proj, "lead", "public.order_items")
    ms = {m["column"]: m for m in opts["measures"]}
    assert not {"item_id", "order_id", "product_id"} & set(ms)  # ключи и связи не суммируются
    dims = {d["column"]: d for d in opts["dims"]}
    assert "product_id" in dims and "item_id" not in dims  # по ссылке на справочник делить можно, по ключу — нет
    assert all(d["distinct"] is not None and d["distinct"] <= 30 for d in dims.values() if d["suggested"])  # заранее отмечены только короткие
    assert not any(";" in m["label"] or ":" in m["label"] for m in opts["measures"])  # из описания берётся первая часть
    assert ms["discount_pct"]["agg"] == "avg" and ms["discount_pct"]["note"]
    assert ms["quantity"]["agg"] == "sum" and ms["line_amount"]["agg"] == "sum"  # слова из описания не делают сумму средним
    assert opts["dates"] == [] and opts["grain"] is None and any("даты" in w for w in opts["warnings"])
    assert len([m for m in opts["measures"] if m["suggested"]]) <= 3


def test_build_is_one_undo_with_clean_checks_and_units_split(svc, tmp_path):
    proj = connect_bench(svc, tmp_path, "bench_stock")
    opts = get_options(svc, proj, "lead", "public.movements")
    before = svc.call("project.open", {"path": proj})
    r, dash = build(svc, proj, "lead", "public.movements", plan_of(opts))
    assert r["dashboard"]["title"] == "Сборка" and r["analysis"]
    assert len(dash["tiles"]) == 9 and all(t["state"] == "clean" for t in dash["tiles"]), [(t["title"], t["state"]) for t in dash["tiles"]]
    assert all(not bad and not err for _, bad, err in run_findings(proj))  # без ложных оговорок
    sqls = [s for s, _, _ in run_findings(proj)]
    amount = [s for s in sqls if "SUM(\"amount\")" in s]
    assert amount and all('"currency"' in s for s in amount)  # разные валюты не складываются: всегда разрез по валюте
    assert all("{{period.start}}" in s and "{{period.end}}" in s for s in sqls)
    adoc = yaml.safe_load((Path(proj) / "analyses" / r["analysis"] / "analysis.yaml").read_text(encoding="utf-8"))
    assert adoc["params"]["period"]["type"] == "date_range" and adoc["params"]["period"]["start"] == "2025-01-01" and adoc["params"]["period"]["end"] == "2026-01-01"
    line = next(t for t in dash["tiles"] if "по времени" in t["title"] and any("amount" in y for y in t["chart"]["y"]))
    assert line["chart"]["type"] == "line" and line["chart"]["series"] == "currency"
    bar = next(t for t in dash["tiles"] if t["chart"].get("x") == "mv_type" and any("amount" in y for y in t["chart"]["y"]))
    assert bar["chart"]["type"] == "bar" and bar["chart"]["limit"] == 10 and "other" not in bar["chart"]  # разные валюты в «остальные» не складываются
    bar2 = next(t for t in dash["tiles"] if t["chart"].get("x") == "mv_type" and t["chart"]["y"] == ["Число строк"])
    boxes = [t["at"] for t in dash["tiles"]]  # плитки не лежат друг на друге, числа в верхнем ряду
    assert not any(a is not b and a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"] for a in boxes for b in boxes)
    assert dash["tiles"][0]["at"]["y"] == 0 and dash["tiles"][0]["chart"]["type"] in ("number", "table")
    assert bar2["chart"]["other"] is True and bar2["chart"]["limit"] == 10
    # обычные шаги: их можно править и запускать, как любые другие
    steps = svc.call("analysis.get", {"project": proj, "analysis": r["analysis"]})["steps"]
    assert steps[0]["kind"] == "text" and all(s["author"] == "user" for s in steps)
    # одна отмена убирает и анализ, и дашборд
    after = svc.op("edit.undo", {"project": proj})
    assert after["analyses"] == before["analyses"] and after["dashboards"] == before["dashboards"] == []
    assert not any((Path(proj) / "analyses").rglob("*.*")) and not any((Path(proj) / "dashboards").glob("*.yaml"))
    again = svc.op("edit.redo", {"project": proj})
    assert len(again["analyses"]) == 1 and len(again["dashboards"]) == 1


def test_build_on_a_file_clean(svc, tmp_path):
    rows = [f"{i};2025-{1 + i % 12:02d}-{1 + i % 27:02d};{['n', 's', 'e'][i % 3]};{'KZT' if i % 3 else 'USD'};{100 + i},5;{i % 10 + 1}" for i in range(1, 301)]
    f = write_csv(tmp_path / "sales.csv", rows, "id;day;region;currency;amount;qty")
    proj = svc.op("project.create", {"name": "Файл", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})["path"]
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    src = svc.op("file.import", {"project": proj, **spec(insp, "Продажи", {i["id"]: "thousands" for i in insp["issues"] if i["required"]})}, timeout=300)
    card = svc.call("table.list", {"project": proj})["tables"][0]
    assert card["source"] == "local"  # файлы проекта — один источник
    opts = get_options(svc, proj, "local", card["name"])
    assert opts["source"] == "local"
    assert get_options(svc, proj, src["id"], card["name"])["table"] == opts["table"]  # id файла — синоним
    assert opts["table"] == card["name"] and [d["column"] for d in opts["dates"]] == ["day"]
    r, dash = build(svc, proj, "local", card["name"], plan_of(opts))
    assert dash["tiles"] and all(t["state"] == "clean" for t in dash["tiles"]), [(t["title"], t["state"]) for t in dash["tiles"]]
    assert all(not bad and not err for _, bad, err in run_findings(proj))
    assert any('"currency"' in s and 'SUM("amount")' in s for s, _, _ in run_findings(proj))
    svc.op("edit.undo", {"project": proj})
    assert svc.call("project.open", {"path": proj})["dashboards"] == []


def test_plan_is_checked(svc, tmp_path):
    proj = connect_bench(svc, tmp_path, "bench_clear")
    opts = get_options(svc, proj, "lead", "public.orders")
    base = plan_of(opts)

    def refused(**over):
        with pytest.raises(RpcFailure) as e:
            svc.op("dashboard.build", {"project": proj, "source": "lead", "table": "public.orders", "title": "Х", "plan": {**base, **over}})
        assert e.value.code == "bad_request", over
    refused(measures=[])
    refused(measures=[{"column": "total_amount", "agg": "sum"}] * 2)
    refused(measures=[{"column": "nope", "agg": "sum"}])
    refused(measures=[{"column": 'total_amount"; drop table orders; --', "agg": "sum"}])
    refused(measures=[{"column": "total_amount", "agg": "count"}])
    refused(measures=[{"column": None, "agg": "count"}] + [{"column": "total_amount", "agg": a} for a in ("sum", "avg", "min", "max")] + [{"column": None, "agg": "sum"}, {"column": "x", "agg": "sum"}])
    refused(dims=["status", "status"])
    refused(dims=["status", "a", "b", "c"])
    refused(date="customer_id")
    refused(date=None, grain="month")
    refused(grain="hour")
    refused(period={"start": "2025-02-01", "end": "2025-01-01"})
    with pytest.raises(RpcFailure) as e:
        svc.op("dashboard.build", {"project": proj, "source": "lead", "table": "public.orders", "title": "  ", "plan": base})
    assert e.value.code == "bad_request"
    assert svc.call("project.open", {"path": proj})["dashboards"] == []  # отказ ничего не оставил


def test_explicit_period_and_second_date_are_used(svc, tmp_path):
    proj = connect_bench(svc, tmp_path, "bench_clear")
    opts = get_options(svc, proj, "lead", "public.payments")
    r, dash = build(svc, proj, "lead", "public.payments", plan_of(opts, grain="quarter", period={"start": "2024-01-01", "end": "2024-07-01"}))
    p = next(x for x in dash["params"] if x["name"] == "period")
    assert p["value"] == {"start": "2024-01-01", "end": "2024-07-01"}
    line = next(t for t in dash["tiles"] if "по времени" in t["title"] and any("amount" in y for y in t["chart"]["y"]))
    assert [row[0] for row in line["preview"]] == ["2024-01-01", "2024-04-01"]


@pytest.fixture(scope="module")
def rights():
    info = pg_info()
    if "admin" not in info:
        pytest.skip("нет роли admin")
    db, role, password = make_rights_db(info, uuid.uuid4().hex[:8])
    yield info, db, role, password
    drop_rights_db(info, db, role)


def test_unreadable_table_and_column_are_not_touched(svc, tmp_path, rights):
    info, db, role, password = rights
    proj = svc.op("project.create", {"name": "Права", "parent": str(tmp_path / "docs"), "timezone": "UTC"})["path"]
    svc.op("source.connect", {"project": proj, "name": "lead", "pg": {"host": info["host"], "port": int(info["port"]), "database": db, "user": role, "ssl": "disable"},
                              "password": password, "tables": [], "trustExtensions": [], "acceptWarnings": True})
    job = svc.op("dashboard.options", {"project": proj, "source": "lead", "table": "public.nogo"})["job"]
    done = svc.job(job, 120)
    assert done["error"]["code"] == "no_access" and "public.nogo" in done["error"]["message"]
    assert not [e for e in svc.events if e["type"] == "build.options"]
    with pytest.raises(RpcFailure) as e:
        svc.op("dashboard.build", {"project": proj, "source": "lead", "table": "public.nogo", "title": "Х",
                                   "plan": {"date": None, "grain": None, "period": None, "measures": [{"column": None, "agg": "count"}], "dims": []}})
    assert e.value.code == "no_access"
    opts = get_options(svc, proj, "lead", "public.partial")  # c читать нельзя: колонки в предложении нет
    cols = {m["column"] for m in opts["measures"]} | {d["column"] for d in opts["dims"]} | {d["column"] for d in opts["dates"]}
    assert "c" not in cols and "a" in cols
    with pytest.raises(RpcFailure):
        svc.op("dashboard.build", {"project": proj, "source": "lead", "table": "public.partial", "title": "Х",
                                   "plan": {"date": None, "grain": None, "period": None, "measures": [{"column": "c", "agg": "sum"}], "dims": []}})


def test_hidden_column_is_not_offered(svc, tmp_path):
    proj = connect_bench(svc, tmp_path, "bench_clear")
    svc.op("source.update", {"project": proj, "source": "lead", "hidden": ["public.orders.total_amount"]})
    opts = get_options(svc, proj, "lead", "public.orders")
    assert "total_amount" not in {m["column"] for m in opts["measures"]}


def test_default_period_is_last_twelve_full_months():
    assert build_svc.default_period(date(2025, 12, 31), date(2026, 1, 5)) == (date(2025, 1, 1), date(2026, 1, 1))  # месяц закончен
    assert build_svc.default_period(date(2025, 12, 27), date(2026, 1, 5)) == (date(2024, 12, 1), date(2025, 12, 1))  # последний месяц неполный
    assert build_svc.default_period(date(2024, 2, 29), date(2024, 3, 1)) == (date(2023, 3, 1), date(2024, 3, 1))
    assert build_svc.default_period(None, date(2026, 3, 15)) == (date(2025, 3, 1), date(2026, 3, 1))
    assert build_svc.pick_grain(date(2025, 1, 1), date(2025, 1, 20)) == "day"
    assert build_svc.pick_grain(date(2023, 1, 1), date(2025, 12, 31)) == "month"
    assert build_svc.pick_grain(date(2000, 1, 1), date(2025, 12, 31)) == "year"


@pytest.mark.parametrize("dialect", ["postgres", "duckdb"])
def test_sql_is_built_by_expressions_and_names_are_quoted(dialect):
    import sqlglot

    sql = build_svc.make_sql(table='ta"ble', schema='sc"hema' if dialect == "postgres" else None, dialect=dialect, date_col='d"ate', grain="week", agg="sum", col='am"ount',
                             value="v", dim='di"m', unit='un"it', period_alias="Период", by_time=True)
    assert '"am""ount"' in sql and '"d""ate"' in sql and '"ta""ble"' in sql and "{{period.start}}" in sql and "'__PERIOD" not in sql
    tree = sqlglot.parse_one(sql.replace("{{period.start}}", "DATE '2025-01-01'").replace("{{period.end}}", "DATE '2026-01-01'"), read=dialect)
    assert "DATE_TRUNC" in tree.sql(dialect=dialect).upper()
