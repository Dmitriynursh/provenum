"""Анализ: шаги, параметры (привязка), устаревание, выполнение заданием, находки, «здесь так и надо», страницы, паспорт."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from analyst.contracts import STAGE0_CHECKS
import yaml
from pg_support import direct_rows, pg_cfg, pg_info
from svc_client import RpcFailure, Service

PERIOD = {"name": "period", "type": "date_range", "value": {"start": "2024-11-01", "end": "2024-12-01"}}
SQL_COUNT = "SELECT count(*) AS n FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}}"


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


@pytest.fixture
def info():
    return pg_info()


@pytest.fixture
def env(svc, tmp_path, info):
    proj = svc.op("project.create", {"name": "Анализ", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})
    svc.op("source.connect", {"project": proj["path"], "name": "База", "pg": pg_cfg(info), "password": info["reader"]["password"],
                              "tables": [], "trustExtensions": [], "acceptWarnings": False})
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Заказы за месяц"})
    return proj, a


def save(svc, proj, a, **step):
    return svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": step})


def run(svc, proj, a, step=None, **kw):
    params = {"project": proj["path"], "analysis": a["id"], **({"step": step} if step else {}), **kw}
    job = svc.op("step.run", params)["job"]
    done = svc.job(job, 120)
    assert "error" not in done, done
    return svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})


def direct(info, sql):
    import asyncio

    import asyncpg

    async def go():
        c = await asyncpg.connect(host=info["host"], port=int(info["port"]), database="bench_clear", user=info["reader"]["user"], password=info["reader"]["password"])
        try:
            return await c.fetchval(sql)
        finally:
            await c.close()

    return asyncio.run(go())


def test_analysis_document_is_yaml_and_sql_files_with_params(svc, env):
    proj, a = env
    root = Path(proj["path"])
    assert a["id"] == "заказы-за-месяц" and a["steps"] == [] and a["state"] == "not_checked"
    upd = svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [PERIOD]})
    assert upd["params"] == [PERIOD]
    a2 = save(svc, proj, a, kind="sql", title="Сколько заказов", sql=SQL_COUNT)
    step = a2["steps"][0]
    assert step["id"] == "s1" and step["source"] == "база" and step["author"] == "user" and step["stale"] is False and step["state"] == "not_checked"
    assert step["result"] is None and step["sql"].startswith("SELECT count(*)")
    doc = yaml.safe_load((root / "analyses" / a["id"] / "analysis.yaml").read_text(encoding="utf-8"))
    assert doc["params"]["period"] == {"type": "date_range", "start": "2024-11-01", "end": "2024-12-01"}
    assert doc["steps"][0]["file"] == "01_skolko_zakazov.sql"
    assert (root / "analyses" / a["id"] / doc["steps"][0]["file"]).read_text(encoding="utf-8").strip() == SQL_COUNT
    text = save(svc, proj, a, kind="text", title="Заметка", text="Период — календарный месяц", after=None)
    assert [s["kind"] for s in text["steps"]] == ["text", "sql"] and text["steps"][0]["state"] == "clean"
    cards = svc.call("project.get", {"project": proj["path"]})["analyses"]
    assert cards[0]["id"] == a["id"] and cards[0]["stale"] is False


def test_run_binds_params_and_matches_a_direct_query(svc, env, info):
    proj, a = env
    svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [PERIOD]})
    save(svc, proj, a, kind="sql", title="Сколько", sql=SQL_COUNT)
    got = run(svc, proj, a)
    step = got["steps"][0]
    expected = direct(info, "select count(*) from public.orders where order_date >= date '2024-11-01' and order_date < date '2024-12-01'")
    assert step["stale"] is False and step["state"] in ("clean", "not_checked") and step["result"]["rows"] == 1
    page = svc.call("result.page", {"project": proj["path"], "ref": step["result"]["ref"], "offset": 0, "limit": 10})
    assert page["rows"] == [[expected]] and page["total"] == 1
    assert any(e["type"] == "step.changed" and e["step"]["id"] == "s1" and e["step"]["result"] for e in svc.events)
    assert len(step["findings"]) == len(STAGE0_CHECKS) and all(f["title"] for f in step["findings"])
    # параметр изменён: шаг устарел, а не пересчитан молча
    svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"],
                               "params": [{**PERIOD, "value": {"start": "2024-10-01", "end": "2024-11-01"}}]})
    assert svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]["stale"] is True
    again = run(svc, proj, a)["steps"][0]
    assert again["stale"] is False and again["result"]["ref"] != step["result"]["ref"]
    # и после перезапуска состояние то же
    svc.restart()
    assert svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]["stale"] is False


def test_param_value_is_bound_never_pasted(svc, env, info):
    proj, a = env
    hostile = "x'; DROP TABLE public.orders; --"
    svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [{"name": "city", "type": "text", "value": hostile}]})
    save(svc, proj, a, kind="sql", title="По городу", sql="SELECT count(*) AS n FROM public.customers WHERE city = {{city}}")
    step = run(svc, proj, a)["steps"][0]
    page = svc.call("result.page", {"project": proj["path"], "ref": step["result"]["ref"], "offset": 0, "limit": 5})
    assert page["rows"] == [[0]]
    assert direct(info, "select count(*) from public.orders") > 0
    assert hostile not in step["sql"] and "$1" not in step["sql"]


def test_missing_param_and_other_bad_sql_are_step_errors_not_crashes(svc, env):
    proj, a = env
    save(svc, proj, a, kind="sql", title="Без параметра", sql="SELECT 1 FROM public.orders WHERE order_date >= {{missing}}")
    save(svc, proj, a, kind="sql", title="Запись", sql="DELETE FROM public.orders")
    save(svc, proj, a, kind="sql", title="Опечатка", sql="SELEKT 1")
    got = run(svc, proj, a)
    errors = [s["error"]["code"] for s in got["steps"]]
    assert errors[0] == "bad_param" and errors[1] in ("sql_denied", "needs_human") and errors[2] in ("sql_denied", "bad_sql")
    assert all(s["state"] == "blocked" and s["result"] is None for s in got["steps"])


def test_findings_accept_and_unaccept_on_sql_change(svc, env):
    proj, a = env
    svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [PERIOD]})
    bad = "SELECT count(*) AS n FROM public.orders WHERE order_date >= {{period.start}} AND order_date <= {{period.end}}"
    save(svc, proj, a, kind="sql", title="Включая конец", sql=bad)
    step = run(svc, proj, a)["steps"][0]
    warn = next(f for f in step["findings"] if f["result"] == "warning")
    assert step["state"] == "warning" and warn["id"] == "Ч-06" and warn["fix"]
    with pytest.raises(RpcFailure) as e:
        svc.op("check.accept", {"project": proj["path"], "analysis": a["id"], "step": "s1", "check": "Ч-06", "reason": " "})
    assert e.value.code == "bad_request"
    with pytest.raises(RpcFailure) as e:
        svc.op("check.accept", {"project": proj["path"], "analysis": a["id"], "step": "s1", "check": "Ч-01", "reason": "ок"})
    assert e.value.code == "conflict"  # чистую проверку принимать нечего
    accepted = svc.op("check.accept", {"project": proj["path"], "analysis": a["id"], "step": "s1", "check": "Ч-06", "reason": "Так принято в отчёте"})
    assert accepted["state"] in ("accepted", "not_checked") and accepted["state"] != "warning" and accepted["accepted"][0]["reason"] == "Так принято в отчёте" and accepted["accepted"][0]["check"] == "Ч-06"
    ref = accepted["result"]["ref"]
    p = svc.call("result.passport", {"project": proj["path"], "ref": ref, "column": "n", "key": {}})
    assert p["state"] != "warning" and p["accepted"][0]["check"] == "Ч-06"
    # запрос изменён: пометка снята, шаг устарел
    changed = save(svc, proj, a, id="s1", kind="sql", sql=bad.replace("<=", "<"))["steps"][0]
    assert changed["accepted"] == [] and changed["stale"] is True
    fixed = run(svc, proj, a)["steps"][0]
    assert fixed["state"] in ("clean", "not_checked") and all(f["result"] != "warning" for f in fixed["findings"])


def test_pages_sort_filter_and_the_1000_limit_leave_the_result_untouched(svc, env, info):
    proj, a = env
    save(svc, proj, a, kind="sql", title="Клиенты", sql="SELECT customer_id, name, city FROM public.customers ORDER BY customer_id")
    step = run(svc, proj, a)["steps"][0]
    ref, total = step["result"]["ref"], step["result"]["rows"]
    assert [c["name"] for c in step["result"]["columns"]] == ["customer_id", "name", "city"] and step["result"]["columns"][0]["type"] == "integer"
    p1 = svc.call("result.page", {"project": proj["path"], "ref": ref, "offset": 0, "limit": 5})
    assert p1["total"] == total and [r[0] for r in p1["rows"]] == [r[0] for r in direct_rows("select customer_id from public.customers order by customer_id limit 5")] and p1["index"] == [0, 1, 2, 3, 4]
    desc = svc.call("result.page", {"project": proj["path"], "ref": ref, "offset": 0, "limit": 3, "sort": {"column": "customer_id", "desc": True}})
    assert [r[0] for r in desc["rows"]] == [r[0] for r in direct_rows("select customer_id from public.customers order by customer_id desc limit 3")]
    flt = svc.call("result.page", {"project": proj["path"], "ref": ref, "offset": 0, "limit": 1000, "filter": "алматы"})
    assert 0 < flt["total"] < total and all("Алматы" in r[2] for r in flt["rows"])
    again = svc.call("result.page", {"project": proj["path"], "ref": ref, "offset": 0, "limit": 5})
    assert again == p1  # сортировка и отбор расчёт не меняют
    for bad in ({"limit": 1001}, {"limit": 0}, {"offset": -1}):
        with pytest.raises(RpcFailure) as e:
            svc.call("result.page", {"project": proj["path"], "ref": ref, **{"offset": 0, "limit": 5, **bad}})
        assert e.value.code == "bad_request"
    with pytest.raises(RpcFailure) as e:
        svc.call("result.page", {"project": proj["path"], "ref": ref, "offset": 0, "limit": 5, "sort": {"column": "нет", "desc": False}})
    assert e.value.code == "bad_request"


def test_passport_of_a_cell_has_a_plain_verdict_and_the_whole_story(svc, env, info):
    proj, a = env
    svc.op("analysis.update", {"project": proj["path"], "analysis": a["id"], "params": [PERIOD]})
    save(svc, proj, a, kind="sql", title="Клиенты по городам",
         sql="SELECT city, count(*) AS n FROM public.customers GROUP BY city ORDER BY city")
    step = run(svc, proj, a)["steps"][0]
    first = svc.call("result.page", {"project": proj["path"], "ref": step["result"]["ref"], "offset": 0, "limit": 1})["rows"][0]
    p = svc.call("result.passport", {"project": proj["path"], "ref": step["result"]["ref"], "column": "n", "key": {"city": first[0]}})
    assert p["value"] == first[1] and p["display"] and p["verdict"] and not p["verdict"].endswith(".") and p["state"] in ("clean", "not_checked", "warning")
    assert p["sql"].startswith("SELECT city") and p["stepId"] == "s1" and p["tables"] == ["public.customers"] and p["source"] == "База"
    assert len(p["findings"]) == len(STAGE0_CHECKS) and p["truncated"] is False and p["executedAt"]
    with pytest.raises(RpcFailure) as e:
        svc.call("result.passport", {"project": proj["path"], "ref": step["result"]["ref"], "column": "n", "key": {}})
    assert e.value.code == "bad_request"  # строк много, ключ обязателен
    with pytest.raises(RpcFailure) as e:
        svc.call("result.passport", {"project": proj["path"], "ref": step["result"]["ref"], "column": "n", "key": {"city": "Нет такого города"}})
    assert e.value.code == "not_found"
    with pytest.raises(RpcFailure) as e:
        svc.call("result.passport", {"project": proj["path"], "ref": step["result"]["ref"], "column": "нет", "key": {}})
    assert e.value.code == "bad_request"


def test_steps_move_delete_undo_and_cycles(svc, env):
    proj, a = env
    s1 = save(svc, proj, a, kind="text", title="Один", text="1")
    s2 = save(svc, proj, a, kind="text", title="Два", text="2")
    s3 = save(svc, proj, a, kind="text", title="Три", text="3", after=None)
    assert [s["title"] for s in s3["steps"]] == ["Три", "Один", "Два"]
    moved = svc.op("step.move", {"project": proj["path"], "analysis": a["id"], "step": "s3", "after": "s2"})
    assert [s["title"] for s in moved["steps"]] == ["Один", "Два", "Три"]
    deleted = svc.op("step.delete", {"project": proj["path"], "analysis": a["id"], "step": "s2"})
    assert [s["title"] for s in deleted["steps"]] == ["Один", "Три"]
    svc.op("edit.undo", {"project": proj["path"]})
    assert [s["title"] for s in svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"]] == ["Один", "Два", "Три"]
    # зависимость местных шагов по кругу
    save(svc, proj, a, kind="sql", title="First", source="local", sql="SELECT * FROM second")
    with pytest.raises(RpcFailure):
        save(svc, proj, a, kind="sql", title="Second", source="local", sql="SELECT * FROM first")
    with pytest.raises(RpcFailure) as e:
        save(svc, proj, a, kind="sql", title="Без источника", sql="SELECT 1", source="нет-такого")
    assert e.value.code == "not_found"


def test_local_steps_run_in_the_isolated_process_or_say_why_not(svc, env):
    proj, a = env
    save(svc, proj, a, kind="sql", title="Файл", source="local", sql="SELECT 1")
    step = run(svc, proj, a)["steps"][0]
    if step["state"] == "blocked":
        assert step["error"]["code"] == "local_unavailable" and step["error"]["message"]  # причина названа, а не внутренняя ошибка
    else:
        assert step["result"] and step["result"]["rows"] == 1


def test_run_needs_a_trusted_project_and_query_check_works_without_running(svc, env, tmp_path):
    proj, a = env
    save(svc, proj, a, kind="sql", title="Шаг", sql="SELECT 1 AS x FROM public.orders")
    out = svc.call("query.check", {"project": proj["path"], "source": "база", "sql": "SELECT 1 AS x FROM public.orders", "params": []})
    learning = [f for f in out["findings"] if f["id"] == "learning"]
    assert len(out["findings"]) - len(learning) == len(STAGE0_CHECKS) and "error" not in out
    assert [f["result"] for f in learning] == ["not_checked"]  # таблица ещё не изучена: об этом сказано до запуска
    bad = svc.call("query.check", {"project": proj["path"], "source": "база", "sql": "DELETE FROM public.orders", "params": []})
    assert any(f["result"] == "blocked" for f in bad["findings"])
    miss = svc.call("query.check", {"project": proj["path"], "source": "база", "sql": "SELECT {{missing}}", "params": []})
    assert miss["error"]["code"] == "bad_param"
    (Path(proj["path"]) / "PROJECT.md").write_text("снаружи\n", encoding="utf-8")
    with pytest.raises(RpcFailure) as e:
        svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})
    assert e.value.code == "not_trusted"


def test_a_running_step_can_be_cancelled(svc, env):
    proj, a = env
    save(svc, proj, a, kind="sql", title="Тяжёлый",
         sql="SELECT count(*) AS n FROM public.order_items a, public.order_items b, public.orders c WHERE a.quantity + b.quantity > c.total_amount")
    job = svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"]
    svc.wait_event(lambda e: e["type"] == "job.progress" and e["job"] == job, 30)
    svc.call("job.cancel", {"job": job})
    done = svc.job(job, 60)
    assert done.get("error", {}).get("code") == "canceled"  # запрос тяжёлый: за 30 секунд он идёт, отмена его останавливает
    got = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]
    assert got["result"] is None and got["stale"] is False and got["state"] == "not_checked"  # отменённое не оставило полуготового результата


def test_no_secrets_in_the_project_runs_or_stderr(svc, env, info, tmp_path):
    proj, a = env
    save(svc, proj, a, kind="sql", title="Шаг", sql="SELECT count(*) AS n FROM public.customers")
    run(svc, proj, a)
    svc.close()
    secret = info["reader"]["password"].encode()
    for f in list((tmp_path / "docs").rglob("*")) + list((tmp_path / "appdata").rglob("*")):
        if f.is_file():
            assert secret not in f.read_bytes(), f
    assert secret.decode() not in svc.stderr()


def test_result_columns_carry_the_hidden_flag_by_position(svc, env):
    proj, a = env
    svc.op("source.update", {"project": proj["path"], "source": "база", "hidden": ["public.customers.email"]})
    save(svc, proj, a, kind="sql", title="Производная", sql="SELECT name, upper(email) AS u FROM public.customers")
    save(svc, proj, a, kind="sql", title="Звёздочка", sql="SELECT * FROM public.customers")
    save(svc, proj, a, kind="sql", title="Порядок", sql="SELECT name FROM public.customers ORDER BY email")
    save(svc, proj, a, kind="sql", title="Чистый", sql="SELECT city, count(*) AS n FROM public.customers GROUP BY city")
    steps = run(svc, proj, a)["steps"]
    flags = [[c["hidden"] for c in s["result"]["columns"]] for s in steps]
    assert flags[0] == [False, True]
    assert flags[1] == [False, False, False, False, True, False]  # customer_id, name, city, segment, email, created_at
    assert flags[2] == [True]
    assert flags[3] == [False, False]
