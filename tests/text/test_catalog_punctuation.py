"""Подстановка параметров не оставляет в текстах «..», «. .», «,.», пустых кавычек и скобок ни на одном языке."""

from __future__ import annotations

import itertools
import re

import pytest

from analyst.text import CATALOGS, M, render, tidy

BAD = re.compile(r"(?<![.…])\.[ ]*\.(?![.…])|,\s*[.;:!?]|«\s*»|“\s*”|(?:(?<=\s)|^)\(\s*\)|(?:(?<=\s)|^)\[\s*\]|\s[,.;:!?]|\(\s|\s\)")
PLACEHOLDER = re.compile(r"\{(\w+)(?::[^}]*)?\}")
# настоящие виды значений: имя, число, предложение с точкой на конце (подсказка из другой фразы), пустая строка, перечень
VALUES = ("played_on", 12, "Совет: проверьте отбор.", "Hint: check the filter.", "", "a, b")


def test_tidy_fixes_the_known_artifacts_and_keeps_numbers_and_ellipsis():
    assert tidy("считается по played_on..") == "считается по played_on."
    assert tidy("a . . b") == "a. b" and tidy("x ,.") == "x." and tidy("пусто «» и () тут") == "пусто и тут"
    assert tidy("Вот... ещё 1.5 и 2.5") == "Вот... ещё 1.5 и 2.5" and tidy("конец…") == "конец…"


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_no_catalog_text_renders_with_doubled_or_dangling_punctuation(lang):
    broken = []
    for key, tpl in CATALOGS[lang].items():
        if not isinstance(tpl, str):
            continue
        names = sorted(set(PLACEHOLDER.findall(tpl)))
        if len(names) > 4:
            names = names[:4]
        for combo in itertools.islice(itertools.product(VALUES, repeat=len(names)), 80):
            params = {n: v for n, v in zip(names, combo, strict=True)}
            for n in set(PLACEHOLDER.findall(tpl)) - set(params):
                params[n] = "x"
            try:
                text = render(key, lang, params)
            except Exception:  # noqa: BLE001
                continue  # значение не того вида для формата (число, склонение): такое сочетание в программе не встречается
            if BAD.search(text.replace("...", "…")):
                broken.append((key, params, text[:160]))
                break
    assert not broken, broken[:5]
