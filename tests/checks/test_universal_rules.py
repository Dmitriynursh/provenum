"""Три правила после нового изучения: главной даты нет, конец того же события, дата внутри периода (unique_by)."""

from __future__ import annotations

from analyst.checks import SqlChecker
from analyst.checks.evaluate import DEFAULT_CASES, build_request, load_knowledge
from analyst.checks.know import KnowledgeIndex
from analyst.checks.model import Model, parse_sql
from analyst.contracts import CheckState

KN = load_knowledge(DEFAULT_CASES)["full"]


def findings(sql: str) -> dict:
    request = build_request({"sql": sql}, KN)
    return {f.id: f for f in SqlChecker(None, ids=("Ч-02", "Ч-03", "Ч-07", "Ч-14")).check_text(request)}


def uniq(sql: str, alias: str, cols: set[str]):
    model = Model(parse_sql(sql), KnowledgeIndex(KN))
    scope = next(s for s in model.select_scopes if alias in model.sources(s))
    return model.unique_by(scope, alias, cols)


def test_no_main_date_is_not_checked_and_says_which_dates_exist() -> None:
    f = findings("SELECT SUM(goals) FROM sport.match WHERE played_on >= '2026-01-01'")["Ч-07"]
    assert f.result is CheckState.NOT_CHECKED
    assert "played_on" in f.message and "reported_on" in f.message and "главная не выбрана" in f.message
    assert "другое событие" not in f.message


def test_main_named_and_other_taken_still_warns() -> None:
    f = findings("SELECT COUNT(*) FROM clinic.visit WHERE ended_at >= '2026-01-01'")["Ч-07"]
    assert f.result is CheckState.WARNING and "started_at" in f.message


def test_end_of_the_same_event_is_not_a_rival_but_real_rivals_stay() -> None:
    assert findings("SELECT COUNT(*) FROM clinic.visit WHERE started_at >= '2026-01-01'")["Ч-07"].result is CheckState.CLEAN
    f = findings("SELECT COUNT(*) FROM clinic.appointment WHERE started_at >= '2026-01-01'")["Ч-07"]
    assert f.result is CheckState.NOT_CHECKED  # главная только предположена: «не проверено» с вопросом
    assert "booked_at" in f.message and "ended_at" not in f.message  # соперник назван, конец события — нет


def test_period_side_is_unique_by_date_only_when_it_is_provable() -> None:
    base = "SELECT 1 FROM util.reading r JOIN util.tariff t ON t.service_id = r.service_id"
    both = base + " AND t.valid_from <= r.read_on AND r.read_on < t.valid_to"
    u = uniq(both, "t", {"service_id"})
    assert u.state is True and u.facts  # основание — знания о периодах
    assert uniq(base + " AND t.valid_from <= r.read_on", "t", {"service_id"}).state is not True  # один край
    assert uniq(base, "t", {"service_id"}).state is not True  # дата не ограничена
    assert uniq(both, "t", set()).state is not True  # сущность соединением не покрыта
    # периоды встык, конец не включительный: BETWEEN удваивает строку на стыке, доказано только строгое «<»
    between = base + " AND r.read_on BETWEEN t.valid_from AND t.valid_to"
    u = uniq(between, "t", {"service_id"})
    assert u.state is False and u.note == "boundary_exclusive"
    m = "SELECT 1 FROM lib.visit v JOIN lib.membership m ON m.reader_id = v.reader_id AND v.visit_on BETWEEN m.valid_from AND m.valid_to"
    assert uniq(m, "m", {"reader_id"}).state is not True  # периоды пересекаются
    p = "SELECT 1 FROM farm.harvest h JOIN farm.price_list p ON p.crop_id = h.crop_id AND h.harvested_on BETWEEN p.valid_from AND p.valid_to"
    assert uniq(p, "p", {"crop_id"}).state is not True  # пересечение неизвестно


def test_all_three_checks_see_the_same_uniqueness() -> None:
    good = "SELECT SUM(r.volume * t.rate) FROM util.reading r JOIN util.tariff t ON t.service_id = r.service_id AND t.valid_from <= r.read_on AND r.read_on < t.valid_to"
    bad = good.replace(" AND t.valid_from <= r.read_on AND r.read_on < t.valid_to", "")
    f = findings(good)
    assert [f[i].result for i in ("Ч-02", "Ч-03", "Ч-14")] == [CheckState.CLEAN] * 3
    f = findings(bad)
    assert f["Ч-02"].result is CheckState.WARNING and f["Ч-14"].result is CheckState.WARNING


def test_unknown_end_inclusive_with_strict_end_is_not_checked_and_names_what_to_find_out() -> None:
    base = "SELECT SUM(r.volume * t.rate) FROM util.reading_unk r JOIN util.tariff_unk t ON t.service_id = r.service_id"
    f = findings(base + " AND t.valid_from <= r.read_on AND r.read_on < t.valid_to")
    assert f["Ч-14"].result is CheckState.NOT_CHECKED
    assert f["Ч-14"].message.key == "ver_end_unknown" and f["Ч-14"].message.params["end"] == "valid_to"
    assert f["Ч-02"].result is CheckState.CLEAN and f["Ч-03"].result is CheckState.CLEAN  # дублей нет
    # известный ответ — не «не проверено»: false молчит, true предупреждает о потерянном дне
    known_false = "SELECT SUM(r.volume * t.rate) FROM util.reading r JOIN util.tariff t ON t.service_id = r.service_id AND t.valid_from <= r.read_on AND r.read_on < t.valid_to"
    assert findings(known_false)["Ч-14"].result is CheckState.CLEAN
    known_true = known_false.replace("util.reading r", "util.reading_day r").replace("util.tariff t", "util.tariff_day t")
    assert findings(known_true)["Ч-14"].result is CheckState.WARNING
