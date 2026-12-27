"""Путь окна по каждому вопросу и каждому варианту ответа: inspect -> ответ -> inspect с answers -> import с columns из второго осмотра.
Разные варианты обязаны давать разные таблицы, иначе вариант лишний. Плюс отказ при несоответствии колонок ответам и тексты по каталогу."""
from __future__ import annotations

import ast
import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from files_make import number_files  # noqa: E402

from analyst.contracts import AnalystError, Author, Limits, Query  # noqa: E402
from analyst.local.executor import LocalExecutor  # noqa: E402
from analyst.local.files import FileError, FileService, NeedsAnswer  # noqa: E402
from analyst.service.errors import from_exception  # noqa: E402
from analyst.text import M, render  # noqa: E402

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


def w(tmp_path, name, text, enc="utf-8"):
    p = tmp_path / name
    p.write_bytes(text.encode(enc))
    return str(p)


async def table(ex, name):
    from analyst.local.files import table_name

    t = table_name(name)
    r = await ex.run(Query(f"select * from {t}", "local", Author.USER), Limits())
    desc = [(c.name, c.type) for c in r.columns]
    rows = await ex.read(r.ref, 0, 1000)
    return desc, [tuple(sorted((k, str(v)) for k, v in row.items())) for row in rows]


def cases(tmp_path):
    f = number_files(tmp_path)
    return [
        ("has_header", "has_header", ["yes", "no"], {}, w(tmp_path, "hh.csv", "1;10\n2;20\n3;30\n"), True),
        ("header_shift", "header_shift", ["last", "first"], {}, w(tmp_path, "hs.csv", "город;сумма\n1;Алматы;100\n2;Астана;200\n"), True),
        ("header_rows", "header_rows", ["1", "2", "3"], {}, w(tmp_path, "hr.csv", "Город;Продажи;Продажи\n;план;факт\nАлматы;10;12\nАстана;20;22\nШымкент;30;32\n"), True),
        ("number_sep", "number_sep:amount", ["thousands", "fraction"], {}, str(f["thousands_comma"]), True),
        ("date_order", "date_order:d", ["dmy", "mdy"], {}, w(tmp_path, "do.csv", "id;d\n1;05/03/2024\n2;07/04/2024\n3;08/09/2024\n"), True),
        ("type_errors", "type_errors:v", ["skip", "text"], {}, w(tmp_path, "te.csv", "id;v\n" + "\n".join(f"{i};{i}" for i in range(80)) + "\n80;oops\n"), True),
        ("totals", "totals", ["drop", "keep"], {}, w(tmp_path, "to.csv", "Регион;Сумма\nА;10\nБ;20\nИтого;30\n"), True),
        ("short_rows", "short_rows", ["pad", "skip"], {}, w(tmp_path, "sr.csv", "id;город;v\n1;А;10\n2;Б\n3;В;30\n"), True),
        ("empty_mark", "empty_mark:amount", ["empty", "text"], {}, str(f["marks"]), True),
        ("paren_neg", "paren_neg:amount", ["negative", "text"], {}, str(f["parens"]), True),
        ("percent", "percent:share", ["number", "fraction", "text"], {}, str(f["percent"]), True),
        ("number_unit", "number_unit:amount", ["split", "text"], {}, w(tmp_path, "nu.csv", "id;amount\n1;1500 KZT\n2;20 USD\n3;300 KZT\n"), True),
        ("date_forms", "date_forms:d", ["both", "text"], {}, w(tmp_path, "df.csv", "id;d\n1;2024-03-05\n2;05.03.2024\n3;2024-04-01\n4;20.04.2024\n5;31.12.2023\n"), True),
        ("unit_sign", "unit_sign:a", ["keep", "iso"], {"number_unit:a": "split"}, w(tmp_path, "us.csv", "id;a\n1;$20\n2;20 USD\n3;$5\n"), True),
        ("encoding_guess", "encoding_guess", ["cp1251", "cp866", "cp1252"], {}, w(tmp_path, "enc.csv", "Город;Сумма\nАлматы;10\nАстана;20\n", "cp1251"), False),
    ]


def test_every_question_every_variant_through_the_window_path_gives_different_tables(tmp_path, data_dir):
    async def go(ex, fs):
        for name, qid, variants, extra, path, required in cases(tmp_path):
            i1 = await fs.inspect(path)
            q = next((x for x in i1["issues"] if x["id"] == qid), None)
            assert q, (name, [x["id"] for x in i1["issues"]])
            assert q["reinspect"] is True and q["required"] is required, (name, q["required"])
            assert {c["id"] for c in q["choices"]} == set(variants), name
            seen: dict = {}
            for v in variants:
                ans = {qid: v, **extra}
                if name == "header_rows" and v == "1":  # подпись второй строки среди чисел теперь спрашивается как плохое значение: человек оставляет текстом
                    ans["type_errors"] = "text"
                i2 = await fs.inspect(path, answers=ans)
                q2 = next((x for x in i2["issues"] if x["id"] == qid), None)
                assert q2 is not None and q2["required"] is False, (name, v)  # отвеченный вопрос остаётся, чтобы человек мог передумать
                left = [x["id"] for x in i2["issues"] if x["required"]]
                assert not left, (name, v, left)
                await fs.import_file(spec(i2, f"{name}_{v}", ans))  # columns, headerRow и view из второго осмотра
                seen[v] = await table(ex, f"{name}_{v}")
            assert len({repr(t) for t in seen.values()}) == len(variants), f"{name}: варианты дали одинаковые таблицы {seen}"

    run(go, tmp_path, data_dir)


def test_answers_that_change_names_make_columns_from_the_first_inspect_a_conflict(tmp_path, data_dir):
    p = w(tmp_path, "hs.csv", "город;сумма\n1;Алматы;100\n2;Астана;200\n")
    q = w(tmp_path, "hh.csv", "1;10\n2;20\n3;30\n")

    async def go(ex, fs):
        i1 = await fs.inspect(p)
        with pytest.raises(AnalystError) as e:  # колонки из осмотра без ответа, а ответ меняет имена: молча по-своему не читаем
            await fs.import_file(spec(i1, "x", {"header_shift": "first"}))
        assert e.value.reason == "conflict" and "изменился после ответа" in e.value.message
        assert from_exception(e.value).code == "conflict"
        i2 = await fs.inspect(p, answers={"header_shift": "first"})
        await fs.import_file(spec(i2, "ok", {"header_shift": "first"}))
        j1 = await fs.inspect(q)
        with pytest.raises(AnalystError) as e2:
            await fs.import_file(spec(j1, "y", {"has_header": "no"}))
        assert e2.value.reason == "conflict"
        # имена, исправленные человеком после нового осмотра, сохраняются (отпечаток вида тот же)
        j2 = await fs.inspect(q, answers={"has_header": "no"})
        cols = [{**c, "name": "номер" if c["name"] == "col_1" else c["name"]} for c in j2["columns"]]
        await fs.import_file({**spec(j2, "kept", {"has_header": "no"}), "columns": cols})
        desc, rows = await table(ex, "kept")
        assert [n for n, _ in desc] == ["номер", "col_2"] and len(rows) == 3
        # а колонки от другого вида (отпечаток не тот) отклоняются, даже если имена выглядят правдоподобно
        with pytest.raises(AnalystError) as e3:
            await fs.import_file({**spec(j2, "z", {"has_header": "no"}), "view": j1["view"]})
        assert e3.value.reason == "conflict"
        # без отпечатка: число и имена колонок должны совпасть с видом по ответам
        with pytest.raises(AnalystError) as e4:
            await fs.import_file({**spec(j2, "u", {"has_header": "no"}), "view": None, "columns": j1["columns"]})
        assert e4.value.reason == "conflict"

    run(go, tmp_path, data_dir)


def test_two_row_header_is_required_when_the_second_row_continues_it(tmp_path, data_dir):
    p = w(tmp_path, "hr.csv", "Город;Продажи;Продажи\n;план;факт\nАлматы;10;12\nАстана;20;22\n")
    plain = w(tmp_path, "plain.csv", "Город;Сумма\nАлматы;10\nАстана;20\n")

    async def go(ex, fs):
        i = await fs.inspect(p)
        q = next(x for x in i["issues"] if x["code"] == "header_rows")
        assert q["required"] and q["id"] == "header_rows"
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(i, "h"))
        assert e.value.detail == "header_rows"
        two = await fs.inspect(p, answers={"header_rows": "2"})
        assert [c["name"] for c in two["columns"]] == ["Город", "Продажи / план", "Продажи / факт"] and two["rows"] == 2
        assert {c["name"]: c["type"] for c in two["columns"]}["Продажи / план"] == "integer"
        r = await fs.import_file(spec(two, "h2", {"header_rows": "2"}))
        assert r.rows == 2
        assert not any(x["code"] == "header_rows" for x in (await fs.inspect(plain))["issues"])  # обычная шапка вопроса не вызывает

    run(go, tmp_path, data_dir)


def test_texts_follow_language_rules_and_come_from_the_catalog(tmp_path, data_dir):
    p = w(tmp_path, "hs.csv", "город;сумма\n1;Алматы;100\n2;Астана;200\n")

    async def go(ex, fs):
        i = await fs.inspect(p)
        q = next(x for x in i["issues"] if x["code"] == "header_shift")
        assert isinstance(q["message"], M)
        assert "В шапке 2 названия, а в данных 3 колонки" in q["message"]  # ru: форма по числу, как положено
        assert q["message"].render("en") == "The header has 2 names, the data has 3 columns: it is unclear which column has no name. The answer decides where the numbers go"
        assert render("file_q_header_shift", "ru", {"k": 1, "n": 5}).startswith("В шапке 1 название, а в данных 5 колонок")
        with pytest.raises(AnalystError) as e:
            await fs.inspect(str(tmp_path / "нет.csv"))
        assert isinstance(e.value.message, M) and e.value.message.render("en").startswith("File not found")

    run(go, tmp_path, data_dir)


def test_no_user_visible_russian_strings_left_in_readers_and_files():
    """Тексты для человека идут через каталог analyst.text; русские строки остаются только там, где это распознавание данных (слова «итого», «да», «код»)."""
    root = Path(__file__).resolve().parents[2] / "src" / "analyst" / "local"
    allowed = {"_CODE_NAME", "_TOTAL", "_BOOL_T", "_BOOL_F", "_MARKERS", "_RU"}
    for rel in ("worker/readers.py", "files.py"):
        tree = ast.parse((root / rel).read_text(encoding="utf8"))
        skip: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in allowed for t in node.targets):
                skip.update(id(n) for n in ast.walk(node))
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)) and node.body and isinstance(node.body[0], ast.Expr) \
                    and isinstance(node.body[0].value, ast.Constant):
                skip.add(id(node.body[0].value))  # docstring
        bad = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip
               and any("А" <= ch <= "я" or ch in "Ёё" for ch in n.value)]
        assert not bad, (rel, bad[:5])


def _norm(v):
    return "None" if v is None else str(v)


def test_loaded_in_the_inspect_equals_what_import_loads_for_every_variant_of_every_question(tmp_path, data_dir):
    """Просмотр показывает, что загрузится: первые строки loaded без null совпадают со строками загруженной таблицы (тем же кодом, не отдельным разбором)."""
    async def go(ex, fs):
        seen_loaded = {}
        for name, qid, variants, extra, path, required in cases(tmp_path):
            for v in variants:
                ans = {qid: v, **extra}
                if name == "header_rows" and v == "1":
                    ans["type_errors"] = "text"
                i2 = await fs.inspect(path, answers=ans)
                assert len(i2["loaded"]) == len(i2["preview"]) == len(i2["previewAt"]), (name, v)
                await fs.import_file(spec(i2, f"ld_{name}_{v}", ans))
                desc, rows = await table(ex, f"ld_{name}_{v}")
                cols = [c["name"] for c in i2["columns"]]
                got = [{cols[j]: _norm(cell) for j, cell in enumerate(row)} for row in i2["loaded"] if row is not None]
                want = [{k: val for k, val in dict(r).items()} for r in rows]
                k = min(len(got), len(want))
                assert k > 0, (name, v)
                for g, w_ in zip(got[:k], want[:k], strict=True):
                    assert {c: g[c] for c in w_} == w_, (name, v, g, w_)
                seen_loaded[(name, v)] = i2["loaded"]
            # разные варианты видны в просмотре по-разному (иначе человек выбирает вслепую)
            vs = [repr(seen_loaded[(name, v)]) + repr([(c["name"], c["type"]) for c in (await fs.inspect(path, answers={qid: v, **extra}))["columns"]]) for v in variants]
            assert len(set(vs)) == len(variants), f"{name}: просмотр не различает варианты"

    run(go, tmp_path, data_dir)


def test_loaded_shows_dates_numbers_nulls_and_waits_with_the_raw_text(tmp_path, data_dir):
    d = w(tmp_path, "d.csv", "id;d\n1;05/03/2024\n2;07/04/2024\n")
    t = w(tmp_path, "t.csv", "Регион;Сумма\nА;10\nИтого;10\n")
    p = w(tmp_path, "p.csv", "id;share\n1;12%\n2;7,5%\n")

    async def go(ex, fs):
        i = await fs.inspect(d)  # порядок дат не выбран: ячейки как написаны
        assert i["loaded"][0] == [1, "05/03/2024"] or i["loaded"][0] == ["1", "05/03/2024"] or i["loaded"][0][1] == "05/03/2024"
        assert (await fs.inspect(d, answers={"date_order:d": "dmy"}))["loaded"][0][1] == "2024-03-05"
        assert (await fs.inspect(d, answers={"date_order:d": "mdy"}))["loaded"][0][1] == "2024-05-03"
        ti = await fs.inspect(t)
        assert ti["loaded"][1][0] == "Итого"  # ответа нет: строка как написана
        assert (await fs.inspect(t, answers={"totals": "drop"}))["loaded"][1] is None
        assert (await fs.inspect(t, answers={"totals": "keep"}))["loaded"][1] is not None
        assert (await fs.inspect(p, answers={"percent:share": "fraction"}))["loaded"][0][1].rstrip("0") == "0.12"
        assert (await fs.inspect(p, answers={"percent:share": "number"}))["loaded"][1][1] in ("7.5", 7.5)

    run(go, tmp_path, data_dir)


def test_problem_rows_far_in_the_file_are_added_to_the_preview(tmp_path, data_dir):
    body = "\n".join(f"Регион {i};{i}" for i in range(1, 80))
    f = w(tmp_path, "long.csv", "Регион;Сумма\n" + body + "\nИтого;3081\n")
    g = w(tmp_path, "long2.csv", "id;город;v\n" + "\n".join(f"{i};Город {i};{i}" for i in range(1, 60)) + "\n60;Город 60\n61;Город 61;61\n")

    async def go(ex, fs):
        i = await fs.inspect(f)
        assert len(i["preview"]) == 21 and i["preview"][-1][0] == "Итого" and i["previewAt"][-1] == 80  # строка из вопроса видна человеку
        assert i["loaded"][-1][0] == "Итого"
        i2 = await fs.inspect(f, answers={"totals": "drop"})
        assert i2["loaded"][-1] is None and i2["preview"][-1][0] == "Итого"
        j = await fs.inspect(g)
        assert any(r and r[1] == "Город 60" for r in j["preview"]) and j["previewAt"][-1] == 60
        k = await fs.inspect(g, answers={"short_rows": "skip"})
        assert k["loaded"][k["previewAt"].index(60)] is None

    run(go, tmp_path, data_dir)


def test_number_with_unit_is_a_required_question_and_units_stay_in_their_own_column(tmp_path, data_dir):
    cur = w(tmp_path, "cur.csv", "id;amount\n1;₸1500\n2;$20\n3;20 €\n4;300 kzt\n5;12 USD\n")
    kg = w(tmp_path, "kg.csv", "id;weight\n1;5 кг\n2;300 г\n3;2 кг\n")
    one = w(tmp_path, "one.csv", "id;price\n1;100 KZT\n2;250 KZT\n3;75 KZT\n")
    bad = w(tmp_path, "bad.csv", "id;amount\n1;1500 KZT\n2;20 USD\n3;много\n4;300 KZT\n5;7 KZT\n")

    async def go(ex, fs):
        i = await fs.inspect(cur)
        q = next(x for x in i["issues"] if x["id"] == "number_unit:amount")
        assert q["required"] and q["reinspect"] and {c["id"] for c in q["choices"]} == {"split", "text"}
        assert "KZT: 2" in q["message"] and "USD: 1" in q["message"] and "$: 1" in q["message"] and "EUR: 1" in q["message"]  # ₸ € к кодам, «$» остаётся знаком, число ячеек по каждой
        assert {c["name"]: c["type"] for c in i["columns"]}["amount"] == "text"
        with pytest.raises(NeedsAnswer) as e:
            await fs.import_file(spec(i, "c0"))
        assert e.value.detail == "number_unit:amount"
        sg = next(x for x in i["issues"] if x["id"] == "unit_sign:amount")
        assert sg["required"] and {c["id"] for c in sg["choices"]} == {"keep", "iso"}  # в колонке и «$», и «USD»: одно ли это, спрашиваем обязательно
        a = {"number_unit:amount": "split", "unit_sign:amount": "keep"}
        s2 = await fs.inspect(cur, answers=a)
        assert [(c["name"], c["type"]) for c in s2["columns"]] == [("id", "integer"), ("amount", "integer"), ("amount_currency", "text")]
        assert s2["loaded"][0][1:] == [1500, "KZT"] and s2["loaded"][1][1:] == [20, "$"] and s2["loaded"][2][1:] == [20, "EUR"] and s2["loaded"][3][1:] == [300, "KZT"]
        assert next(x for x in s2["issues"] if x["id"] == "number_unit:amount")["required"] is False  # отвеченный вопрос остаётся
        await fs.import_file(spec(s2, "cur", a))
        r = await ex.run(Query("select amount_currency c, sum(amount) s from cur group by 1 order by 1", "local", Author.USER), Limits())
        assert [(x["c"], int(x["s"])) for x in await ex.read(r.ref)] == [("$", 20), ("EUR", 20), ("KZT", 1800), ("USD", 12)]  # валюты и знак не слиты в одну сумму
        # единицы вроде кг и г: число и единица, а не склейка килограммов с граммами
        k = await fs.inspect(kg, answers=a | {"number_unit:weight": "split"})
        assert [(c["name"], c["type"]) for c in k["columns"]][1:] == [("weight", "integer"), ("weight_unit", "text")] and k["loaded"][1][1:] == [300, "г"]
        # одна единица на всю колонку: вопрос есть, единица видна в подписи варианта
        o = await fs.inspect(one)
        qo = next(x for x in o["issues"] if x["code"] == "number_unit")
        assert qo["required"] and "KZT" in next(c for c in qo["choices"] if c["id"] == "split")["label"]
        ot = await fs.inspect(one, answers={"number_unit:price": "text"})
        assert [c["type"] for c in ot["columns"]] == ["integer", "text"] and not [x for x in ot["issues"] if x["required"]]
        # неразобранные ячейки: число в вопросе, их судьба решается вопросом о значениях, а не молча
        b = await fs.inspect(bad)
        qb = next(x for x in b["issues"] if x["code"] == "number_unit")
        assert "Не разобрано ячеек: 1" in qb["message"] and "много" in qb["message"]
        b2 = await fs.inspect(bad, answers={"number_unit:amount": "split"})
        assert any(x["code"] == "type_errors" and x["required"] for x in b2["issues"])
        with pytest.raises(NeedsAnswer) as e2:
            await fs.import_file(spec(b2, "bd", {"number_unit:amount": "split"}))
        assert e2.value.detail == "type_errors:amount"
        done = await fs.import_file(spec(b2, "bd", {"number_unit:amount": "split", "type_errors:amount": "skip"}))
        assert done.rows == 4 and done.errors == 1

    run(go, tmp_path, data_dir)


def test_unit_signs_are_not_guessed_and_markers_and_brackets_in_unit_columns_follow_the_numeric_rules(tmp_path, data_dir):
    dollars = w(tmp_path, "usd.csv", "id;a\n1;$20\n2;$30\n")
    marks = w(tmp_path, "w.csv", "id;w\n1;5 кг\n2;300 г\n3;-\n4;н/д\n5;1,5 кг\n")
    brackets = w(tmp_path, "br.csv", "id;a\n1;-5 USD\n2;(7) USD\n3;USD 8\n4;12 USD\n5;(3 USD)\n")

    async def go(ex, fs):
        # «$» без подтверждения остаётся знаком; к USD только по выбору, вопрос не обязательный
        a = {"number_unit:a": "split"}
        d = await fs.inspect(dollars, answers=a)
        q = next(x for x in d["issues"] if x["id"] == "unit_sign:a")
        assert q["required"] is False and d["loaded"][0][2] == "$" and d["columns"][2]["name"] == "a_currency"
        assert (await fs.inspect(dollars, answers=a | {"unit_sign:a": "iso"}))["loaded"][0][2] == "USD"
        # знаки ₸ € ₽ однозначны: приводятся к коду без вопроса
        sure = await fs.inspect(w(tmp_path, "sure.csv", "id;a\n1;₸100\n2;50 €\n3;7 ₽\n"), answers=a)
        assert [r[2] for r in sure["loaded"]] == ["KZT", "EUR", "RUB"] and not [x for x in sure["issues"] if x["code"] == "unit_sign"]
        # прочерк и «н/д»: пустые по тем же правилам, что в числовой колонке: вопрос empty_mark, строка сохраняется, единица пустая
        m = await fs.inspect(marks, answers={"number_unit:w": "split"})
        assert {"number_unit:w", "empty_mark:w"} <= {x["id"] for x in m["issues"]} and "type_errors:w" not in {x["id"] for x in m["issues"]}  # сначала ответ, сохраняющий строки
        em = next(x for x in m["issues"] if x["id"] == "empty_mark:w")
        assert em["required"] is True and "empty" in {c["id"] for c in em["choices"]}
        ans = {"number_unit:w": "split", "empty_mark:w": "empty"}
        m2 = await fs.inspect(marks, answers=ans)
        assert not [x for x in m2["issues"] if x["required"]] and not any(x["code"] == "type_errors" for x in m2["issues"])
        assert m2["loaded"][2][1:] == [None, None] and m2["loaded"][3][1:] == [None, None] and m2["loaded"][4][1:] == ["1.5", "кг"]
        r = await fs.import_file(spec(m2, "wmarks", ans))
        assert r.rows == 5 and r.errors == 0
        got = await ex.run(Query("select w, w_unit from wmarks order by id", "local", Author.USER), Limits())
        assert [(str(x["w"]), x["w_unit"]) for x in await ex.read(got.ref)] == [("5.0", "кг"), ("300.0", "г"), ("None", None), ("None", None), ("1.5", "кг")]
        # скобки как минус и код перед числом: «(7) USD», «USD 8», «(3 USD)» разбираются; скобки читаются по ответу paren_neg
        b = await fs.inspect(brackets, answers={"number_unit:a": "split"})
        pq = next(x for x in b["issues"] if x["id"] == "paren_neg:a")
        assert pq["required"] is True and {c["id"] for c in pq["choices"]} == {"negative", "text"} and not any(x["code"] == "type_errors" for x in b["issues"])
        ans_b = {"number_unit:a": "split", "paren_neg:a": "negative"}
        b2 = await fs.inspect(brackets, answers=ans_b)
        assert [r[1:] for r in b2["loaded"]] == [[-5, "USD"], [-7, "USD"], [8, "USD"], [12, "USD"], [-3, "USD"]]
        assert not [x for x in b2["issues"] if x["required"]]

    run(go, tmp_path, data_dir)


def test_two_date_forms_are_offered_together_and_an_ambiguous_one_is_asked_first(tmp_path, data_dir):
    plain = w(tmp_path, "pl.csv", "id;d\n1;2024-03-05\n2;05.03.2024\n3;2024-04-01\n4;20.04.2024\n5;31.12.2023\n")
    amb = w(tmp_path, "am.csv", "id;d\n1;2024-03-05\n2;05/03/2024\n3;07/04/2024\n4;2024-04-01\n")
    mixed = w(tmp_path, "mx.csv", "id;d\n1;13/02/2024\n2;02/14/2024\n3;2024-03-01\n4;2024-03-02\n")

    async def go(ex, fs):
        i = await fs.inspect(plain)
        q = next(x for x in i["issues"] if x["id"] == "date_forms:d")
        assert q["required"] is True and "«2024-03-05» — 2" in q["message"] and "«05.03.2024» — 3" in q["message"]  # примеры и число строк по каждой записи
        assert i["columns"][1]["type"] == "text"
        b = await fs.inspect(plain, answers={"date_forms:d": "both"})
        assert [r[1] for r in b["loaded"]] == ["2024-03-05", "2024-03-05", "2024-04-01", "2024-04-20", "2023-12-31"] and b["columns"][1]["type"] == "date"
        await fs.import_file(spec(b, "df", {"date_forms:d": "both"}))
        r = await ex.run(Query("select d from df order by id", "local", Author.USER), Limits())
        assert [str(x["d"]) for x in await ex.read(r.ref)] == ["2024-03-05", "2024-03-05", "2024-04-01", "2024-04-20", "2023-12-31"]
        # одна из форм двусмысленна (05/03/2024 и 07/04/2024 читаются и так и так): сначала вопрос о порядке
        a = await fs.inspect(amb)
        assert next(x for x in a["issues"] if x["id"] == "date_order:d")["required"] and not any(x["code"] == "date_forms" for x in a["issues"])
        a2 = await fs.inspect(amb, answers={"date_order:d": "dmy"})
        assert any(x["id"] == "date_forms:d" for x in a2["issues"])
        a3 = await fs.inspect(amb, answers={"date_order:d": "mdy", "date_forms:d": "both"})
        assert a3["loaded"][1][1] == "2024-05-03" and a3["loaded"][3][1] == "2024-04-01"
        # порядок перемешан в самих значениях (13/02 и 02/14): колонка остаётся текстом с пояснением
        m = await fs.inspect(mixed)
        assert any(x["code"] == "date_mixed" for x in m["issues"]) and m["columns"][1]["type"] == "text"

    run(go, tmp_path, data_dir)


def test_rare_special_values_do_not_silently_turn_a_numeric_column_into_text(tmp_path, data_dir):
    rows = "\n".join(f"{i};{i * 10}" for i in range(1, 9))
    f = w(tmp_path, "rare.csv", "id;v\n" + rows + "\n9;~5\n10;n/c\n11;oops\n")  # 8 чисел из 11: не 98%, но в основном числа

    async def go(ex, fs):
        i = await fs.inspect(f)
        assert {c["name"]: c["type"] for c in i["columns"]}["v"] == "integer"
        q = next(x for x in i["issues"] if x["id"] == "type_errors:v")
        assert q["required"] and "3" in str(q["message"])
        with pytest.raises(NeedsAnswer):
            await fs.import_file(spec(i, "rare"))
        t = await fs.inspect(f, answers={"type_errors:v": "text"})
        assert {c["name"]: c["type"] for c in t["columns"]}["v"] == "text"  # человек решил: текст
        r = await fs.import_file(spec(i, "rare", {"type_errors:v": "skip"}))
        assert r.rows == 8 and r.errors == 3

    run(go, tmp_path, data_dir)


def test_answers_to_several_questions_in_one_table_do_not_cancel_each_other(tmp_path, data_dir):
    f = w(tmp_path, "multi.csv", "id;d;amount;share;note\n1;05/03/2024;\"1,101\";12%;a\n2;07/04/2024;\"2,102\";7,5%;b\n3;08/09/2024;\"3,103\";-;c\nИтого;;;;\n")

    async def go(ex, fs):
        steps = [("date_order:d", "dmy"), ("number_sep:amount", "thousands"), ("percent:share", "number"), ("empty_mark:share", "empty"), ("totals", "drop")]
        answers: dict[str, str] = {}
        prev_required = None
        for qid, val in steps:
            i = await fs.inspect(f, answers=answers)
            ids = {x["id"] for x in i["issues"]}
            assert qid in ids, (qid, sorted(ids))  # следующий вопрос на месте
            for done_id in answers:
                assert done_id in ids and next(x for x in i["issues"] if x["id"] == done_id)["required"] is False, done_id  # ранее данные ответы не потерялись
            answers[qid] = val
        final = await fs.inspect(f, answers=answers)
        assert not [x for x in final["issues"] if x["required"]], [x["id"] for x in final["issues"] if x["required"]]
        types = {c["name"]: c["type"] for c in final["columns"]}
        assert types["d"] == "date" and types["amount"] == "integer" and types["share"] in ("decimal", "integer")
        assert final["loaded"][0][1:4] == ["2024-03-05", 1101, "12.0"] or final["loaded"][0][1:3] == ["2024-03-05", 1101]
        assert final["loaded"][3] is None  # «Итого» не загрузится
        r = await fs.import_file(spec(final, "multi", answers))
        assert r.rows == 3 and r.errors == 0

    run(go, tmp_path, data_dir)


_EXPLAINING = {"empty_mark", "paren_neg", "percent", "number_unit", "unit_sign", "number_sep", "date_order", "date_forms"}


def _order_ok(insp, where):
    """Пока есть неотвеченный вопрос, который объясняет значения колонки и сохраняет строки, вопрос о потере строк (type_errors) этой колонки не показывается."""
    for x in insp["issues"]:
        if x["code"] == "type_errors":
            open_expl = [y["id"] for y in insp["issues"] if y.get("column") == x.get("column") and y["code"] in _EXPLAINING and y["required"]]
            assert not open_expl, (where, x["id"], open_expl)


def test_row_loss_is_never_offered_while_a_row_saving_answer_is_open_and_explained_columns_end_up_typed(tmp_path, data_dir):
    plain = "id;v\n" + "\n".join(f"{i};{i * 3}" for i in range(1, 41)) + "\n41;-\n42;n/a\n"
    files = [
        # (файл, колонки, которые после ответов обязаны быть не текстом)
        (w(tmp_path, "g1.csv", "id;w\n1;5 кг\n2;300 г\n3;-\n4;н/д\n5;1,5 кг\n"), {"id", "w"}),
        (w(tmp_path, "g2.csv", "id;a\n1;-5 USD\n2;(7) USD\n3;USD 8\n4;12 USD\n5;(3 USD)\n"), {"id", "a"}),
        (w(tmp_path, "g3.csv", plain), {"id", "v"}),
        (w(tmp_path, "g4.csv", "id;share\n1;12%\n2;7,5%\n3;3%\n"), {"id", "share"}),
        (w(tmp_path, "g5.csv", "id;d\n1;2024-03-05\n2;05/03/2024\n3;07/04/2024\n4;2024-04-01\n"), {"id", "d"}),
        (w(tmp_path, "g6.csv", "id;v\n1;(5)\n2;10\n3;(7,5)\n4;20\n"), {"id", "v"}),
        (w(tmp_path, "g7.csv", 'id;a;b;note\n1;"1,101";-;x\n2;"2,102";12%;y\n3;"3,103";(4);z\n'), {"id", "a"}),
    ]

    async def go(ex, fs):
        for k, (path, typed) in enumerate(files):
            answers: dict[str, str] = {}
            for step in range(12):
                insp = await fs.inspect(path, answers=answers)
                _order_ok(insp, (path, answers))
                req = [x for x in insp["issues"] if x["required"]]
                if not req:
                    break
                q = req[0]
                assert q["code"] != "type_errors", (path, q["id"], "потеря строк предложена там, где значения объясняет ответ")
                answers[q["id"]] = next(c["id"] for c in q["choices"] if c["id"] != "text")  # сохраняющий строки ответ, не «текст»
            else:
                raise AssertionError(f"вопросы не кончаются: {path} {answers}")
            types = {c["name"]: c["type"] for c in insp["columns"]}
            assert all(types[c] != "text" for c in typed), (path, types, answers)  # всё объяснено, человек текст не выбирал: не текст
            r = await fs.import_file(spec(insp, f"g{k}", answers))
            assert r.errors == 0 and r.rows > 0, (path, r.rows, r.errors)

    run(go, tmp_path, data_dir)
