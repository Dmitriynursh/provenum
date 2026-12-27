from datetime import UTC, date, datetime

import pytest

from analyst.contracts import (
    STAGE0_CHECKS,
    CheckState,
    DateRange,
    Finding,
    Passport,
    worst_state,
)


def passport(*checks: Finding) -> Passport:
    return Passport(
        result="r-0001",
        column="amount",
        unit="KZT",
        source="warehouse",
        executed_at=datetime(2026, 12, 25, tzinfo=UTC),
        period=None,
        period_column=None,
        filters=(),
        tables=(),
        knowledge=(),
        assumptions=(),
        checks=checks,
        truncated=False,
    )


def test_worst_state_follows_spec_order():
    states = [CheckState.CLEAN, CheckState.WARNING, CheckState.NOT_CHECKED]
    assert worst_state(states) is CheckState.WARNING
    assert worst_state([*states, CheckState.BLOCKED]) is CheckState.BLOCKED
    assert worst_state([CheckState.NOT_CHECKED, CheckState.CLEAN]) is CheckState.NOT_CHECKED


def test_passport_without_checks_is_not_clean():
    assert passport().state is CheckState.NOT_CHECKED


def test_passport_takes_worst_finding():
    checks = (Finding("Ч-02", CheckState.CLEAN), Finding("Ч-07", CheckState.WARNING, "дат две"))
    assert passport(*checks).state is CheckState.WARNING


@pytest.mark.parametrize(
    "state", [CheckState.NOT_CHECKED, CheckState.WARNING, CheckState.BLOCKED]
)
def test_finding_must_name_reason(state):
    with pytest.raises(ValueError):
        Finding("Ч-02", state)


def test_empty_period_is_rejected():
    with pytest.raises(ValueError):
        DateRange(date(2026, 11, 1), date(2026, 11, 1))


def test_stage0_checks_are_the_named_thirteen():
    assert set(STAGE0_CHECKS) == {
        "Ч-01", "Ч-02", "Ч-03", "Ч-04", "Ч-05", "Ч-06", "Ч-07", "Ч-08", "Ч-09", "Ч-10", "Ч-12", "Ч-14", "Ч-15",
    }
    assert len(set(STAGE0_CHECKS)) == len(STAGE0_CHECKS)
