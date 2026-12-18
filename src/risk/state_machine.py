"""Trip risk states with hysteresis (docs/contracts.md section 4.1)."""

from __future__ import annotations

from common.contracts import RiskState

ENTER_AT_RISK = 0.30
EXIT_AT_RISK = 0.20
ENTER_LIKELY_MISSED = 0.80
EXIT_LIKELY_MISSED = 0.70


def next_state(current: str, p: float) -> RiskState:
    """Return the state after observing miss probability p.

    Enter a worse state only when p is strictly above its ENTER threshold; leave it
    only when p is strictly below its EXIT threshold. Big jumps go directly to the
    right state. Raise ValueError for an unknown current state.
    """
    current = RiskState(current)

    if p > ENTER_LIKELY_MISSED:
        return RiskState.LIKELY_MISSED
    if current == RiskState.LIKELY_MISSED and p >= EXIT_LIKELY_MISSED:
        return RiskState.LIKELY_MISSED

    if p > ENTER_AT_RISK:
        return RiskState.AT_RISK
    if current != RiskState.ON_TRACK and p >= EXIT_AT_RISK:
        return RiskState.AT_RISK

    return RiskState.ON_TRACK
