"""Файлы как источники через службу: осмотр, отказ без ответа, загрузка, запрос с паспортом, замена, учебный проект."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml
from svc_client import RpcFailure, Service

pytestmark = pytest.mark.skipif(os.name != "nt", reason="чтение файлов: Windows")


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path)
    yield s
    s.close()


def write_csv(path: Path, rows: list[str], header: str = "id;region;amount") -> Path:
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def spec(insp: dict, name: str, answers: dict | None = None) -> dict:
    out = {"path": insp["path"], "name": name, "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "columns": insp["columns"], "answers": answers or {}}
    for k in ("encoding", "delimiter", "decimal"):
        if insp.get(k):
            out[k] = insp[k]
    return out


def project(svc, tmp_path):
    return svc.op("project.create", {"name": "Файлы", "parent": str(tmp_path / "docs"), "timezone": "Asia/Almaty"})


def test_file_path_inspect_refusal_import_query_passport_and_replace(svc, tmp_path):
    f = write_csv(tmp_path / "sales.csv", ["1;север;1,101", "2;юг;2,205", "3;север;3,300"])
    proj = project(svc, tmp_path)
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    assert insp["name"] == "sales.csv" and [c["name"] for c in insp["columns"]] == ["id", "region", "amount"] and insp["rows"] == 3
    q = next(i for i in insp["issues"] if i["required"])
    assert q["id"].startswith("number_sep") and {c["id"] for c in q["choices"]} == {"thousands", "fraction"}
    # без ответа загрузка отказывает вопросом, а не внутренней ошибкой; ответ службой не подставляется
    with pytest.raises(RpcFailure) as e:
        svc.op("file.import", {"project": proj["path"], **spec(insp, "Продажи")}, timeout=300)
    assert e.value.code == "needs_answer" and e.value.data["detail"] == q["id"]
    assert svc.call("project.get", {"project": proj["path"]})["sources"] == []
    src = svc.op("file.import", {"project": proj["path"], **spec(insp, "Продажи", {q["id"]: "fraction"})}, timeout=300)
    assert src["kind"] == "file" and src["status"] == "ready" and src["file"]["rows"] == 3 and src["file"]["path"] == str(f)
    imp = Path(proj["path"]) / "sources" / f"{src['id']}.import.yaml"
    rec = yaml.safe_load(imp.read_text(encoding="utf-8"))
    assert rec["format"] == 1 and rec["file"] == "sales.csv" and rec["answers"] == {q["id"]: "fraction"} and rec["table"] == "prodazhi"
    yml = yaml.safe_load((Path(proj["path"]) / "project.yaml").read_text(encoding="utf-8"))
    assert yml["sources"][0]["type"] == "file" and yml["sources"][0]["import"] == f"sources/{src['id']}.import.yaml"
    tables = svc.call("source.tables", {"project": proj["path"]})
    assert tables[0]["name"] == "prodazhi" and [c["name"] for c in tables[0]["columns"]] == ["id", "region", "amount"]
    # запрос к таблице проекта и паспорт числа
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Файлы"})
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Сумма", "source": "local", "sql": "SELECT sum(amount) AS total FROM prodazhi"}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    step = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]
    assert step["result"] and step["result"]["rows"] == 1 and step["stale"] is False
    page = svc.call("result.page", {"project": proj["path"], "ref": step["result"]["ref"], "offset": 0, "limit": 1})
    assert float(page["rows"][0][0]) == pytest.approx(1.101 + 2.205 + 3.3)
    pas = svc.call("result.passport", {"project": proj["path"], "ref": step["result"]["ref"], "column": "total", "row": 0})
    assert pas["sql"].startswith("SELECT sum(amount)") and pas["verdict"] and pas["tables"] == ["prodazhi"]
    assert "main." not in json.dumps({k: v for k, v in pas.items() if k != "sql"}, ensure_ascii=False)  # служебная схема человеку не видна, SQL как был
    facts = svc.call("knowledge.list", {"project": proj["path"]})
    assert facts["facts"] and all(not f["table"].startswith("main.") and "main." not in f["text"] for f in facts["facts"])
    assert all("main." not in json.dumps(q, ensure_ascii=False) for q in facts["questions"])
    # замена: форма та же — загружается сразу; результат устарел (файл стал другим)
    write_csv(f, ["1;север;1,101", "2;юг;2,205", "3;север;3,300", "4;юг;4,400"])
    same = svc.op("file.replace", {"project": proj["path"], "source": src["id"], "path": str(f)}, timeout=300)
    assert same["differences"] == [] and same["source"]["file"]["rows"] == 4
    assert svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]["stale"] is True
    # форма изменилась: сначала список отличий, ничего не загружено без согласия
    g = write_csv(tmp_path / "sales2.csv", ["1;север;1,101;x"], header="id;region;amount;extra")
    first = svc.op("file.replace", {"project": proj["path"], "source": src["id"], "path": str(g)}, timeout=300)
    assert any("extra" in d for d in first["differences"]) and first["source"]["file"]["rows"] == 4 and first["source"]["file"]["path"] == str(f)
    done = svc.op("file.replace", {"project": proj["path"], "source": src["id"], "path": str(g), "acceptChanges": True}, timeout=300)
    assert done["source"]["file"]["rows"] == 1 and done["source"]["file"]["path"] == str(g) and done["differences"]
    # после перезапуска службы таблица на месте
    svc.restart()
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    assert svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]["result"]["rows"] == 1
    # таблица файла изучилась от запуска шага, и её можно изучить заново по кнопке
    assert svc.call("source.tables", {"project": proj["path"], "source": src["id"]})[0]["learned"] == "yes"
    assert "error" not in svc.job(svc.op("knowledge.scan", {"project": proj["path"], "source": src["id"]})["job"], 120)
    # удаление источника
    left = svc.op("source.remove", {"project": proj["path"], "source": src["id"]})
    assert left["sources"] == [] and not imp.exists()


def test_demo_project_is_built_by_the_real_service_files_analysis_dashboard(svc, tmp_path):
    first = svc.op("project.demo", timeout=120)
    assert first["job"] and first["sources"] == []  # проект отдаётся сразу, данные грузятся заданием
    done = svc.job(first["job"], 300)
    assert "error" not in done
    proj = svc.call("project.get", {"project": first["path"]})
    assert proj["notice"] is None
    names = {s["name"]: s for s in proj["sources"]}
    assert set(names) == {"Станции", "Прокат", "Ремонт"} and all(s["kind"] == "file" and s["status"] == "ready" for s in proj["sources"])
    assert names["Прокат"]["file"]["rows"] == 2490 and names["Ремонт"]["file"]["rows"] > 0  # 2400 поездок и 90 повторов; итоговая строка ремонта исключена
    first_id = next(c["id"] for c in proj["analyses"] if c["title"] == "Прокат: первый анализ")  # учебный анализ сохранён под прежним названием
    a = svc.call("analysis.get", {"project": proj["path"], "analysis": first_id})
    sql_steps = [s for s in a["steps"] if s["kind"] == "sql"]
    assert len(sql_steps) >= 8 and a["params"][0]["label"] == "Период" and all(s["result"] and not s["stale"] for s in sql_steps)
    assert any(s["chart"]["type"] == "line" for s in sql_steps if s.get("chart")) and any("zapros" not in s["sql"] and s["source"] == "local" for s in sql_steps)
    assert any(s["findings"] for s in sql_steps)
    by_title = {s["title"]: s for s in sql_steps}

    def first_cell(step, col=0):
        page = svc.call("result.page", {"project": proj["path"], "ref": step["result"]["ref"], "offset": 0, "limit": 1})
        return float(str(page["rows"][0][col]))

    total, uniq = by_title["Всего за период"], by_title["Поездки без повторов"]
    assert first_cell(total) > first_cell(uniq)  # повторы удваивают поездки: число с повторами больше
    # числа не вписаны в тексты: в шагах и текстах нет цифр результата
    assert not any(str(int(first_cell(total))) in (s.get("text") or "") for s in a["steps"])
    d = svc.call("dashboard.get", {"project": proj["path"], "dashboard": proj["dashboards"][0]["id"]})
    assert [t["chart"]["type"] for t in d["tiles"]].count("number") == 4 and {"area", "bar", "heat"} <= {t["chart"]["type"] for t in d["tiles"]}
    assert len(d["tiles"]) == 9 and "Всего за период" not in [t["title"] for t in d["tiles"]] and all(t["result"] and t["preview"] and t["params"] == {"period": "period"} for t in d["tiles"])
    assert d["params"][0]["type"] == "date_range" and d["params"][0]["label"] == "Период"
    # без пояса в программе: анализ можно запустить заново
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)


def test_demo_retry_after_a_failed_preparation_completes_without_duplicates(tmp_path):
    flag = tmp_path / "fail.flag"
    flag.write_text("x")
    s = Service(tmp_path, {"PROVENUM_TEST_LOCAL_FAIL": str(flag)})
    try:
        first = s.op("project.demo", timeout=60)
        assert "error" not in s.job(first["job"], 300)
        proj = s.call("project.get", {"project": first["path"]})
        assert proj["sources"] == [] and proj["analyses"] == [] and proj["dashboards"] == []  # старого «С чего начать» не остаётся
        assert proj["notice"] and "ещё раз" in proj["notice"] and "изоляции" not in proj["notice"]
        assert "TimeoutExpired" not in json.dumps(proj, ensure_ascii=False)
        flag.unlink()
        second = s.op("project.demo", timeout=60)
        assert second["path"] == first["path"] and second["job"]
        assert "error" not in s.job(second["job"], 300)
        proj = s.call("project.get", {"project": first["path"]})
        assert proj["notice"] is None and [x["name"] for x in proj["sources"]] == ["Станции", "Прокат", "Ремонт"]
        assert len(proj["analyses"]) == 2 and len(proj["dashboards"]) == 1
        # третий вызов ничего не создаёт: задания нет, дублей нет
        third = s.op("project.demo", timeout=60)
        assert third["job"] is None and len(third["sources"]) == 3 and len(third["analyses"]) == 2
    finally:
        s.close()


def test_demo_without_isolation_leaves_a_permanent_notice_and_a_log_line(tmp_path):
    s = Service(tmp_path, {"PROVENUM_LOCAL_REQUIRE_FULL": "1", "PROVENUM_LOCAL_DATA": str(tmp_path / "no-runtime"), "PATH": os.environ.get("PATH", "")})
    try:
        first = s.op("project.demo", timeout=60)
        s.job(first["job"], 600)
        proj = s.call("project.get", {"project": first["path"]})
        if proj["sources"]:
            pytest.skip("на этом компьютере чтение файлов работает")
        assert proj["notice"] and proj["analyses"] == []
    finally:
        s.close()


def test_prepare_progress_goes_to_the_running_job_and_prepare_timeout_has_its_own_text():
    import asyncio
    import io

    from analyst.contracts import AnalystError, ErrorCode
    from analyst.service import analyses as an
    from analyst.service.errors import ServiceError, from_exception
    from analyst.service.paths import AppPaths
    from analyst.service.rpc import Context

    async def go():
        out = io.BytesIO()
        ctx = Context(AppPaths(tmp := Path(__import__("tempfile").mkdtemp()), tmp / "docs"), out)

        async def run(job, progress):
            an.local_progress(ctx)("prepare", "Готовлю место для расчётов")

        job = ctx.jobs.start(run)
        await asyncio.sleep(0.3)
        return job, out.getvalue().decode("utf-8")

    job, text = asyncio.run(go())
    assert '"type":"job.progress"' in text and f'"job":"{job}"' in text and "Готовлю место для расчётов" in text

    class Slow:
        async def start(self):
            err = AnalystError(ErrorCode.CONNECTION, "prepare took long", "")
            err.detail = "local_prepare_timeout"
            raise err

    with pytest.raises(ServiceError) as e:
        asyncio.run(an.start_local(Slow()))
    assert e.value.message == "Подготовка расчётов идёт долго, повторите через минуту." and e.value.detail == "local_prepare_timeout"

    class Conflict(AnalystError):
        reason = "conflict"

    assert from_exception(Conflict(ErrorCode.SQL, "Файл уже загружен", "")).code == "conflict"


def test_inspect_passes_answers_to_the_reader(svc, tmp_path):
    f = write_csv(tmp_path / "s.csv", ["1;север;1,101", "2;юг;2,205"])
    first = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    q = next(i for i in first["issues"] if i["required"])
    again = svc.call("file.inspect", {"path": str(f), "answers": {q["id"]: "fraction"}}, timeout=300)
    assert q["id"] not in [i["id"] for i in again["issues"] if i["required"]] and q["id"] in [i["id"] for i in again["issues"]]
    assert again["rows"] == 2 and [r[2] for r in again["loaded"]] == ["1.101", "2.205"]
    other = svc.call("file.inspect", {"path": str(f), "answers": {q["id"]: "thousands"}}, timeout=300)
    assert [r[2] for r in other["loaded"]] != [r[2] for r in again["loaded"]]


def test_closing_stdin_stops_the_calculation_processes_and_removes_profiles_and_work_folders(tmp_path):
    import json as _json
    import tempfile
    import time as _t

    data = Path(tempfile.gettempdir()) / "provenum_test_data"  # тот же кэш, что у Service по умолчанию

    def records() -> dict[str, dict]:
        out = {}
        for f in (data / "profiles").glob("Provenum.*.json"):
            try:
                out[f.name] = _json.loads(f.read_text(encoding="utf-8") or "{}")
            except ValueError:
                continue
        return out

    s = Service(tmp_path)
    try:
        f = write_csv(tmp_path / "x.csv", ["1;север;1.5", "2;юг;2.5"])
        insp = s.call("file.inspect", {"path": str(f)}, timeout=300)  # отдельный исполнитель осмотра
        proj = project(s, tmp_path)
        s.op("file.import", {"project": proj["path"], **spec(insp, "Икс")}, timeout=300)  # исполнитель проекта
        import subprocess

        out = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ParentProcessId={s.proc.pid}').ProcessId"],
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60).stdout.split()
        pids = {s.proc.pid, *(int(x) for x in out if x.isdigit())}  # лаунчер venv и настоящий процесс службы
        mine = {n: r for n, r in records().items() if r.get("pid") in pids}  # записи профилей этого запуска
        assert len(mine) >= 2, "у каждого исполнителя свой профиль, пока служба работает"
        folders = [Path(d) for r in mine.values() for d in (r.get("extra") or [])]
        assert folders and all(d.exists() for d in folders)
    finally:
        t0 = _t.monotonic()
        s.proc.stdin.close()  # закрытие stdin = выход программы
        try:
            s.proc.wait(timeout=60)
        finally:
            s.close()
        assert _t.monotonic() - t0 < 30  # остановка ограничена по времени, закрытие не зависает
    assert s.proc.poll() is not None
    assert [n for n in mine if n in records()] == []  # профилей этого запуска нет
    assert [d for d in folders if d.exists()] == []  # рабочих папок этого запуска нет


def test_finding_on_the_analysis_screen_has_no_service_schema_and_a_general_title(svc, tmp_path):
    f = write_csv(tmp_path / "prokat.csv", [f"{i};юг;{i * 10}" for i in range(1, 41)] + [f"{i};юг;{i * 10}" for i in range(1, 11)], "id;region;amount")
    proj = project(svc, tmp_path)
    insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
    svc.op("file.import", {"project": proj["path"], **spec(insp, "prokat", {i["id"]: "thousands" for i in insp["issues"] if i["required"]})}, timeout=300)
    a = svc.op("analysis.create", {"project": proj["path"], "title": "Повторы"})
    svc.op("step.save", {"project": proj["path"], "analysis": a["id"], "step": {"kind": "sql", "title": "Сумма", "source": "local", "sql": "SELECT SUM(amount) AS total FROM prokat"}})
    svc.job(svc.op("step.run", {"project": proj["path"], "analysis": a["id"]})["job"], 300)
    step = svc.call("analysis.get", {"project": proj["path"], "analysis": a["id"]})["steps"][0]
    dup = [x for x in step["findings"] if x["id"] == "Ч-02"]
    assert dup, step["findings"]  # повторы строк целиком в таблице файла находятся
    for x in dup:
        assert x["title"] == "Повторный счёт строк" and "соединени" not in x["title"]
        assert "main." not in x["message"] and "main." not in x["fix"] and "prokat" in x["message"]
    # причина числа (плитка, паспорт, выгрузка) тоже без служебной схемы
    from analyst.service import analyses as an

    reason = an.number_state(Path(proj["path"]), a["id"], step["id"])["reason"]
    assert reason and "main." not in reason and "prokat" in reason and "Размножение строк при соединении" not in reason


def test_second_sheet_of_the_same_workbook_gets_its_own_name_and_a_free_name_is_offered_on_conflict(svc, tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    wb.active.title = "Север"
    wb.active.append(["день", "сумма"])
    for i in range(1, 6):
        wb.active.append([f"2024-01-0{i}", 100 + i])
    other = wb.create_sheet("Юг")
    other.append(["день", "сумма"])
    for i in range(1, 6):
        other.append([f"2024-02-0{i}", 200 + i])
    path = tmp_path / "Книга.xlsx"
    wb.save(path)
    proj = project(svc, tmp_path)
    names = {}
    for sheet in ("Север", "Юг"):
        insp = svc.call("file.inspect", {"path": str(path), "sheet": sheet}, timeout=300)
        names[sheet] = insp["name"]
        assert insp["sheets"] == ["Север", "Юг"] and sheet in insp["name"] and insp["name"] != "Книга.xlsx"  # имя по умолчанию называет лист
        svc.op("file.import", {"project": proj["path"], **spec(insp, insp["name"], {i["id"]: "thousands" for i in insp["issues"] if i["required"]})}, timeout=300)
    assert names["Север"] != names["Юг"]
    assert {s["name"] for s in svc.call("project.get", {"project": proj["path"]})["sources"]} == set(names.values())
    insp = svc.call("file.inspect", {"path": str(path), "sheet": "Юг"}, timeout=300)
    with pytest.raises(RpcFailure) as e:  # то же имя ещё раз: отказ называет свободное имя
        svc.op("file.import", {"project": proj["path"], **spec(insp, insp["name"], {i["id"]: "thousands" for i in insp["issues"] if i["required"]})}, timeout=300)
    assert e.value.code == "exists" and e.value.data["detail"] == f"{insp['name']} (2)" and e.value.data["detail"] in e.value.data["hint"]
    # замена файла работает для каждого листа отдельно
    wb2 = Workbook()
    wb2.active.title = "Север"
    wb2.active.append(["день", "сумма"])
    for i in range(1, 8):
        wb2.active.append([f"2024-01-0{i}", 100 + i])
    wb2.create_sheet("Юг").append(["день", "сумма"])
    wb2["Юг"].append(["2024-02-01", 1])
    path2 = tmp_path / "Книга2.xlsx"
    wb2.save(path2)
    for src in svc.call("project.get", {"project": proj["path"]})["sources"]:
        out = svc.op("file.replace", {"project": proj["path"], "source": src["id"], "path": str(path2), "acceptChanges": True}, timeout=300)
        assert out["source"]["status"] == "ready"
    rows = {s["name"]: s["file"]["rows"] for s in svc.call("project.get", {"project": proj["path"]})["sources"]}
    assert rows[names["Север"]] == 7 and rows[names["Юг"]] == 1  # у каждого листа свои данные


def test_old_xls_is_refused_with_advice_to_save_as_xlsx_in_both_languages(svc, tmp_path):
    f = tmp_path / "старый.xls"
    f.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)
    for lang, advice in (("ru", "«Сохранить как»"), ("en", "“Save as”")):
        svc.op("app.settings", {"language": lang})
        insp = svc.call("file.inspect", {"path": str(f)}, timeout=300)
        text = json.dumps(insp["issues"], ensure_ascii=False)
        assert "*.xlsx" in text and advice in text, text
    proj = svc.op("project.create", {"name": "Старый", "parent": str(tmp_path / "docs2"), "timezone": "UTC"})
    for lang, advice in (("ru", "xlsx"), ("en", "xlsx")):
        svc.op("app.settings", {"language": lang})
        with pytest.raises(RpcFailure) as e:
            svc.op("file.import", {"project": proj["path"], "path": str(f), "name": f"old-{lang}", "sheet": None, "headerRow": 1, "columns": [{"name": "a", "type": "text", "include": True}], "answers": {}}, timeout=300)
        assert e.value.code == "bad_file" and advice in (e.value.data.get("hint") or "") + e.value.data["message"]
        assert ("старый формат" in e.value.data["message"].lower()) if lang == "ru" else ("old excel" in e.value.data["message"].lower())
