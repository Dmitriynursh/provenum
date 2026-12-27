"""Короткие строки, файл без строк, коды отказов, тексты для человека, замена файла с новыми вопросами."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from files_make import csv_hard, xlsx_hard  # noqa: E402

from analyst.contracts import AnalystError  # noqa: E402
from analyst.local.executor import LocalExecutor  # noqa: E402
from analyst.local.files import FileError, FileService, NeedsAnswer  # noqa: E402
from analyst.service.errors import from_exception  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")


def run(coro_fn, tmp_path, data_dir):
    async def go():
        ex = LocalExecutor(tmp_path / "proj", data_dir, require_full=True)
        try:
            return await coro_fn(ex, FileService(ex))
        finally:
            await ex.stop()

    return asyncio.run(go())


def spec(insp, name, answers=None):
    return {"path": insp["path"], "name": name, "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "encoding": insp.get("encoding"),
            "delimiter": insp.get("delimiter"), "decimal": insp.get("decimal"), "columns": insp["columns"], "answers": answers or {}, "view": insp.get("view")}


async def vals(ex, sql):
    from analyst.contracts import Author, Limits, Query

    r = await ex.run(Query(sql, "local", Author.USER), Limits())
    return await ex.read(r.ref, 0, 1000)


def issue(insp, code):
    return next((i for i in insp["issues"] if i["code"] == code), None)


def w(tmp_path, name, text, enc="utf-8"):
    p = tmp_path / name
    p.write_bytes(text.encode(enc))
    return str(p)


def test_short_rows_need_an_answer(tmp_path, data_dir):
    f = w(tmp_path, "short.csv", "id;город;v\n1;А;10\n2;Б\n3\n4;Г;40\n")

    async def go(ex, fs):
        i = await fs.inspect(f)
        q = issue(i, "short_rows")
        assert q and q["required"] and q["id"] == "short_rows" and {c["id"] for c in q["choices"]} == {"pad", "skip"}
        assert "2" in q["message"] and "№ 2, 3" in q["message"] and "∅" in q["message"]  # число строк, номера, пример
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(i, "s"))
        assert e.value.detail == "short_rows"
        pad = await fs.import_file(spec(i, "pad", {"short_rows": "pad"}))
        sk = await fs.import_file(spec(i, "sk", {"short_rows": "skip"}))
        assert pad.rows == 4 and sk.rows == 2
        assert (await vals(ex, "select count(*) c from pad where v is null"))[0]["c"] == 2
        assert [v["id"] for v in await vals(ex, "select id from sk order by id")] == [1, 4]

    run(go, tmp_path, data_dir)


def test_columns_empty_in_the_whole_file_are_not_short_rows(tmp_path, data_dir):
    a = w(tmp_path, "tail_missing.csv", "a;b;c\n1;2\n3;4\n")  # хвостовой колонки нет во всём файле
    b = w(tmp_path, "tail_empty.csv", "a;b;c\n1;2;\n3;4;\n")
    c = w(tmp_path, "trailing.csv", "id;v\n1;10;\n2;20;\n3;30;\n")  # лишний разделитель в конце каждой строки

    async def go(ex, fs):
        for path in (a, b):
            i = await fs.inspect(path)
            assert not [x for x in i["issues"] if x["required"]], (path, i["issues"])
            assert (await fs.import_file(spec(i, "t" + Path(path).stem))).rows == 2
        i = await fs.inspect(c)
        n = issue(i, "trailing_delimiter")
        assert n and not n["required"] and not [x for x in i["issues"] if x["required"]]
        r = await fs.import_file(spec(i, "tr"))
        assert r.rows == 3 and r.entry.columns and [x["name"] for x in r.entry.columns] == ["id", "v"]

    run(go, tmp_path, data_dir)


def test_header_only_file_has_its_own_error(tmp_path, data_dir):
    f = w(tmp_path, "head.csv", "id;v\n")

    async def go(ex, fs):
        for call in (lambda: fs.inspect(f), lambda: fs.import_file({"path": f, "name": "h", "headerRow": 1, "columns": [{"name": "id", "type": "text", "include": True}], "answers": {}})):
            with pytest.raises(FileError) as e:
                await call()
            assert e.value.kind == "header_only" and "названия колонок" in e.value.message and "нет строк" in e.value.message
            assert "Не выбрано" not in e.value.message

    run(go, tmp_path, data_dir)


def test_failure_codes_and_hints_follow_the_cause(tmp_path, data_dir):
    csvs = csv_hard(tmp_path)
    xl = xlsx_hard(tmp_path)
    (tmp_path / "bin.csv").write_bytes(bytes(range(256)) * 40)
    (tmp_path / "dir").mkdir()
    cases = {
        "empty": (str(csvs["empty"]), "bad_file", "empty_file"),
        "notzip": (str(xl["notzip"]), "bad_file", "bad_xlsx"),
        "bomb": (str(xl["entities"]), "bad_file", "xlsx_entities"),
        "binary": (str(tmp_path / "bin.csv"), "bad_file", "bad_kind"),
        "xls": (str(csvs["xls"]), None, None),
        "missing": (str(tmp_path / "net.csv"), "file_missing", "not_found"),
        "dir": (str(tmp_path / "dir"), "file_missing", "is_dir"),
    }

    async def go(ex, fs):
        hints = {}
        for key, (path, reason, kind) in cases.items():
            if reason is None:
                continue
            with pytest.raises(AnalystError) as e:
                await fs.inspect(path)
            assert e.value.reason == reason and e.value.kind == kind, (key, getattr(e.value, "kind", None), e.value.message)
            rpc = from_exception(e.value)
            assert rpc.code == reason and rpc.message == e.value.message and rpc.hint == e.value.fix  # окно выбирает действие по коду
            hints[key] = e.value.fix
        assert len(set(hints.values())) == len(hints), hints  # у каждой причины своя подсказка
        h = await fs.inspect(str(csvs["xls"]))
        assert h["issues"][0]["code"] == "xls_unsupported"

    run(go, tmp_path, data_dir)


def test_human_texts_dates_in_words_and_first_rejected_lines(tmp_path, data_dir):
    d = w(tmp_path, "d.csv", "id;d\n1;01/01/2024\n2;05/03/2024\n3;02/02/2024\n")
    b = w(tmp_path, "b.csv", "a,b,c\n1,2,3\n4,5,6,7,8\n9,10,11\n12,13,14,15\n16,17,18\n19,20,21,22\n23,24,25,26\n" + "\n".join(f"{i},{i},{i}" for i in range(40)) + "\n")

    async def go(ex, fs):
        q = issue(await fs.inspect(d), "date_order")
        labels = " ".join(c["label"] for c in q["choices"])
        assert "5 марта 2024" in labels and "3 мая 2024" in labels and "2024-0" not in labels
        assert {c["example"] for c in q["choices"]} == {"5 марта 2024", "3 мая 2024"}
        i = await fs.inspect(b)
        r = issue(i, "bad_rows")
        assert r["required"] and "Строки файла: 3, 5, 7…" in r["message"]
        n = int(r["message"].split(":")[1].split()[0].rstrip("."))
        assert n == 4  # число названо сразу

    run(go, tmp_path, data_dir)


def test_replace_asks_again_for_short_rows_and_new_questions(tmp_path, data_dir):
    first = w(tmp_path, "v1.csv", "id;v\n1;10\n2\n3;30\n4\n5;50\n")  # 2 короткие строки, ответ «дополнить»
    same = w(tmp_path, "v2.csv", "id;v\n6;60\n7\n8;80\n9\n10;100\n")  # те же 2 — старый ответ годится
    more = w(tmp_path, "v3.csv", "id;v\n11\n12\n13\n14;1\n15\n16;5\n17;5\n")  # короткие строки теперь 4
    totals = w(tmp_path, "v4.csv", "id;v\n16;1\n17;2\nИтого;3\n")  # новый вопрос: строка «Итого»
    ok_totals = w(tmp_path, "v5.csv", "id;v\n18;1\n19;2\n")

    async def go(ex, fs):
        i = await fs.inspect(first)
        r = await fs.import_file(spec(i, "plan", {"short_rows": "pad"}))
        assert r.rows == 5 and r.record["answer_basis"]["short_rows"] == 2
        res, diffs = await fs.replace(r.record, same)
        assert res is not None and res.rows == 5  # число прежнее: ответ годится
        with pytest.raises(NeedsAnswer) as e:
            await fs.replace(r.record, more)
        assert e.value.detail == "short_rows" and "прошлый раз было 2" in e.value.message
        with pytest.raises(NeedsAnswer) as e:
            await fs.replace(r.record, totals)
        assert e.value.detail == "totals"  # вопроса не было раньше, старые ответы его не закрывают
        res2, _ = await fs.replace(r.record, ok_totals)
        assert res2 is not None and res2.rows == 2

    run(go, tmp_path, data_dir)


def test_header_narrower_than_data_asks_which_column_has_no_name(tmp_path, data_dir):
    f = w(tmp_path, "narrow.csv", "a;b\n1;2;3\n4;5;6\n")
    x = xlsx_hard(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(f)
        q = issue(i, "header_shift")
        assert q and q["required"] and {c["id"] for c in q["choices"]} == {"last", "first"}
        ex_ = {c["id"]: c["example"] for c in q["choices"]}
        assert ex_["last"] == "a = 1, b = 2, col_3 = 3" and ex_["first"] == "col_1 = 1, a = 2, b = 3"  # пример первой строки
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(i, "n"))
        assert e.value.detail == "header_shift"
        last = await fs.inspect(f, answers={"header_shift": "last"})
        first = await fs.inspect(f, answers={"header_shift": "first"})
        assert [c["name"] for c in last["columns"]] == ["a", "b", "col_3"] and [c["name"] for c in first["columns"]] == ["col_1", "a", "b"]
        await fs.import_file(spec(last, "l", {"header_shift": "last"}))
        await fs.import_file(spec(first, "fi", {"header_shift": "first"}))
        assert (await vals(ex, "select a, b, col_3 from l order by a"))[0] == {"a": 1, "b": 2, "col_3": 3}
        assert (await vals(ex, "select col_1, a, b from fi order by a"))[0] == {"col_1": 1, "a": 2, "b": 3}
        # Excel: пустая ячейка шапки сама показывает своё место, вопроса нет
        h = await fs.inspect(str(x["hard"]), headerRow=2, answers={"header_rows": "2"})
        assert not issue(h, "header_shift")

    run(go, tmp_path, data_dir)


def test_named_but_empty_columns_are_reported(tmp_path, data_dir):
    f = w(tmp_path, "emptycols.csv", "a;b;c;d\n1;2;;\n3;4;;\n")

    async def go(ex, fs):
        i = await fs.inspect(f)
        n = issue(i, "empty_columns")
        assert n and not n["required"] and "c, d" in n["message"]
        assert [c["include"] for c in i["columns"]] == [True, True, False, False]
        assert not [x for x in i["issues"] if x["required"]]
        assert (await fs.import_file(spec(i, "ec"))).rows == 2

    run(go, tmp_path, data_dir)


def test_last_short_row_without_final_newline_hints_truncated_copy(tmp_path, data_dir):
    cut = w(tmp_path, "cut.csv", "id;v\n1;10\n2;20\n3")
    ok = w(tmp_path, "ok.csv", "id;v\n1;10\n2;20\n3\n")

    async def go(ex, fs):
        q = issue(await fs.inspect(cut), "short_rows")
        assert q and "обрезан при копировании" in q["message"]
        q2 = issue(await fs.inspect(ok), "short_rows")
        assert q2 and "обрезан" not in q2["message"]  # перевод строки есть: подсказки нет

    run(go, tmp_path, data_dir)
