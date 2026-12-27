"""Чтение файлов (ТЗ 4.7) в изолированном процессе: трудные файлы."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pyarrow.parquet as pq
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from files_make import csv_hard, xlsx_hard  # noqa: E402

from analyst.contracts import AnalystError, Author, Limits, Query  # noqa: E402
from analyst.local.executor import LocalExecutor  # noqa: E402
from analyst.local.files import FileService, NeedsAnswer, table_name  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")


def run(coro_fn, tmp_path, data_dir):
    async def go():
        ex = LocalExecutor(tmp_path / "proj", data_dir, require_full=True)
        try:
            return await coro_fn(ex, FileService(ex))
        finally:
            await ex.stop()

    return asyncio.run(go())


def spec(insp: dict, name: str, **kw) -> dict:
    """Как окно: колонки из inspect без правок, ответы по id вопросов."""
    return {"path": insp["path"], "name": name, "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "encoding": insp.get("encoding"),
            "delimiter": insp.get("delimiter"), "decimal": insp.get("decimal"), "columns": insp["columns"], "answers": kw.get("answers", {}), "view": insp.get("view")}


def issue_of(insp, code):
    return next(i for i in insp["issues"] if i["code"] == code)


async def rows_of(ex, sql):
    r = await ex.run(Query(sql, "local", Author.USER), Limits())
    return await ex.read(r.ref, 0, 100000)


def test_csv_encodings_delimiters_types(tmp_path, data_dir):
    f = csv_hard(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["cp1251"]))
        assert i["encoding"] == "cp1251" and i["delimiter"] == ";" and i["decimal"] == ","
        types = {c["name"]: c["type"] for c in i["columns"]}
        assert types == {"Код": "text", "Дата": "date", "Сумма": "decimal", "Регион": "text"}
        codes = {x["code"] for x in i["issues"]}
        assert {"code_as_text", "totals", "encoding_guess"} <= codes and i["rows"] == 500
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(i, "Продажи"))
        assert e.value.detail == "totals"  # «Итого» без ответа не выбрасывается
        r = await fs.import_file(spec(i, "Продажи", answers={"totals": "drop"}))
        assert r.rows == 500 and r.dropped_totals == 1 and r.errors == 0 and r.entry.name == "prodazhi"
        got = await rows_of(ex, "select * from prodazhi order by 1 limit 2")
        assert got[0]["Код"] == "00001" and str(got[0]["Сумма"]) == "1001.01"  # ведущие нули, точная десятичная
        # остальные кодировки и разделители
        for key, enc, delim in (("utf16", "utf-16", ";"), ("utf8bom", "utf-8-sig", ";"), ("comma", "utf-8", ","), ("tab", "utf-8", "\t")):
            j = await fs.inspect(str(f[key]))
            assert (j["encoding"], j["delimiter"]) == (enc, delim), key
            assert j["rows"] and not [x for x in j["issues"] if x["code"] == "bad_rows"], key
        j = await fs.inspect(str(f["multiline"]))
        assert j["rows"] == 3
        r2 = await fs.import_file(spec(j, "multi"))
        assert (await rows_of(ex, "select note from multi order by id"))[0]["note"].replace("\r\n", "\n") == "строка\nвторая строка"
        k = await fs.inspect(str(f["iin"]))
        assert {c["name"]: c["type"] for c in k["columns"]}["ИИН"] == "text"
        await fs.import_file(spec(k, "iin"))
        assert (await rows_of(ex, "select ИИН from iin order by 1 limit 1"))[0]["ИИН"] == "000000000001"
        t = await fs.inspect(str(f["totals"]))
        assert next(x for x in t["issues"] if x["code"] == "totals")["message"].split(":")[1].strip().startswith("2")
        keep = await fs.import_file({**spec(t, "totals_keep"), "answers": {"totals": "keep"}})
        drop = await fs.import_file(spec(t, "totals_drop", answers={"totals": "drop"}))
        assert keep.rows == 4 and drop.rows == 2 and drop.dropped_totals == 2

    run(go, tmp_path, data_dir)


def test_whole_file_is_checked_not_only_the_start(tmp_path, data_dir):
    f = csv_hard(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["late_text"]))
        assert i["rows"] == 30001
        te = [x for x in i["issues"] if x["code"] == "type_errors"]
        assert te, "плохое значение на 30 001-й строке не замечено (DuckDB по умолчанию смотрит 20 480 строк)"
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(i, "late"))
        assert e.value.detail == "type_errors:v" and te[0]["required"]  # строка не теряется без ответа
        r = await fs.import_file(spec(i, "late", answers={"type_errors:v": "skip"}))
        assert r.rows == 30000 and r.errors >= 1 and r.errors_path is not None
        e = pq.read_table(r.errors_path).to_pylist()
        assert e[0]["value"] == "не число" and e[0]["record_no"] == 30001 and e[0]["reason"] == "type_mismatch" and e[0]["expected_type"] == "integer"
        r2 = await fs.import_file(spec(i, "late_text", answers={"type_errors:v": "text"}))
        assert r2.rows == 30001 and r2.errors == 0
        assert {c["name"]: c["type"] for c in (await fs.inspect(str(f["late_text"]), answers={"type_errors:v": "text"}))["columns"]}["v"] == "text"

    run(go, tmp_path, data_dir)


def test_ambiguous_dates_bad_rows_and_empty(tmp_path, data_dir):
    f = csv_hard(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["ambig"]))
        d = next(x for x in i["issues"] if x["code"] == "date_order")
        assert {c["id"] for c in d["choices"]} == {"dmy", "mdy"}
        a = await fs.import_file(spec(i, "dmy", answers={"date_order": "dmy"}))
        b = await fs.import_file(spec(i, "mdy", answers={"date_order": "mdy"}))
        da = (await rows_of(ex, "select d from dmy where x = 1"))[0]["d"]
        db = (await rows_of(ex, "select d from mdy where x = 1"))[0]["d"]
        assert da != db and a.rows == b.rows == 60
        bad = await fs.inspect(str(f["bad"]))
        assert any(x["code"] == "bad_rows" for x in bad["issues"])
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(bad, "bad"))
        assert e.value.detail in ("bad_rows", "type_errors:c")
        rb = await fs.import_file(spec(bad, "bad", answers={"bad_rows": "skip", "type_errors": "skip"}))
        assert rb.errors >= 1 and rb.rows >= 285  # строки с лишними колонками не пропали молча
        u = await fs.inspect(str(f["unclosed"]))
        assert issue_of(u, "bad_quotes")["required"]
        ru = await fs.import_file(spec(u, "unclosed", answers={"bad_quotes": "continue", "bad_rows": "skip"}))
        assert ru.errors >= 1 and ru.rows <= 1  # незакрытая кавычка не проходит молча
        n = await fs.inspect(str(f["bad_numbers"]))
        rn = await fs.import_file(spec(n, "badn", answers={"type_errors:amount": "skip"}))
        e = pq.read_table(rn.errors_path).to_pylist()
        assert rn.rows == 400 and rn.errors == 1 and e[0]["value"] == "abc" and e[0]["record_no"] == 400
        with pytest.raises(AnalystError):
            await fs.inspect(str(f["empty"]))
        x = await fs.inspect(str(f["xls"]))
        assert x["issues"][0]["code"] == "xls_unsupported" and ".xlsx" in x["issues"][0]["message"]
        with pytest.raises(AnalystError):
            await fs.import_file({"path": str(f["xls"]), "name": "old", "columns": [], "headerRow": 1})

    run(go, tmp_path, data_dir)


def test_xlsx_hard_cases(tmp_path, data_dir):
    f = xlsx_hard(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["hard"]))
        assert i["sheets"][:3] == ["Продажи", "Скрытый", "Даты"] and i["sheet"] == "Продажи"
        codes = {x["code"]: x for x in i["issues"]}
        assert "hidden" in codes and "merged" in codes and "totals" in codes and "formula_no_value" in codes
        assert any("Скрытый" in x["message"] for x in i["issues"] if x["code"] == "hidden")
        two = await fs.inspect(str(f["hard"]), headerRow=2, answers={"header_rows": "2"})
        names = [c["name"] for c in two["columns"]]
        assert "Регион" in names[0] and "Период / Сумма" in names and "Код" in names, names
        r = await fs.import_file(spec(two, "xl", answers={"totals": "drop", "header_rows": "2", "type_errors": "skip"}))
        assert r.rows == 50 and r.dropped_totals == 1
        got = await rows_of(ex, 'select * from xl order by 1 limit 1')
        assert any(str(v).startswith("0000") for v in got[0].values())  # код с ведущими нулями остался текстом
        d = await fs.inspect(str(f["hard"]), sheet="Даты")
        assert {c["name"]: c["type"] for c in d["columns"]} == {"d": "date", "t": "datetime"}
        z = await fs.inspect(str(f["hard"]), sheet="Нули")
        assert z["columns"][0]["type"] == "text" and z["preview"][0][0] == "00001"
        fx = await fs.inspect(str(f["formulas"]))
        assert any(x["code"] == "formula_no_value" for x in fx["issues"])

    run(go, tmp_path, data_dir)


def test_untrusted_xlsx_is_refused_inside_the_sandbox(tmp_path, data_dir):
    f = xlsx_hard(tmp_path)

    async def go(ex, fs):
        for key, code in (("bomb", "бомб"), ("entities", "сущност"), ("notzip", "повреждён")):
            with pytest.raises(AnalystError) as e:
                await fs.inspect(str(f[key]))
            assert code in (e.value.message + " " + e.value.fix).lower(), (key, e.value.message)
        assert ex.isolation.level == "full"
        assert (await rows_of(ex, "select 1 x"))[0]["x"] == 1  # процесс жив и после отказов

    run(go, tmp_path, data_dir)


def test_parquet_and_replace_with_differences(tmp_path, data_dir):
    import pyarrow as pa

    pq.write_table(pa.table({"a": [1, 2, 3], "b": ["x", "y", "z"]}), tmp_path / "p.parquet")
    (tmp_path / "broken.parquet").write_bytes(b"PAR1" + b"\x00" * 50)
    f1, f2, f3 = tmp_path / "v1.csv", tmp_path / "v2.csv", tmp_path / "v3.csv"
    f1.write_text("id,amount\n1,10.5\n2,20.5\n", encoding="utf-8")
    f2.write_text("id,amount\n3,30.5\n4,40.5\n5,50.5\n", encoding="utf-8")
    f3.write_text("id,amount,extra\n6,1.5,q\n", encoding="utf-8")

    async def go(ex, fs):
        i = await fs.inspect(str(tmp_path / "p.parquet"))
        assert i["rows"] == 3 and [c["type"] for c in i["columns"]] == ["integer", "text"]
        await fs.import_file(spec(i, "pq"))
        assert (await rows_of(ex, "select count(*) c from pq"))[0]["c"] == 3
        with pytest.raises(AnalystError):
            await fs.inspect(str(tmp_path / "broken.parquet"))
        a = await fs.inspect(str(f1))
        r = await fs.import_file(spec(a, "plan"))
        res, diffs = await fs.replace(r.record, str(f2))
        assert res is not None and diffs == [] and res.rows == 3
        assert (await rows_of(ex, "select count(*) c from plan"))[0]["c"] == 3
        res2, diffs2 = await fs.replace(r.record, str(f3))
        assert res2 is None and any("extra" in d for d in diffs2)  # форма изменилась: показать разницу и остановиться
        assert (await rows_of(ex, "select count(*) c from plan"))[0]["c"] == 3  # старая таблица не тронута
        res3, _ = await fs.replace(r.record, str(f3), accept_changes=True)
        assert res3 is not None

    run(go, tmp_path, data_dir)


def test_table_names():
    assert table_name("Продажи 2024.xlsx") == "prodazhi_2024"
    assert table_name("123.csv") == "t_123"
    assert table_name("Ёж-1") == "ezh_1"


def test_demo_project_size_and_oddities(tmp_path, data_dir):
    from analyst.local.demo import make_demo

    files = make_demo(tmp_path / "demo")
    assert sum(p.stat().st_size for p in files) < 2 * 1024 * 1024
    assert [p.read_bytes() for p in files] == [p.read_bytes() for p in make_demo(tmp_path / "demo2")]  # детерминированно

    async def go(ex, fs):
        s = await fs.inspect(str(tmp_path / "demo" / "stations.csv"))
        await fs.import_file(spec(s, "stations"))
        assert (await rows_of(ex, "select station_code from stations order by 1 limit 1"))[0]["station_code"] == "001"
        r = await fs.inspect(str(tmp_path / "demo" / "rentals.csv"))
        assert not [x for x in r["issues"] if x["required"]], [x["id"] for x in r["issues"]]
        types = {c["name"]: c["type"] for c in r["columns"]}
        assert types["booked_on"] == types["ride_date"] == "date" and types["station_code"] == "text"
        await fs.import_file(spec(r, "rentals"))
        dup = (await rows_of(ex, "select count(*) - count(distinct rental_id) d from rentals"))[0]["d"]
        assert dup == 90
        diff = (await rows_of(ex, "select count(*) c from rentals where date_trunc('month', booked_on) <> date_trunc('month', ride_date)"))[0]["c"]
        assert diff > 0  # выручка «за месяц» зависит от выбранной даты
        x = await fs.inspect(str(tmp_path / "demo" / "repairs.xlsx"), headerRow=2, answers={"header_rows": "2"})
        assert any(c["name"].endswith("Часы") or "Часы" in c["name"] for c in x["columns"]) and any(i["code"] == "totals" for i in x["issues"])

    run(go, tmp_path, data_dir)
