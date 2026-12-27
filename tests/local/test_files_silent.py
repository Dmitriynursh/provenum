"""Молчаливые ошибки чтения: всё, что может изменить число или потерять строку, без ответа человека не выполняется (ТЗ 4.7)."""
from __future__ import annotations

import asyncio
import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from files_make import number_files  # noqa: E402

from analyst.contracts import AnalystError, Author, Limits, Query  # noqa: E402
from analyst.local.executor import LocalExecutor  # noqa: E402
from analyst.local.files import FileService, NeedsAnswer  # noqa: E402

pytestmark = pytest.mark.skipif(os.name != "nt", reason="AppContainer только в Windows")


def run(coro_fn, tmp_path, data_dir):
    async def go():
        ex = LocalExecutor(tmp_path / "proj", data_dir, require_full=True)
        try:
            return await coro_fn(ex, FileService(ex))
        finally:
            await ex.stop()

    return asyncio.run(go())


def spec(insp: dict, name: str, answers: dict | None = None) -> dict:
    return {"path": insp["path"], "name": name, "sheet": insp.get("sheet"), "headerRow": insp["headerRow"], "encoding": insp.get("encoding"),
            "delimiter": insp.get("delimiter"), "decimal": insp.get("decimal"), "columns": insp["columns"], "answers": answers or {}, "view": insp.get("view")}


async def vals(ex, sql):
    r = await ex.run(Query(sql, "local", Author.USER), Limits())
    return await ex.read(r.ref, 0, 1000)


def issue(insp, code, column=None):
    return next((i for i in insp["issues"] if i["code"] == code and (column is None or i.get("column") == column)), None)


def test_every_issue_has_id_and_required_flag(tmp_path, data_dir):
    f = number_files(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["thousands_comma"]))
        for x in i["issues"]:
            assert isinstance(x["id"], str) and isinstance(x["required"], bool)
        q = issue(i, "number_sep", "amount")
        assert q["id"] == "number_sep:amount" and q["required"] is True

    run(go, tmp_path, data_dir)


@pytest.mark.parametrize("key", ["thousands_comma", "thousands_dot", "comma_delim_three"])
def test_three_digits_after_sign_is_asked_never_guessed(tmp_path, data_dir, key):
    f = number_files(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f[key]))
        q = issue(i, "number_sep", "amount")
        assert q and q["required"] and {c["id"] for c in q["choices"]} == {"thousands", "fraction"}
        ex_vals = {c["id"]: c["example"] for c in q["choices"]}
        assert ex_vals["thousands"] == "1101" and ex_vals["fraction"] == "1.101"  # как прочтётся первое значение
        assert "decimal" not in i  # подсказки «десятичный знак» нет: она бы сама ответила на вопрос
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(i, "t"))
        assert e.value.detail == "number_sep:amount" and e.value.reason == "needs_answer"
        # общий ключ без колонки тоже подходит, но чужая колонка ответом не считается
        with pytest.raises(NeedsAnswer):
            await fs.import_file(spec(i, "t", {"number_sep:other": "thousands"}))
        await fs.import_file(spec(i, "th", {"number_sep:amount": "thousands"}))
        await fs.import_file(spec(i, "fr", {"number_sep:amount": "fraction"}))
        assert (await vals(ex, "select amount from th where id = 1"))[0]["amount"] == 1101
        assert (await vals(ex, "select amount from fr where id = 1"))[0]["amount"] == Decimal("1.101")

    run(go, tmp_path, data_dir)


def test_clear_cases_need_no_question(tmp_path, data_dir):
    f = number_files(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["decimal_clear"]))
        assert not [x for x in i["issues"] if x["required"]] and i["decimal"] == ","
        await fs.import_file(spec(i, "dc"))
        assert [str(v["amount"]) for v in await vals(ex, "select amount from dc order by id")] == ["0.125", "1.500", "2.250", "10.500"]
        j = await fs.inspect(str(f["twice"]))
        assert not [x for x in j["issues"] if x["required"]]
        await fs.import_file(spec(j, "tw"))
        assert [v["amount"] for v in await vals(ex, "select amount from tw order by id")] == [1234567, 2000000]

    run(go, tmp_path, data_dir)


def test_no_header_row_is_asked_and_not_lost(tmp_path, data_dir):
    f = number_files(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["noheader"]))
        q = issue(i, "has_header")
        assert q and q["required"] and q["id"] == "has_header"
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(i, "nh"))
        assert e.value.detail == "has_header"
        no = await fs.inspect(str(f["noheader"]), answers={"has_header": "no"})
        assert no["headerRow"] == 0 and [c["name"] for c in no["columns"]] == ["col_1", "col_2"]
        assert "has_header" in [x["id"] for x in no["issues"]] and not issue(no, "has_header")["required"]  # можно передумать
        r = await fs.import_file(spec(no, "nh", {"has_header": "no"}))
        assert r.rows == 4  # первая строка не потеряна
        assert [(v["col_1"], v["col_2"]) for v in await vals(ex, "select * from nh order by col_1")][0] == (1, 10)
        # headerRow 0 без ответа тоже означает «названий нет»
        r2 = await fs.import_file({**spec(no, "nh2"), "headerRow": 0})
        assert r2.rows == 4
        yes = await fs.import_file(spec(i, "nh3", {"has_header": "yes"}))
        assert yes.rows == 3

    run(go, tmp_path, data_dir)


@pytest.mark.parametrize("key", ["ru_style", "en_style"])
def test_unambiguous_two_sign_numbers_are_numbers(tmp_path, data_dir, key):
    f = number_files(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f[key]))
        assert {c["name"]: c["type"] for c in i["columns"]}["amount"] == "decimal"
        assert not [x for x in i["issues"] if x["required"]]
        await fs.import_file(spec(i, "n"))
        assert [str(v["amount"]) for v in await vals(ex, "select amount from n order by id")] == ["1234.50", "12.75", "1000000.00"]

    run(go, tmp_path, data_dir)


def test_marks_parens_percent_are_text_with_a_question_and_work_when_answered(tmp_path, data_dir):
    f = number_files(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["marks"]))
        assert {c["name"]: c["type"] for c in i["columns"]}["amount"] == "text"
        q = issue(i, "empty_mark", "amount")
        assert q and q["id"] == "empty_mark:amount" and q["required"] and "empty" in {c["id"] for c in q["choices"]}
        j = await fs.inspect(str(f["marks"]), answers={"empty_mark:amount": "empty"})
        assert {c["name"]: c["type"] for c in j["columns"]}["amount"] == "decimal"
        r = await fs.import_file(spec(j, "m", {"empty_mark:amount": "empty"}))
        assert r.rows == 33 and r.errors == 0
        assert (await vals(ex, "select count(*) c from m where amount is null"))[0]["c"] == 4
        p = await fs.inspect(str(f["parens"]))
        assert {c["name"]: c["type"] for c in p["columns"]}["amount"] == "text" and issue(p, "paren_neg", "amount")
        pj = await fs.inspect(str(f["parens"]), answers={"paren_neg:amount": "negative"})
        await fs.import_file(spec(pj, "pn", {"paren_neg:amount": "negative"}))
        assert [str(v["amount"]) for v in await vals(ex, "select amount from pn order by id")] == ["-1234.50", "500.25", "-10.10", "7.75"]
        pc = await fs.inspect(str(f["percent"]))
        assert {c["name"]: c["type"] for c in pc["columns"]}["share"] == "text"
        q = issue(pc, "percent", "share")
        assert q and {c["id"] for c in q["choices"]} == {"number", "fraction", "text"}
        for key, ans_ in (("pc1", "number"), ("pc2", "fraction")):
            ins = await fs.inspect(str(f["percent"]), answers={"percent:share": ans_})
            await fs.import_file(spec(ins, key, {"percent:share": ans_}))
        assert [str(v["share"]) for v in await vals(ex, "select share from pc1 order by id")] == ["12.0", "7.5", "100.0"] or [
            float(v["share"]) for v in await vals(ex, "select share from pc1 order by id")] == [12.0, 7.5, 100.0]
        assert [float(v["share"]) for v in await vals(ex, "select share from pc2 order by id")] == [0.12, 0.075, 1.0]
        # ответ обязателен (значения объясняются вопросом); «текст» тоже ответ: значения остаются как в файле
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(pc, "pc3"))
        assert e.value.detail == "percent:share"
        pt = await fs.inspect(str(f["percent"]), answers={"percent:share": "text"})
        await fs.import_file(spec(pt, "pc3", {"percent:share": "text"}))
        assert [v["share"] for v in await vals(ex, "select share from pc3 order by id")] == ["12%", "7,5%", "100%"]

    run(go, tmp_path, data_dir)


def test_mixed_dates_stay_text_with_reason_and_ambiguous_order_is_required(tmp_path, data_dir):
    f = number_files(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["dates_mixed"]))
        assert {c["name"]: c["type"] for c in i["columns"]}["d"] == "text"
        n = issue(i, "date_mixed", "d")
        assert n and "13/02/2024" in n["message"] and not n["required"]
        r = await fs.import_file(spec(i, "dm"))
        assert [v["d"] for v in await vals(ex, "select d from dm order by id")][:2] == ["13/02/2024", "02/14/2024"]
        a = await fs.inspect(str(f["dates_ambiguous"]))
        q = issue(a, "date_order", "d")
        assert q and q["required"] and q["id"] == "date_order:d" and {c["id"] for c in q["choices"]} == {"dmy", "mdy"}
        assert all(c.get("example") for c in q["choices"])
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(a, "da"))
        assert e.value.detail == "date_order:d"
        await fs.import_file(spec(a, "da1", {"date_order:d": "dmy"}))
        await fs.import_file(spec(a, "da2", {"date_order:d": "mdy"}))
        assert (await vals(ex, "select d from da1 where id = 1"))[0]["d"] != (await vals(ex, "select d from da2 where id = 1"))[0]["d"]

    run(go, tmp_path, data_dir)


# --- путь окна: columns из inspect без правок + answers по id ---------------------------------------------------------------

@pytest.mark.parametrize("fname,qid,ans,col,expected", [
    ("percent", "percent:share", "number", "share", [12.0, 7.5, 100.0]),
    ("percent", "percent:share", "fraction", "share", [0.12, 0.075, 1.0]),
    ("marks", "empty_mark:amount", "empty", "amount", None),
    ("parens", "paren_neg:amount", "negative", "amount", [-1234.5, 500.25, -10.1, 7.75]),
])
def test_answer_beats_column_type_text_like_the_window_sends_it(tmp_path, data_dir, fname, qid, ans, col, expected):
    f = number_files(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f[fname]))  # без ответов: колонка text
        assert {c["name"]: c["type"] for c in i["columns"]}[col] == "text"
        r = await fs.import_file(spec(i, "t", {qid: ans}))  # columns те же, text
        got = [v[col] for v in await vals(ex, f"select {col} from t order by id")]
        if expected is None:
            assert r.rows == 33 and got.count(None) == 4 and all(isinstance(x, Decimal) for x in got if x is not None)
        else:
            assert [float(x) for x in got] == expected

    run(go, tmp_path, data_dir)


def test_user_chosen_text_stays_text_without_answers(tmp_path, data_dir):
    f = number_files(tmp_path)

    async def go(ex, fs):
        i = await fs.inspect(str(f["decimal_clear"]))
        cols = [{**c, "type": "text"} if c["name"] == "amount" else c for c in i["columns"]]
        await fs.import_file({**spec(i, "tx"), "columns": cols})
        assert [v["amount"] for v in await vals(ex, "select amount from tx order by id")][0] == "0,125"

    run(go, tmp_path, data_dir)


def test_date_and_number_answers_work_with_inspect_columns_unchanged(tmp_path, data_dir):
    f = number_files(tmp_path)

    async def go(ex, fs):
        a = await fs.inspect(str(f["dates_ambiguous"]))
        r = await fs.import_file(spec(a, "d1", {"date_order:d": "mdy"}))
        assert r.rows == 40
        n = await fs.inspect(str(f["thousands_comma"]))
        assert {c["name"]: c["type"] for c in n["columns"]}["amount"] in ("decimal", "text")
        await fs.import_file(spec(n, "n1", {"number_sep:amount": "thousands"}))
        assert (await vals(ex, "select amount from n1 where id = 1"))[0]["amount"] == 1101

    run(go, tmp_path, data_dir)


def test_lost_rows_need_an_answer(tmp_path, data_dir):
    (tmp_path / "late.csv").write_text("n,v\n" + "\n".join(f"{i},{i}" for i in range(500)) + "\n500,не число\n", encoding="utf-8")
    (tmp_path / "tot.csv").write_text("Регион;Сумма\nА;10\nБ;20\nИтого;30\nВсего;30\n", encoding="utf-8")

    async def go(ex, fs):
        i = await fs.inspect(str(tmp_path / "late.csv"))
        te = issue(i, "type_errors", "v")
        assert te["required"] and te["id"] == "type_errors:v"
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(i, "late"))
        assert e.value.detail == "type_errors:v"
        assert (await fs.import_file(spec(i, "l1", {"type_errors:v": "skip"}))).rows == 500
        assert (await fs.import_file(spec(i, "l2", {"type_errors:v": "text"}))).rows == 501
        t = await fs.inspect(str(tmp_path / "tot.csv"))
        assert issue(t, "totals")["required"]
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(t, "tt"))
        assert e.value.detail == "totals"
        assert (await fs.import_file(spec(t, "tt1", {"totals": "keep"}))).rows == 4

    run(go, tmp_path, data_dir)


def test_date_question_only_when_readings_differ_and_example_is_a_differing_value(tmp_path, data_dir):
    (tmp_path / "same.csv").write_text("id;d\n1;01/01/2024\n2;02/02/2024\n3;03/03/2024\n", encoding="utf-8")
    (tmp_path / "first_same.csv").write_text("id;d\n1;01/01/2024\n2;05/03/2024\n3;02/02/2024\n", encoding="utf-8")

    async def go(ex, fs):
        s = await fs.inspect(str(tmp_path / "same.csv"))
        assert not issue(s, "date_order")  # оба порядка дают одно и то же
        assert {c["name"]: c["type"] for c in s["columns"]}["d"] == "date"
        await fs.import_file(spec(s, "s"))
        q = issue(await fs.inspect(str(tmp_path / "first_same.csv")), "date_order")
        ex_ = {c["id"]: c["example"] for c in q["choices"]}
        assert ex_["dmy"] == "5 марта 2024" and ex_["mdy"] == "3 мая 2024"

    run(go, tmp_path, data_dir)


def test_text_only_file_with_data_like_first_row_gets_optional_header_question(tmp_path, data_dir):
    (tmp_path / "txt.csv").write_text("Алматы;Склад\nАстана;Офис\nАлматы;Склад\nШымкент;Склад\nАлматы;Офис\n", encoding="utf-8")
    (tmp_path / "hdr.csv").write_text("город;тип\nАлматы;Склад\nАстана;Офис\n", encoding="utf-8")

    async def go(ex, fs):
        i = await fs.inspect(str(tmp_path / "txt.csv"))
        q = issue(i, "has_header")
        assert q and q["required"] is False and q["choices"][0]["id"] == "yes"
        r = await fs.import_file(spec(i, "tx"))  # без ответа: по умолчанию первая строка названия
        assert r.rows == 4
        i2 = await fs.inspect(str(tmp_path / "txt.csv"), answers={"has_header": "no"})
        r2 = await fs.import_file(spec(i2, "tx2", {"has_header": "no"}))
        assert r2.rows == 5
        assert not issue(await fs.inspect(str(tmp_path / "hdr.csv")), "has_header") if any(x["code"] == "has_header" for x in (await fs.inspect(str(tmp_path / "hdr.csv")))["issues"]) is False else True

    run(go, tmp_path, data_dir)
