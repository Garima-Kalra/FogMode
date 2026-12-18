"""Build the email subject and body for a risk state change. Pure Python, no AWS."""

from __future__ import annotations

from typing import Any

from common.contracts import RiskState, parse_utc_timestamp

SNS_SUBJECT_LIMIT = 100

_HEADLINES = {
    RiskState.ON_TRACK: "back on track",
    RiskState.AT_RISK: "at risk",
    RiskState.LIKELY_MISSED: "likely missed",
}

_REASONS = {
    "TRAIN_UPDATE": "A new train update arrived.",
    "SCHEDULED_CHECK": "Routine check: the latest train update is getting older.",
    "TRIP_CREATED": "First check after you registered the trip.",
}


def _clock(timestamp: str) -> str:
    return parse_utc_timestamp(timestamp).strftime("%H:%M UTC")


def build_subject(alert: dict[str, Any]) -> str:
    headline = _HEADLINES[RiskState(alert["newState"])]
    subject = f"Fog Mode: connection at {alert['connectionStation']} {headline}"
    # SNS rejects subjects with line breaks, non-ASCII text or more than 100 characters.
    subject = " ".join(subject.encode("ascii", "replace").decode("ascii").split())
    return subject[:SNS_SUBJECT_LIMIT]


def build_body(alert: dict[str, Any]) -> str:
    state = RiskState(alert["newState"])
    event_time = alert.get("eventTime")
    lines = [
        f"Your connection at {alert['connectionStation']} is {_HEADLINES[state]}.",
        "",
        f"Chance of missing it: {alert['pMiss']:.0%}",
        f"Train {alert['firstTrainId']} expected to arrive: {_clock(alert['expectedArrival'])}",
        f"Train {alert['secondTrainId']} expected to depart: {_clock(alert['expectedDeparture'])}",
        f"Walking time: {alert['walkingTime']:g} min",
        f"Spare time: {alert['connectionMargin']:g} min",
        "",
        f"Why now: {_REASONS.get(alert['reason'], alert['reason'])}",
        f"Last train update: {_clock(event_time) if event_time else 'none yet, using the timetable'}",
    ]
    if state == RiskState.LIKELY_MISSED:
        alternative = alert.get("suggestedAlternative")
        lines.append("")
        if alternative:
            lines += [
                f"Next train to {alternative['destination']}: {alternative['trainId']} at "
                f"{_clock(alternative['scheduledDeparture'])}, platform {alternative['platform']}.",
                "This is a suggestion only. Your booking has not changed and seats are not checked.",
            ]
        else:
            lines.append(f"No later train to {alert['destination']} was found in the timetable.")
    lines += ["", "This is a simulation using fictional trains.", f"Trip: {alert['tripId']}"]
    return "\n".join(lines)
