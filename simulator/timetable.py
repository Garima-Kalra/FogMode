"""Fictional timetable definition for Fog Mode simulation and seeding (owned by Lavanya)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from common.contracts import UTC_TIMESTAMP_FORMAT, make_departure_train_key


@dataclass(frozen=True)
class TimetableTemplate:
    """Blueprint for a fictional station stop in the Fog Mode demo network."""

    train_id: str
    station: str
    origin: str
    destination: str
    arr_hhmm: str
    dep_hhmm: str
    platform: str


# 12 fictional services stopping at CENTRAL (4 incoming feeders + 8 outgoing connections).
FICTIONAL_SERVICES: tuple[TimetableTemplate, ...] = (
    # Incoming feeders to CENTRAL
    TimetableTemplate("T101", "CENTRAL", "WESTPORT", "CENTRAL", "08:50", "08:55", "2"),
    TimetableTemplate("T103", "CENTRAL", "RIVERBEND", "CENTRAL", "09:20", "09:25", "1"),
    TimetableTemplate("T105", "CENTRAL", "OAKVALE", "CENTRAL", "10:15", "10:20", "3"),
    TimetableTemplate("T107", "CENTRAL", "PINEHURST", "CENTRAL", "11:00", "11:05", "2"),
    # Outgoing connections: CENTRAL -> NORTHGATE
    TimetableTemplate("T102", "CENTRAL", "CENTRAL", "NORTHGATE", "09:05", "09:10", "4"),
    TimetableTemplate("T104", "CENTRAL", "CENTRAL", "NORTHGATE", "09:35", "09:40", "4"),
    TimetableTemplate("T106", "CENTRAL", "CENTRAL", "NORTHGATE", "10:30", "10:35", "5"),
    TimetableTemplate("T108", "CENTRAL", "CENTRAL", "NORTHGATE", "11:25", "11:30", "4"),
    # Outgoing connections: CENTRAL -> EASTBAY
    TimetableTemplate("T112", "CENTRAL", "CENTRAL", "EASTBAY", "09:15", "09:20", "6"),
    TimetableTemplate("T114", "CENTRAL", "CENTRAL", "EASTBAY", "09:50", "09:55", "6"),
    TimetableTemplate("T116", "CENTRAL", "CENTRAL", "EASTBAY", "10:45", "10:50", "7"),
    TimetableTemplate("T118", "CENTRAL", "CENTRAL", "EASTBAY", "11:40", "11:45", "6"),
)


def _hhmm_to_minutes(hhmm: str) -> int:
    hours, minutes = map(int, hhmm.split(":"))
    return hours * 60 + minutes


_ANCHOR_ARRIVAL_MINUTES = _hhmm_to_minutes(FICTIONAL_SERVICES[0].arr_hhmm)


def default_service_date() -> str:
    """Return today's UTC date formatted as YYYY-MM-DD."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def format_train_id(base_train_id: str, run_id: str | None = None) -> str:
    """Apply an optional run identifier suffix so demo runs have isolated train IDs."""
    if not run_id:
        return base_train_id
    cleaned = run_id.strip()
    if not cleaned:
        return base_train_id
    suffix = f"-{cleaned}"
    if base_train_id.endswith(suffix):
        return base_train_id
    return f"{base_train_id}{suffix}"


def build_timetable_items(
    service_date: str | None = None,
    *,
    relative_to: datetime | None = None,
    start_in_minutes: int | None = None,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    """Build DynamoDB Timetable items.

    When ``relative_to`` or ``start_in_minutes`` is given, T101 arrives at
    ``anchor + start_in_minutes`` (default 30 min) and every other service keeps its
    exact relative offset, handling midnight rollovers cleanly.
    """
    use_relative = relative_to is not None or start_in_minutes is not None
    if use_relative:
        anchor = (relative_to or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(
            second=0, microsecond=0
        )
        lead_min = 30 if start_in_minutes is None else start_in_minutes
    else:
        resolved_date = service_date or default_service_date()
        datetime.strptime(resolved_date, "%Y-%m-%d")

    items: list[dict[str, Any]] = []
    for svc in FICTIONAL_SERVICES:
        if use_relative:
            arr_offset = (_hhmm_to_minutes(svc.arr_hhmm) - _ANCHOR_ARRIVAL_MINUTES) + lead_min
            dep_offset = (_hhmm_to_minutes(svc.dep_hhmm) - _ANCHOR_ARRIVAL_MINUTES) + lead_min
            arr_dt = anchor + timedelta(minutes=arr_offset)
            dep_dt = anchor + timedelta(minutes=dep_offset)
            scheduled_arrival = arr_dt.strftime(UTC_TIMESTAMP_FORMAT)
            scheduled_departure = dep_dt.strftime(UTC_TIMESTAMP_FORMAT)
            svc_date = arr_dt.strftime("%Y-%m-%d")
        else:
            scheduled_arrival = f"{resolved_date}T{svc.arr_hhmm}:00Z"
            scheduled_departure = f"{resolved_date}T{svc.dep_hhmm}:00Z"
            svc_date = resolved_date

        train_id = format_train_id(svc.train_id, run_id)
        items.append(
            {
                "station": svc.station,
                "departureTrainKey": make_departure_train_key(scheduled_departure, train_id),
                "trainId": train_id,
                "scheduledArrival": scheduled_arrival,
                "scheduledDeparture": scheduled_departure,
                "origin": svc.origin,
                "destination": svc.destination,
                "platform": svc.platform,
                "serviceDate": svc_date,
            }
        )
    return items
