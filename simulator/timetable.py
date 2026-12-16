"""Fictional timetable definition for Fog Mode simulation and seeding (owned by Lavanya)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from common.contracts import make_departure_train_key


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


def default_service_date() -> str:
    """Return today's UTC date formatted as YYYY-MM-DD."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def build_timetable_items(service_date: str | None = None) -> list[dict[str, Any]]:
    """Build DynamoDB Timetable items for the configured UTC service date."""
    resolved_date = service_date or default_service_date()
    datetime.strptime(resolved_date, "%Y-%m-%d")

    items: list[dict[str, Any]] = []
    for svc in FICTIONAL_SERVICES:
        scheduled_arrival = f"{resolved_date}T{svc.arr_hhmm}:00Z"
        scheduled_departure = f"{resolved_date}T{svc.dep_hhmm}:00Z"
        items.append(
            {
                "station": svc.station,
                "departureTrainKey": make_departure_train_key(scheduled_departure, svc.train_id),
                "trainId": svc.train_id,
                "scheduledArrival": scheduled_arrival,
                "scheduledDeparture": scheduled_departure,
                "origin": svc.origin,
                "destination": svc.destination,
                "platform": svc.platform,
                "serviceDate": resolved_date,
            }
        )
    return items
