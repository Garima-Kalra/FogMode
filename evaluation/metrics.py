"""Run warning policies over journeys, minute by minute, and score them."""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Any, Callable, Iterable

from common.contracts import DEFAULT_MISSING_FIRST_TRAIN_SD_MIN, RiskState
from evaluation.journeys import WALK_MEAN, Journey, Update
from risk.model import p_miss, spread
from risk.state_machine import next_state

MONITOR_BEFORE_ARRIVAL_MIN = 60
USEFUL_LEAD_MIN = 5


@dataclass(frozen=True)
class View:
    """What the system knows at one moment. It never contains the real outcome."""

    time: float
    margin: float
    probability: float


def _latest(updates: list[Update], time: float) -> Update | None:
    return next((update for update in reversed(updates) if update.time <= time), None)


def views(journey: Journey) -> Iterable[View]:
    """Yield the system's view every minute until it believes the connection has left."""
    time = journey.scheduled_arrival - MONITOR_BEFORE_ARRIVAL_MIN
    while time < journey.actual_departure:
        first = _latest(journey.first_updates, time)
        second = _latest(journey.second_updates, time)
        arrival = first.expected if first else journey.scheduled_arrival
        departure = second.expected if second else journey.scheduled_departure
        if time >= departure:
            return
        yield View(
            time=time,
            margin=departure - arrival - WALK_MEAN,
            probability=p_miss(
                arr=0.0,
                arr_sd=spread(time - first.time) if first else DEFAULT_MISSING_FIRST_TRAIN_SD_MIN,
                dep=departure - arrival,
                dep_sd=spread(time - second.time) if second else 0.0,
                walk=WALK_MEAN,
            ),
        )
        time += 1


# A policy maps the sequence of views to a warning on/off flag for each one.
Policy = Callable[[list[View]], list[bool]]


def model_policy(*warning_states: RiskState) -> Policy:
    def run(sequence: list[View]) -> list[bool]:
        state, flags = RiskState.ON_TRACK, []
        for view in sequence:
            state = next_state(state, view.probability)
            flags.append(state in warning_states)
        return flags

    return run


def baseline_policy(buffer_min: float) -> Policy:
    """Warn when the expected spare time is below a fixed buffer. Ignores data age."""
    return lambda sequence: [view.margin < buffer_min for view in sequence]


POLICIES: dict[str, Policy] = {
    "model: AT_RISK or worse": model_policy(RiskState.AT_RISK, RiskState.LIKELY_MISSED),
    "model: LIKELY_MISSED only": model_policy(RiskState.LIKELY_MISSED),
    "baseline: spare time < 0": baseline_policy(0),
    "baseline: spare time < 2": baseline_policy(2),
    "baseline: spare time < 4": baseline_policy(4),
}


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def score(journeys: list[Journey], all_views: list[list[View]], policy: Policy) -> dict[str, Any]:
    missed = caught = caught_usefully = false_alarms = changes = 0
    leads = []
    for journey, sequence in zip(journeys, all_views):
        flags = policy(sequence)
        changes += sum(a != b for a, b in zip([False, *flags], flags))
        first_warning = next((v.time for v, flag in zip(sequence, flags) if flag), None)
        missed += journey.missed
        if first_warning is None:
            continue
        if journey.missed:
            lead = journey.actual_departure - first_warning
            leads.append(lead)
            caught += 1
            caught_usefully += lead >= USEFUL_LEAD_MIN
        else:
            false_alarms += 1
    return {
        "recall": _share(caught, missed),
        "recall_5min_lead": _share(caught_usefully, missed),
        "false_alarm_rate": _share(false_alarms, len(journeys) - missed),
        "precision": _share(caught, caught + false_alarms),
        "median_lead_min": round(median(leads), 1) if leads else None,
        "warning_changes_per_100": round(100 * changes / len(journeys), 1),
    }


def calibration(
    journeys: list[Journey], all_views: list[list[View]], minutes_before: float = 10
) -> dict[str, Any]:
    """Compare P(miss) about 10 minutes before scheduled departure with what happened."""
    pairs = []
    for journey, sequence in zip(journeys, all_views):
        target = journey.scheduled_departure - minutes_before
        seen = [view for view in sequence if view.time <= target]
        if seen:
            pairs.append((seen[-1].probability, journey.missed))
    base_rate = sum(outcome for _, outcome in pairs) / len(pairs)
    buckets = []
    for low, high in ((0, 0.05), (0.05, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.01)):
        group = [(p, outcome) for p, outcome in pairs if low <= p < high]
        if group:
            buckets.append(
                {
                    "range": f"{low:.2f}-{min(high, 1):.2f}",
                    "journeys": len(group),
                    "mean_predicted": round(sum(p for p, _ in group) / len(group), 3),
                    "actually_missed": round(sum(o for _, o in group) / len(group), 3),
                }
            )
    return {
        "minutes_before_departure": minutes_before,
        "brier_model": round(sum((p - o) ** 2 for p, o in pairs) / len(pairs), 4),
        "brier_always_base_rate": round(base_rate * (1 - base_rate), 4),
        "buckets": buckets,
    }


def evaluate(journeys: list[Journey]) -> dict[str, Any]:
    all_views = [list(views(journey)) for journey in journeys]
    missed = sum(journey.missed for journey in journeys)
    return {
        "journeys": len(journeys),
        "missed": missed,
        "policies": {name: score(journeys, all_views, p) for name, p in POLICIES.items()},
        "calibration": calibration(journeys, all_views),
    }
