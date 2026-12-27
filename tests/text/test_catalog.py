"""Каталог текстов: оба языка, одинаковые параметры, формы числа."""

from __future__ import annotations

import re

from analyst.text import CATALOGS, M, from_json, pct, plural_index, render
from analyst.text.en import CATALOG as EN
from analyst.text.ru import CATALOG as RU

_PH = re.compile(r"\{(\w+)(?::[^}]*)?\}")


def test_every_key_has_both_languages_with_the_same_parameters() -> None:
    assert set(RU) == set(EN)
    for k in RU:
        assert set(_PH.findall(RU[k])) == set(_PH.findall(EN[k])), k


def test_plural_forms_ru_and_en() -> None:
    f = "строка|строки|строк"
    from analyst.text import plural

    assert [plural("ru", n, f) for n in (1, 2, 5, 11, 21, 24, 112)] == [
        "1 строка", "2 строки", "5 строк", "11 строк", "21 строка", "24 строки", "112 строк"
    ]
    assert plural("en", 1, "row|rows") == "1 row" and plural("en", 2, "row|rows") == "2 rows"
    assert plural_index("ru", 2.5) == 1


def test_numbers_and_percentages_have_no_extra_zeros() -> None:
    assert pct("ru", 100.0) == "100" and pct("ru", 99.97) == "99" and pct("ru", 12.0) == "12"
    assert pct("ru", 7.2) == "7,2" and pct("en", 7.2) == "7.2" and pct("ru", 0.04) == "0,1"
    assert render("aff_versioned", "ru", {"ctab": "a", "ptab": "b", "pcol": "c", "v": 24}).endswith("24 раза")
    assert render("aff_versioned", "ru", {"ctab": "a", "ptab": "b", "pcol": "c", "v": 21}).endswith("21 раз")
    assert "2,5" in render("q_versioned", "ru", {"ctab": "a", "ptab": "b", "pcol": "c", "v": 2.5, "dated": "d"})
    assert "2.5" in render("q_versioned", "en", {"ctab": "a", "ptab": "b", "pcol": "c", "v": 2.5, "dated": "d"})


def test_message_keeps_key_and_params_and_nested_messages_follow_the_language() -> None:
    m = M("why_date", head=M("why_date_full", main="order_date"), gaps=M("why_date_gaps", list=[M("why_date_gap", col="ship_date", p=12)]))
    assert str(m) == m.render("ru") and "заполнена во всех строках" in m and "пусто в 12% строк" in m
    en = from_json(m.to_json(), "en")
    assert "filled in every row" in en and "empty in 12% of rows" in en
    assert from_json("готовая строка", "en") == "готовая строка"  # старые знания читаются как есть


def test_all_catalog_templates_render_in_every_language() -> None:
    for lang, cat in CATALOGS.items():
        for k, tpl in cat.items():
            params = {n: 3 for n in _PH.findall(tpl)}
            out = render(k, lang, params)
            assert out and "{" not in out, (lang, k)
