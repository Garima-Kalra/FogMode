"""Find the next suitable train when the booked connection is likely missed."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from boto3.dynamodb.conditions import Key

from common.contracts import UTC_TIMESTAMP_FORMAT, parse_utc_timestamp, to_decimal


def find_alternative(
    timetable_table: Any,
    *,
    station: str,
    destination: str,
    ready_at: datetime,
    now: datetime,
    exclude_train_ids: set[str],
) -> dict[str, Any] | None:
    """Return the earliest scheduled train the passenger can still catch, or None.

    ready_at is expected arrival + walking time. The timetable sort key starts with the
    departure time, so DynamoDB returns trains in departure order and we can stop at the
    first match instead of scanning the table.

    This is a suggestion from the schedule: it does not check seats or live delays.
    """
    earliest = max(ready_at, now)
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("station").eq(station)
        & Key("departureTrainKey").gte(earliest.strftime(UTC_TIMESTAMP_FORMAT)),
    }
    while True:
        page = timetable_table.query(**kwargs)
        for row in page.get("Items", []):
            departure = parse_utc_timestamp(row["scheduledDeparture"])
            if (
                row["destination"] == destination
                and row["trainId"] not in exclude_train_ids
                and departure > earliest
            ):
                margin = (departure - ready_at).total_seconds() / 60.0
                return {
                    "trainId": row["trainId"],
                    "scheduledDeparture": row["scheduledDeparture"],
                    "platform": row["platform"],
                    "destination": row["destination"],
                    "marginMinutes": to_decimal(round(margin, 2)),
                }
        if not page.get("LastEvaluatedKey"):
            return None
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
