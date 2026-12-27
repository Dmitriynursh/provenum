from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from analyst.contracts import AnswerValue, Passport, ValueRef
from bench.compare import match, near_miss, norm_text, reason_matches, value_equal
from bench.taskset import Expected, ExpItem
from datetime import UTC


def av(value, key=None) -> AnswerValue:
    p = Passport("r-1", "c", None, "s", datetime(2026, 1, 1, tzinfo=UTC), None, None, (), (), (), (), (), False)
    return AnswerValue(ValueRef("r-1", "c", key or {}), value, p)


def test_numbers_exact_for_integers_and_scale_based_for_decimals():
    assert value_equal(ExpItem(Decimal("29")), 29)
    assert value_equal(ExpItem(Decimal("29")), Decimal("29.0"))
    assert not value_equal(ExpItem(Decimal("29")), 29.4)
    money = ExpItem(Decimal("1774230127.84"))
    assert value_equal(money, Decimal("1774230127.84"))
    assert value_equal(money, Decimal("1774230127.844"))  # округление до копейки
    assert not value_equal(money, Decimal("1774230127.85"))
    assert not value_equal(money, Decimal("1800066013.22"))


def test_explicit_tolerance_and_non_numbers():
    assert value_equal(ExpItem(Decimal("41795.04"), tolerance=Decimal("0.01")), Decimal("41795.05"))
    assert not value_equal(ExpItem(Decimal("5")), True)  # bool не число
    assert not value_equal(ExpItem(Decimal("5")), "5")  # строка не число
    assert not value_equal(ExpItem(Decimal("5")), None)
    assert not value_equal(ExpItem(Decimal("5")), float("nan"))


def test_text_and_date_rules():
    assert value_equal(ExpItem("ТОО Алма"), " «тоо  алма» ")
    assert value_equal(ExpItem("Елена"), "ёлена")
    assert not value_equal(ExpItem("ТОО Алма"), "ТОО Алма Трейд")
    assert value_equal(ExpItem(date(2025, 3, 1)), datetime(2025, 3, 1, 10, 0))
    assert value_equal(ExpItem(date(2025, 3, 1)), "2025-03-01")
    assert not value_equal(ExpItem(date(2025, 3, 1)), date(2025, 3, 2))


def test_match_exact_missing_extras():
    exp = Expected((ExpItem(Decimal("10")), ExpItem(Decimal("20"))))
    assert match(exp, [av(Decimal("20")), av(10)]).exact  # порядок не важен, если его не просили
    m = match(exp, [av(10)])
    assert (m.missing, m.extras) == (1, 0)
    m = match(exp, [av(10), av(20), av(30)])
    assert m.complete_with_extras and not m.exact


def test_match_ordered():
    exp = Expected((ExpItem(Decimal("10")), ExpItem(Decimal("20"))), ordered=True)
    assert match(exp, [av(10), av(20)]).exact
    m = match(exp, [av(20), av(10)])
    assert not m.exact and m.missing == 0 and not m.order_ok


def test_labels_need_key_and_label_values_are_not_extras():
    exp = Expected((ExpItem(Decimal("5"), label="Север"), ExpItem(Decimal("7"), label="Юг")))
    ok = [av(Decimal("5"), {"склад": "север"}), av(Decimal("7"), {"w": "Юг"})]
    assert match(exp, ok).exact
    swapped = [av(Decimal("7"), {"склад": "Север"}), av(Decimal("5"), {"склад": "Юг"})]
    assert not match(exp, swapped).exact  # значения те же, подписи не те
    assert not match(exp, [av(Decimal("5")), av(Decimal("7"))]).exact  # подпись не проверена
    with_names = ok + [av("Север"), av("Юг")]
    assert match(exp, with_names).exact  # сами названия строк лишними не считаются


def test_near_miss_and_reasons():
    exp = Expected((ExpItem(Decimal("1000")),))
    assert near_miss(exp, [av(Decimal("1005"))])
    assert not near_miss(exp, [av(Decimal("1500"))])
    assert not near_miss(Expected((ExpItem(Decimal("1")), ExpItem(Decimal("2")))), [av(1), av(2)])
    groups = [["себестоим"], ["закупочн", "цен"]]
    assert reason_matches("В базе нет данных о Себестоимости", groups)
    assert reason_matches("нет закупочных цен", groups)
    assert not reason_matches("нет закупочных данных", groups)
    assert not reason_matches("не получилось", groups)
    assert not reason_matches("что угодно", [])
