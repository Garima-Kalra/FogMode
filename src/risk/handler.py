"""Risk Lambda: re-evaluates trips and alerts on state changes (owned by Garima).

Flow for one trip: read trip -> read both trains -> compute risk -> conditional save
-> if the state changed, invoke Alert Lambda.

Alerts use the outbox pattern: pendingAlert is saved in the same write as the new state and
removed only once Alert Lambda has accepted it. The scheduled check resends leftovers.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import BotoCoreError, ClientError

from common.config import Config
from common.contracts import (
    DEFAULT_MISSING_FIRST_TRAIN_SD_MIN,
    DEFAULT_MISSING_SECOND_TRAIN_SD_MIN,
    UTC_TIMESTAMP_FORMAT,
    LifecycleStatus,
    RiskState,
    RiskTrigger,
    from_decimal,
    parse_utc_timestamp,
    to_decimal,
)
from risk.alternatives import find_alternative
from risk.model import p_miss, spread
from risk.state_machine import next_state

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

MAX_ATTEMPTS = 4


@dataclass(frozen=True)
class Deps:
    """AWS handles and clock, passed in so tests can replace them."""

    train_state: Any
    trips: Any
    trips_by_train: Any
    timetable: Any
    lambda_client: Any
    alert_function_name: str
    now_fn: Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime(UTC_TIMESTAMP_FORMAT)


def _minutes(delta: timedelta) -> float:
    return delta.total_seconds() / 60.0


def _paginate(operation: Callable[..., dict[str, Any]], **kwargs: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    while True:
        page = operation(**kwargs)
        items.extend(page.get("Items", []))
        if not page.get("LastEvaluatedKey"):
            return items
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _read_train_state(deps: Deps, train_id: str) -> dict[str, Any] | None:
    return deps.train_state.get_item(Key={"trainId": train_id}, ConsistentRead=True).get("Item")


def _scheduled_stop(deps: Deps, trip: dict[str, Any], train_id: str) -> dict[str, Any]:
    """Return the train's timetable row: the latest one before the trip expires."""
    rows = _paginate(
        deps.timetable.query,
        KeyConditionExpression=Key("station").eq(trip["connectionStation"])
        & Key("departureTrainKey").lt(trip["expiresAt"]),
        ScanIndexForward=False,
    )
    for row in rows:
        if row["trainId"] == train_id:
            return row
    raise ValueError(f"Train {train_id} has no timetable row at {trip['connectionStation']}")


def _evaluate_trip(deps: Deps, trip_id: str, reason: RiskTrigger) -> str:
    """Re-evaluate one trip and return what happened.

    Optimistic concurrency: we take no lock. The save succeeds only if evaluationRevision
    is still the value we read. If another evaluation saved first, we start again from
    fresh data. The trip is read BEFORE the trains, so a save based on older train data
    can never overwrite one based on newer data.
    """
    for _ in range(MAX_ATTEMPTS):
        trip = deps.trips.get_item(Key={"tripId": trip_id}, ConsistentRead=True).get("Item")
        now = deps.now_fn().astimezone(timezone.utc)
        now_iso = _format_utc(now)
        if (
            trip is None
            or trip["lifecycleStatus"] != LifecycleStatus.ACTIVE.value
            or trip["expiresAt"] <= now_iso
        ):
            return "INACTIVE"

        first = _read_train_state(deps, trip["firstTrainId"])
        second = _read_train_state(deps, trip["secondTrainId"])

        if first:
            arrival = parse_utc_timestamp(first["expectedArrival"])
            arrival_sd = spread(_minutes(now - parse_utc_timestamp(first["eventTime"])))
        else:
            row = _scheduled_stop(deps, trip, trip["firstTrainId"])
            arrival = parse_utc_timestamp(row["scheduledArrival"])
            arrival_sd = DEFAULT_MISSING_FIRST_TRAIN_SD_MIN

        if second:
            departure = parse_utc_timestamp(second["expectedDeparture"])
            departure_sd = spread(_minutes(now - parse_utc_timestamp(second["eventTime"])))
        else:
            row = _scheduled_stop(deps, trip, trip["secondTrainId"])
            departure = parse_utc_timestamp(row["scheduledDeparture"])
            departure_sd = DEFAULT_MISSING_SECOND_TRAIN_SD_MIN

        # Once the connection has left, the outcome is decided. Ageing data would only pull
        # P(miss) towards 0.5 and send a misleading alert. New train updates still count.
        if reason == RiskTrigger.SCHEDULED_CHECK and now >= departure:
            return "DEPARTED"

        walk = float(trip["walkingTime"])
        margin = _minutes(departure - arrival) - walk
        probability = p_miss(
            arr=0.0,
            arr_sd=arrival_sd,
            dep=_minutes(departure - arrival),
            dep_sd=departure_sd,
            walk=walk,
            walk_sd=float(trip["walkingTimeStdDev"]),
        )
        old_state = trip["state"]
        new_state = next_state(old_state, probability).value
        changed = new_state != old_state
        new_version = int(trip["stateVersion"]) + (1 if changed else 0)

        alternative = None
        if new_state == RiskState.LIKELY_MISSED.value:
            alternative = find_alternative(
                deps.timetable,
                station=trip["connectionStation"],
                destination=trip["destination"],
                ready_at=arrival + timedelta(minutes=walk),
                now=now,
                exclude_train_ids={trip["firstTrainId"], trip["secondTrainId"]},
            )

        event_times = [state["eventTime"] for state in (first, second) if state]
        last_event_time = max(event_times) if event_times else None
        margin_value = to_decimal(round(margin, 2))
        probability_value = to_decimal(round(probability, 6))

        alert = {
            "tripId": trip_id,
            "oldState": old_state,
            "newState": new_state,
            "stateVersion": to_decimal(new_version),
            "pMiss": probability_value,
            "connectionMargin": margin_value,
            "firstTrainId": trip["firstTrainId"],
            "secondTrainId": trip["secondTrainId"],
            "connectionStation": trip["connectionStation"],
            "destination": trip["destination"],
            "expectedArrival": _format_utc(arrival),
            "expectedDeparture": _format_utc(departure),
            "walkingTime": trip["walkingTime"],
            "eventTime": last_event_time,
            "evaluatedAt": now_iso,
            "reason": reason.value,
            "suggestedAlternative": alternative,
        }
        outbox_update = ", pendingAlert = :alert" if changed else ""
        outbox_value = {":alert": alert} if changed else {}

        try:
            deps.trips.update_item(
                Key={"tripId": trip_id},
                UpdateExpression=(
                    "SET #state = :state, stateVersion = :version, "
                    "evaluationRevision = :next_revision, pMiss = :p, "
                    "connectionMargin = :margin, suggestedAlternative = :alternative, "
                    "rerouted = :rerouted, lastEvaluatedAt = :now, lastEventTime = :event_time"
                    + outbox_update
                ),
                ConditionExpression=(
                    "lifecycleStatus = :active AND expiresAt > :now "
                    "AND stateVersion = :old_version AND evaluationRevision = :revision"
                ),
                ExpressionAttributeNames={"#state": "state"},
                ExpressionAttributeValues={
                    ":state": new_state,
                    ":version": to_decimal(new_version),
                    ":next_revision": trip["evaluationRevision"] + 1,
                    ":p": probability_value,
                    ":margin": margin_value,
                    ":alternative": alternative,
                    ":rerouted": alternative is not None,
                    ":now": now_iso,
                    ":event_time": last_event_time,
                    ":active": LifecycleStatus.ACTIVE.value,
                    ":old_version": trip["stateVersion"],
                    ":revision": trip["evaluationRevision"],
                    **outbox_value,
                },
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                continue
            raise

        if not changed:
            return "UPDATED"
        _deliver_alert(deps, alert)
        return "TRANSITIONED"

    logger.warning("Trip %s kept changing; gave up after %d attempts", trip_id, MAX_ATTEMPTS)
    return "CONTENDED"


def _deliver_alert(deps: Deps, alert: dict[str, Any]) -> None:
    """Hand a saved alert to Alert Lambda, then remove it from the trip's outbox.

    If we fail at any point the alert stays in pendingAlert and the next scheduled check
    resends it. That can repeat an invocation, which is safe: Alert Lambda deduplicates.
    """
    try:
        deps.lambda_client.invoke(
            FunctionName=deps.alert_function_name,
            InvocationType="Event",
            Payload=json.dumps(from_decimal(alert)).encode("utf-8"),
        )
        deps.trips.update_item(
            Key={"tripId": alert["tripId"]},
            UpdateExpression="REMOVE pendingAlert",
            # Never remove a newer alert saved by another evaluation in the meantime.
            ConditionExpression="pendingAlert.stateVersion = :version",
            ExpressionAttributeValues={":version": alert["stateVersion"]},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return
        logger.exception("Alert for trip %s not confirmed; will resend", alert["tripId"])
    except BotoCoreError:
        logger.exception("Alert for trip %s not confirmed; will resend", alert["tripId"])


def _trips_to_check(
    deps: Deps, trigger: RiskTrigger, event: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return rows with a tripId and, for scheduled checks, any pendingAlert."""
    now_iso = _format_utc(deps.now_fn())
    if trigger == RiskTrigger.TRIP_CREATED:
        return [{"tripId": event["tripId"]}]
    if trigger == RiskTrigger.TRAIN_UPDATE:
        return _paginate(
            deps.trips_by_train.query,
            KeyConditionExpression=Key("trainId").eq(event["trainId"]),
            FilterExpression=Attr("expiresAt").gt(now_iso),
        )
    # A full scan is fine for a demo. At scale, use an index on active trips.
    return _paginate(
        deps.trips.scan,
        FilterExpression=Attr("lifecycleStatus").eq(LifecycleStatus.ACTIVE.value)
        & Attr("expiresAt").gt(now_iso),
        ProjectionExpression="tripId, pendingAlert",
    )


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    *,
    ddb_resource: Any = None,
    lambda_client: Any = None,
    now_fn: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Handle TRAIN_UPDATE, SCHEDULED_CHECK, and TRIP_CREATED risk evaluations.

    SAM handler path: risk.handler.lambda_handler
    """
    # AWS retries failed async invocations, and retrying cannot fix a malformed event.
    try:
        trigger = RiskTrigger(event.get("trigger"))
    except ValueError:
        logger.warning("Ignored unknown trigger: %r", event.get("trigger"))
        return {"status": "IGNORED"}
    required = {RiskTrigger.TRAIN_UPDATE: "trainId", RiskTrigger.TRIP_CREATED: "tripId"}
    if trigger in required and not event.get(required[trigger]):
        logger.warning("Ignored %s without %s", trigger.value, required[trigger])
        return {"status": "IGNORED"}

    cfg = Config.from_env()
    ddb = ddb_resource or boto3.resource("dynamodb")
    deps = Deps(
        train_state=ddb.Table(cfg.train_state_table),
        trips=ddb.Table(cfg.trips_table),
        trips_by_train=ddb.Table(cfg.trips_by_train_table),
        timetable=ddb.Table(cfg.timetable_table),
        lambda_client=lambda_client or boto3.client("lambda"),
        alert_function_name=cfg.alert_function_name,
        now_fn=now_fn,
    )

    results: dict[str, int] = {}
    aws_failures = 0
    for row in _trips_to_check(deps, trigger, event):
        trip_id = row["tripId"]
        if trigger == RiskTrigger.SCHEDULED_CHECK and row.get("pendingAlert"):
            _deliver_alert(deps, row["pendingAlert"])
        # One broken trip must not stop the others from being checked.
        try:
            outcome = _evaluate_trip(deps, trip_id, trigger)
        except (ValueError, KeyError):
            logger.exception("Bad data for trip %s; skipped", trip_id)
            outcome = "BAD_DATA"
        except (ClientError, BotoCoreError):
            logger.exception("AWS error while evaluating trip %s", trip_id)
            outcome = "AWS_ERROR"
            aws_failures += 1
        results[outcome] = results.get(outcome, 0) + 1

    logger.info("trigger=%s results=%s", trigger.value, results)
    if aws_failures:
        # Re-evaluating is safe, so let Lambda retry the whole invocation.
        raise RuntimeError(f"{aws_failures} trip evaluation(s) failed with AWS errors")
    return {"status": "OK", "results": results}
