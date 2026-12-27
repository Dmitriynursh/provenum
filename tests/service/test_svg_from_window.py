"""Графики, которые рисует окно, обязаны проходить проверку службы: иначе в файле молча остаётся таблица.

Образцы пишет тест окна (app/src/lib/exportChart.test.ts): меняется отрисовка — меняются образцы, и этот тест проверяет их заново.
"""

from pathlib import Path

import pytest

from analyst.service import svgsafe

CHARTS = sorted((Path(__file__).parent / "window_charts").glob("*.svg"))


def test_there_are_samples_of_every_kind():
    assert {p.stem for p in CHARTS} == {"line", "stacked", "area", "pie", "scatter", "bar"}


@pytest.mark.parametrize("path", CHARTS, ids=lambda p: p.stem)
def test_window_chart_is_accepted(path):
    out = svgsafe.sanitize(path.read_text(encoding="utf-8"))
    assert out.startswith("<svg") and "месяц" not in out[:200]


@pytest.mark.parametrize("body", [
    "<rect style=\"fill:image-set('http://x' 1x)\"/>", '<rect fill="paint(x)"/>', "<g>" * 50000 + "</g>" * 50000, '<rect fill="//x/y"/>',
])
def test_rejected(body):
    with pytest.raises(svgsafe.Rejected):
        svgsafe.sanitize(f'<svg xmlns="http://www.w3.org/2000/svg">{body}</svg>')
