"""Frozen shared constants, enums, and serialization helpers for Fog Mode.

Changes to this file require mutual agreement per TEAM_WORKFLOW.md.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from enum import StrEnum
from typing import Any

UTC_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

EVENT_SOURCE = "fogmode.feed"
EVENT_DETAIL_TYPE = "TrainUpdate"

DEFAULT_WALKING_TIME_MIN = 5.0
DEFAULT_WALKING_TIME_SD_MIN = 2.0
DEFAULT_MISSING_FIRST_TRAIN_SD_MIN = 4.0
DEFAULT_MISSING_SECOND_TRAIN_SD_MIN = 0.0
DEFAULT_EXPIRY_BUFFER_MIN = 60

CORS_HEADERS: dict[str, str] = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Methods": "GET,POST,PATCH,OPTIONS",
}


class RiskState(StrEnum):
    """Supported connection risk states."""

    ON_TRACK = "ON_TRACK"
    AT_RISK = "AT_RISK"
    LIKELY_MISSED = "LIKELY_MISSED"


class LifecycleStatus(StrEnum):
    """Supported trip monitoring lifecycle statuses."""

    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    STOPPED = "STOPPED"
    EXPIRED = "EXPIRED"


class AlertStatus(StrEnum):
    """Supported AlertLog entry statuses."""

    SENDING = "SENDING"
    SENT = "SENT"
    FAILED = "FAILED"


class RiskTrigger(StrEnum):
    """Supported invocation triggers for Risk Lambda."""

    TRAIN_UPDATE = "TRAIN_UPDATE"
    SCHEDULED_CHECK = "SCHEDULED_CHECK"
    TRIP_CREATED = "TRIP_CREATED"


def parse_utc_timestamp(value: str) -> datetime:
    """Parse a timezone-aware ISO 8601 timestamp string and convert to UTC."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Timestamp must be a non-empty ISO 8601 string")
    parsed = datetime.fromisoformat(value.strip())
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"Timestamp must include timezone info (UTC 'Z' or offset): {value!r}")
    return parsed.astimezone(timezone.utc)


def normalize_utc_timestamp(value: str) -> str:
    """Normalize a timezone-aware ISO 8601 timestamp to YYYY-MM-DDTHH:MM:SSZ."""
    return parse_utc_timestamp(value).strftime(UTC_TIMESTAMP_FORMAT)


def to_decimal(value: int | float | Decimal | str) -> Decimal:
    """Convert a numeric value to DynamoDB-safe Decimal without float binary drift."""
    if isinstance(value, bool):
        raise ValueError("Boolean value cannot be converted to Decimal")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def from_decimal(value: Any) -> Any:
    """Recursively convert DynamoDB Decimal values into JSON-native int/float types."""
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, list):
        return [from_decimal(item) for item in value]
    if isinstance(value, dict):
        return {key: from_decimal(val) for key, val in value.items()}
    return value


def make_alert_key(trip_id: str, new_state: str, state_version: int) -> str:
    """Build the canonical AlertLog partition key."""
    return f"{trip_id}#{new_state}#v{state_version}"


def make_departure_train_key(scheduled_departure: str, train_id: str) -> str:
    """Build the canonical Timetable sort key (scheduledDeparture#trainId)."""
    normalized_departure = normalize_utc_timestamp(scheduled_departure)
    return f"{normalized_departure}#{train_id}"
