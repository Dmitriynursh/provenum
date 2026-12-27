"""0.4.0, пункт 8: выгрузка HTML и Excel — текстовые плитки, фильтры и период в шапке, сравнение, сводная, причина «фильтр не действует»."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from dash_support import add_steps, pg_project, refresh, tile
from openpyxl import load_workbook
from pg_support import direct_rows
from svc_client import Service

PERIOD = {"name": "period", "type": "date_range", "value": {"start": "2025-03-01", "end": "2025-04-01"}}
SQLS = [
    {"title": "Число", "sql": "SELECT count(*) AS n FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}}", "chart": {"type": "number", "y": ["n"], "look": {"goal": {"value": "900", "label": "План"}}}},
    {"title": "Сводная", "sql": "SELECT status, date_trunc('month', order_date)::date AS m, sum(total_amount) AS s FROM public.orders WHERE order_date >= {{period.start}} AND order_date < {{period.end}} GROUP BY 1, 2 ORDER BY 1, 2",
     "chart": {"type": "pivot", "rows": ["status"], "cols": ["m"], "y": ["s"]}},
    {"title": "Без таблицы", "sql": "SELECT count(*) AS n FROM public.products"},
]


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("exp")
    svc = Service(tmp)
    proj = pg_project(svc, tmp)
    a, steps = add_steps(svc, proj, "Выгрузка", SQLS, [PERIOD])
    d = svc.op("dashboard.create", {"project": proj["path"], "title": "Отчёт"})
    tiles = [tile(1, steps[0], a["id"], compare={"with": "previous"}), tile(2, steps[1], a["id"]), tile(3, steps[2], a["id"]),
             {"id": "h", "kind": "title", "stepId": "", "analysisId": "", "title": "H", "text": "Раздел продаж", "at": {"x": 0, "y": -0, "w": 12, "h": 1}, "params": {}, "ignores": []},
             {"id": "tx", "kind": "text", "stepId": "", "analysisId": "", "title": "T", "text": "Это **важно**.\n\nВторой абзац =HYPERLINK(\"x\") <b>", "at": {"x": 0, "y": 9, "w": 12, "h": 1}, "params": {}, "ignores": []}]
    flt = [{"id": "f", "label": "Статус", "targets": [{"source": "база", "table": "public.orders", "column": "status"}], "values": ["shipped"]}]
    svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "params": [PERIOD], "filters": flt, "tiles": tiles})
    view = refresh(svc, proj, d["id"])
    yield svc, proj, d["id"], view, tmp
    svc.close()


def test_html_has_text_filters_period_comparison_pivot_goal_and_the_reason(env):
    svc, proj, did, view, tmp = env
    path = tmp / "r.html"
    svc.op("export.create", {"project": proj["path"], "what": {"dashboard": did}, "format": "html", "path": str(path), "includeHidden": False})
    text = path.read_text(encoding="utf-8")
    assert "Раздел продаж" in text and "<b>важно</b>" in text and "&lt;b&gt;" in text and "<b>x" not in text  # текст человека экранируется
    assert "Статус: shipped" in text  # фильтр в шапке
    assert "01.03.2025" in text and "31.03.2025" in text  # период в шапке: конец не входит, показан последний день
    cur = direct_rows("select count(*) from public.orders where order_date >= '2025-03-01' and order_date < '2025-04-01' and status = 'shipped'")[0][0]
    base = direct_rows("select count(*) from public.orders where order_date >= '2025-02-01' and order_date < '2025-03-01' and status = 'shipped'")[0][0]
    assert "к февралю 2025" in text and f"{base:,}".replace(",", " ") in text.replace("\xa0", " ")  # сравнение рядом с числом, с фильтром
    assert "Цель: 900 План" in text
    assert "Фильтр «Статус» не действует" in text and "не читает эту таблицу" in text  # причина
    assert "class=\"pivot\"" in text and "Итого" in text  # сводная с итогами
    assert text.index("Число") < text.index("Второй абзац")  # порядок как на экране, сверху вниз
    assert "Период: с 01.03.2025" in text
    assert cur > 0


def test_excel_has_filters_comparison_pivot_with_totals_and_texts_safely(env):
    svc, proj, did, view, tmp = env
    path = tmp / "r.xlsx"
    svc.op("export.create", {"project": proj["path"], "what": {"dashboard": did}, "format": "xlsx", "path": str(path), "includeHidden": False})
    wb = load_workbook(path)
    src = wb["Откуда числа"]
    head = [c.value for c in src[1]]
    assert head[-3:] == ["Фильтры дашборда", "Фильтр не действует", "Сравнение"]
    rows = {r[1].value: r for r in src.iter_rows(min_row=2)}
    assert rows["Число"][-3].value == "Статус: shipped" and "к февралю 2025" in rows["Число"][-1].value
    assert "Статус: " in rows["Без таблицы"][-2].value and "не читает эту таблицу" in rows["Без таблицы"][-2].value
    piv = wb["Сводная (сводная)"] if "Сводная (сводная)" in wb.sheetnames else next(wb[n] for n in wb.sheetnames if "сводная" in n.lower() and n != "Сводная")
    first = [c.value for c in piv[1]]
    assert first[-1] == "Итого"
    grand = piv.cell(row=piv.max_row, column=piv.max_column).value
    exp = direct_rows("select sum(total_amount) from public.orders where order_date >= '2025-03-01' and order_date < '2025-04-01' and status = 'shipped'")[0][0]
    assert float(grand) == pytest.approx(float(exp))
    texts = wb["Тексты"]
    cells = [c.value for r in texts.iter_rows() for c in r]
    assert "Раздел продаж" in cells
    formula = next(c for r in texts.iter_rows() for c in r if isinstance(c.value, str) and "HYPERLINK" in c.value)
    assert formula.data_type == "s" and not str(formula.value).startswith("=")  # формулой не становится


def test_old_dashboard_export_keeps_its_old_shape(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        a, steps = add_steps(svc, proj, "Старый", [{"title": "Всего", "sql": "SELECT count(*) AS n FROM public.orders"}])
        d = svc.op("dashboard.create", {"project": proj["path"], "title": "Старый"})
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "tiles": [tile(1, steps[0], a["id"])]})
        refresh(svc, proj, d["id"])
        p = tmp_path / "o.xlsx"
        svc.op("export.create", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "xlsx", "path": str(p), "includeHidden": False})
        wb = load_workbook(p)
        assert len([c for c in wb["Откуда числа"][1]]) == 16 and "Тексты" not in wb.sheetnames
        h = tmp_path / "o.html"
        svc.op("export.create", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "html", "path": str(h), "includeHidden": False})
        assert "Фильтры:" not in h.read_text(encoding="utf-8")
    finally:
        svc.close()


def test_a_long_table_under_a_chart_is_folded_but_stays_in_the_file(tmp_path):
    svc = Service(tmp_path)
    try:
        proj = pg_project(svc, tmp_path)
        a, steps = add_steps(svc, proj, "Длинный", [{"title": "Дни", "sql": "SELECT order_date::date AS d, status, count(*) AS n FROM public.orders WHERE order_date < '2023-03-01' GROUP BY 1, 2 ORDER BY 1, 2", "chart": {"type": "bar", "x": "d", "y": ["n"]}}])
        d = svc.op("dashboard.create", {"project": proj["path"], "title": "Длинный"})
        svc.op("dashboard.save", {"project": proj["path"], "dashboard": d["id"], "tiles": [tile(1, steps[0], a["id"])]})
        view = refresh(svc, proj, d["id"])
        total = view["tiles"][0]["result"]["rows"]
        total = len(total) if isinstance(total, list) else total
        assert total > 20
        out = []
        for i, charts in enumerate(([], [{"id": "t1", "svg": "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 1 1\"></svg>"}])):
            h = tmp_path / f"{i}.html"
            svc.op("export.create", {"project": proj["path"], "what": {"dashboard": d["id"]}, "format": "html", "path": str(h), "includeHidden": False, "charts": charts})
            out.append(h.read_text(encoding="utf-8"))
        assert "class=\"rows\"" not in out[0] and f"Таблица: строк {total}" in out[1]  # без графика таблица открыта
        assert out[0].count("<td class=\"n\">") == out[1].count("<td class=\"n\">") == total  # строки те же; число вправо, дата и текст нет
    finally:
        svc.close()


def test_numbers_in_file_keep_every_digit():
    """На экране таблица показывает число целиком, в файле подсказки нет: 0,0043 не становится нулём, 0,125 не становится 0,12."""
    from decimal import Decimal

    from analyst.service import exports as ex

    def ru(v):
        return ex._fmt(v).replace("\u00a0", " ").replace("\u202f", " ")

    assert ru(Decimal("0.0043")) == "0,0043"
    assert ru(Decimal("0.125")) == "0,125"
    assert ru(-1234567.5) == "-1 234 567,5"
    assert ru(Decimal("17600.00")) == "17 600"
    assert ru(1e21).replace(" ", "") == "1" + "0" * 21
    assert ex._fmt(float("nan")) == "nan"
    assert ex.goal_text({"value": "60000"}).replace("\u00a0", " ") == "Цель: 60 000"


def _lum(h: str) -> float:
    h = h.lstrip("#")
    h = "".join(c * 2 for c in h) if len(h) == 3 else h
    v = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("style", ["signal", "night", "polosa"])
def test_report_colours_are_readable_in_every_style(style):
    """0.5.0: файл отчёта в стиле окна. Любой текст отчёта читается на своём фоне (не меньше 4,5)."""
    from analyst.service.exports import TEMPLATES

    css = (TEMPLATES / "report.css").read_text(encoding="utf-8")
    base = dict(re.findall(r"--(\w+): (#\w+)", re.search(r":root \{(.*?)\n?\}", css, re.S)[1]))
    own = re.search(rf":root\[data-style={style}\] \{{(.*?)\}}", css, re.S)
    c = base | (dict(re.findall(r"--(\w+): (#\w+)", own[1])) if own else {})
    for fg, bg in (("ink", "bg"), ("mut", "bg"), ("mut", "up"), ("ink", "up"), ("acc", "bg"), ("ok", "okbg"), ("warn", "warnbg"), ("bad", "badbg"), ("mut", "none")):
        a, b = sorted((_lum(c[fg]), _lum(c[bg])), reverse=True)
        assert (a + 0.05) / (b + 0.05) >= 4.5, (style, fg, bg)


def test_style_of_the_file_and_a_wrong_style(env):
    svc, proj, did, _view, tmp = env
    p = {"project": proj["path"], "what": {"dashboard": did}, "format": "html", "includeHidden": False}
    svc.op("export.create", {**p, "path": str(tmp / "n.html"), "style": "night"})
    assert 'data-style="night"' in (tmp / "n.html").read_text(encoding="utf-8")
    svc.op("export.create", {**p, "path": str(tmp / "d.html")})
    assert 'data-style="signal"' in (tmp / "d.html").read_text(encoding="utf-8")
    with pytest.raises(Exception):  # noqa: B017
        svc.op("export.create", {**p, "path": str(tmp / "x.html"), "style": "<b>"})
