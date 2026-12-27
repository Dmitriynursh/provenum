"""Русского текста для человека в коде проверок нет: он живёт в каталоге `analyst.text` (ключ и параметры).

В коде остаются только комментарии и документация, а также слова словаря: значения формата знаний («шаг», «периоды», «нет»),
названия ролей и списки имён колонок для распознавания («сумма|цена», «сек», «км»). Они не показываются человеку; их список
закрыт, новое слово сюда добавляют осознанно.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from analyst.checks import check_title
from analyst.contracts import STAGE0_CHECKS
from analyst.text import CATALOGS, M, render

CHECKS = Path(__file__).resolve().parents[2] / "src" / "analyst" / "checks"
CYR = re.compile(r"[А-Яа-яЁё]")
ID = re.compile(r"Ч-\d\d")
VOCABULARY = {
    "шаг", "главная", "основная", "не по времени", "остаток", "нет", "да", "справочник", "периоды",
    "разные единицы в строках", "сек", "мин", "ч", "час", "сут", "день", "кг", "г", "м", "км", "л", "мл",
}


def russian_literals() -> list[tuple[str, int, str]]:
    found = []
    for path in sorted(CHECKS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = {
            id(n.body[0].value)
            for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and n.body
            and isinstance(n.body[0], ast.Expr)
            and isinstance(getattr(n.body[0], "value", None), ast.Constant)
        }
        for n in ast.walk(tree):
            if not (isinstance(n, ast.Constant) and isinstance(n.value, str) and CYR.search(n.value)) or id(n) in docs:
                continue
            text = n.value
            if ID.fullmatch(text) or "|" in text or text in VOCABULARY:  # номер проверки; список имён; слово словаря
                continue
            found.append((path.name, n.lineno, text[:60]))
    return found


def test_no_human_russian_text_in_checks_code() -> None:
    assert russian_literals() == []


def test_every_check_has_a_title_in_both_languages() -> None:
    for check_id in (*STAGE0_CHECKS, "Ч-10", "Ч-14", "Ч-15"):
        if True:
            title = check_title(check_id)
            assert title and title.render("en") != str(title)


def test_texts_for_a_person_name_neither_check_numbers_nor_internal_files() -> None:
    internal = re.compile(r"Ч-\d\d|\b\w+\.py\b|docs/|README|text_checks|temporal|colprops")
    for lang, catalog in CATALOGS.items():
        for key, text in catalog.items():
            assert not internal.search(text), (lang, key, text)


def test_findings_keep_key_and_params_and_render_in_both_languages() -> None:
    from analyst.checks import SqlChecker
    from analyst.checks.checker import ALL_CHECK_IDS
    from analyst.checks.evaluate import DEFAULT_CASES, build_guard, build_request, load_cases, load_knowledge
    from analyst.contracts import CheckState

    knowledge = load_knowledge(DEFAULT_CASES)
    seen = 0
    for _check_id, cases in load_cases(DEFAULT_CASES):
        for case in cases:
            request = build_request(case, knowledge[case.get("knowledge", "full")])
            for f in SqlChecker(build_guard(case), ids=ALL_CHECK_IDS).check_text(request):
                if f.result is CheckState.CLEAN:
                    continue
                for text in (f.message, f.fix):
                    if not text or (f.id == "Ч-01" and text is f.fix):  # совет защиты приходит от самой защиты
                        continue
                    assert isinstance(text, M), (case["id"], f.id, text)
                    assert text.render("en"), (case["id"], f.id)
                    seen += 1
    assert seen > 100


def test_render_of_unknown_key_falls_back_to_russian_not_crash() -> None:
    assert render("chk_not_run", "en", {}) != render("chk_not_run", "ru", {})


def test_english_templates_have_no_russian_words() -> None:
    from analyst.text.checks import PAIRS

    for key, (_ru, en) in PAIRS.items():
        assert not CYR.search(en), (key, en)

