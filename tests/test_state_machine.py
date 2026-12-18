import pytest

from common.contracts import RiskState
from risk.state_machine import next_state

ON_TRACK, AT_RISK, LIKELY_MISSED = RiskState


@pytest.mark.parametrize(
    "current, p_miss, expected",
    [
        # Entering and leaving AT_RISK
        (ON_TRACK, 0.25, ON_TRACK),
        (ON_TRACK, 0.31, AT_RISK),
        (AT_RISK, 0.25, AT_RISK),
        (AT_RISK, 0.19, ON_TRACK),
        # Entering and leaving LIKELY_MISSED
        (AT_RISK, 0.75, AT_RISK),
        (AT_RISK, 0.81, LIKELY_MISSED),
        (LIKELY_MISSED, 0.75, LIKELY_MISSED),
        (LIKELY_MISSED, 0.69, AT_RISK),
        # Big jumps
        (ON_TRACK, 0.95, LIKELY_MISSED),
        (LIKELY_MISSED, 0.25, AT_RISK),
        (LIKELY_MISSED, 0.10, ON_TRACK),
        # Exactly on a threshold: no change
        (ON_TRACK, 0.30, ON_TRACK),
        (AT_RISK, 0.20, AT_RISK),
        (AT_RISK, 0.80, AT_RISK),
        (LIKELY_MISSED, 0.70, LIKELY_MISSED),
    ],
)
def test_transition(current, p_miss, expected):
    assert next_state(current, p_miss) == expected


def test_wobble_around_threshold_changes_state_once():
    state, changes = ON_TRACK, 0
    for p in [0.29, 0.31, 0.29, 0.31, 0.28, 0.32]:
        new = next_state(state, p)
        changes += new != state
        state = new
    assert changes == 1


def test_unknown_state_is_rejected():
    with pytest.raises(ValueError):
        next_state("BANANA", 0.5)
