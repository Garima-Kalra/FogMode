"""Trip API Lambda handler for /trips and /trains endpoints (owned by Lavanya)."""

from __future__ import annotations

import json
import logging
import math
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import boto3
from boto3.dynamodb.conditions import Key
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from common.config import Config
from common.contracts import (
    CORS_HEADERS,
    DEFAULT_EXPIRY_BUFFER_MIN,
    DEFAULT_WALKING_TIME_MIN,
    DEFAULT_WALKING_TIME_SD_MIN,
    UTC_TIMESTAMP_FORMAT,
    LifecycleStatus,
    RiskState,
    RiskTrigger,
    from_decimal,
    parse_utc_timestamp,
    to_decimal,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SERIALIZER = TypeSerializer()
_ALLOWED_PATCH_STATUSES = {LifecycleStatus.STOPPED.value, LifecycleStatus.COMPLETED.value}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime(UTC_TIMESTAMP_FORMAT)


def _response(status_code: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            **CORS_HEADERS,
        },
        "body": json.dumps(from_decimal(body) if body is not None else {}),
    }


def _error(status_code: int, code: str, message: str) -> dict[str, Any]:
    return _response(status_code, {"error": {"code": code, "message": message}})


def _serialize_item(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _SERIALIZER.serialize(v) for k, v in item.items()}


def _parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    raw_body = event.get("body")
    if raw_body is None or raw_body == "":
        raise ValueError("Request body is required")
    if isinstance(raw_body, dict):
        return raw_body
    try:
        parsed = json.loads(raw_body)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Request body must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Request body must be a JSON object")
    return parsed


def _require_non_empty_str(payload: dict[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Field '{field}' must be a non-empty string")
    return value.strip()


def _parse_walking_time(payload: dict[str, Any]) -> float:
    if "walkingTime" not in payload or payload["walkingTime"] is None:
        return DEFAULT_WALKING_TIME_MIN
    val = payload["walkingTime"]
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError("Field 'walkingTime' must be a non-negative number")
    numeric = float(val)
    if math.isnan(numeric) or math.isinf(numeric) or numeric < 0:
        raise ValueError("Field 'walkingTime' must be a finite non-negative number")
    return numeric


def _query_station_timetable(timetable_table: Any, station: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": Key("station").eq(station),
    }
    while True:
        resp = timetable_table.query(**kwargs)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return items


def _scan_timetable(timetable_table: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {}
    while True:
        resp = timetable_table.scan(**kwargs)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return items


def _batch_get_train_states(
    dynamodb_resource: Any,
    table_name: str,
    train_ids: list[str],
) -> dict[str, dict[str, Any]]:
    unique_ids = sorted({tid for tid in train_ids if tid})
    if not unique_ids:
        return {}
    states: dict[str, dict[str, Any]] = {}
    for start in range(0, len(unique_ids), 100):
        chunk = unique_ids[start : start + 100]
        request_items: dict[str, Any] = {
            table_name: {"Keys": [{"trainId": tid} for tid in chunk]}
        }
        while request_items:
            resp = dynamodb_resource.batch_get_item(RequestItems=request_items)
            for item in resp.get("Responses", {}).get(table_name, []):
                states[item["trainId"]] = item
            request_items = resp.get("UnprocessedKeys", {})
    return states


def _find_email_subscription(sns_client: Any, topic_arn: str, email: str) -> str | None:
    """Return the ARN of this email's subscription on the topic, if there is one."""
    paginator = sns_client.get_paginator("list_subscriptions_by_topic")
    for page in paginator.paginate(TopicArn=topic_arn):
        for sub in page.get("Subscriptions", []):
            if sub.get("Protocol") == "email" and (sub.get("Endpoint") or "").lower() == email.lower():
                return sub.get("SubscriptionArn")
    return None


def _ensure_trip_in_filter(sns_client: Any, subscription_arn: str, trip_id: str) -> None:
    """Add trip_id to the subscription's tripId filter unless it is already there."""
    attrs = sns_client.get_subscription_attributes(SubscriptionArn=subscription_arn)["Attributes"]
    policy = json.loads(attrs.get("FilterPolicy") or "{}")
    trip_ids = list(policy.get("tripId", []))
    if trip_id in trip_ids:
        return
    trip_ids.append(trip_id)
    sns_client.set_subscription_attributes(
        SubscriptionArn=subscription_arn,
        AttributeName="FilterPolicy",
        AttributeValue=json.dumps({"tripId": trip_ids}),
    )
    if attrs.get("FilterPolicyScope") != "MessageAttributes":
        sns_client.set_subscription_attributes(
            SubscriptionArn=subscription_arn,
            AttributeName="FilterPolicyScope",
            AttributeValue="MessageAttributes",
        )


def _subscribe_email(sns_client: Any, topic_arn: str, email: str, trip_id: str) -> None:
    """Subscribe the passenger's email to alerts for this trip only.

    AWS then emails a confirmation link; alerts arrive only after it is clicked.
    SNS keeps one subscription per email per topic. Subscribing an email that already
    has one would either be refused or replace its filter, dropping the earlier trips,
    so we look for an existing subscription first and add this tripId to its filter.
    """
    existing_arn = _find_email_subscription(sns_client, topic_arn, email)
    if existing_arn is None:
        try:
            sns_client.subscribe(
                TopicArn=topic_arn,
                Protocol="email",
                Endpoint=email,
                Attributes={
                    "FilterPolicy": json.dumps({"tripId": [trip_id]}),
                    "FilterPolicyScope": "MessageAttributes",
                },
            )
            return
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "InvalidParameter":
                raise
            # Another request subscribed this email after we looked: update that one.
            existing_arn = _find_email_subscription(sns_client, topic_arn, email)

    if not existing_arn or not existing_arn.startswith("arn:"):
        # "PendingConfirmation": the passenger has not clicked the link for an earlier trip.
        logger.warning(
            "Email for trip %s has an unconfirmed subscription; this trip was not added", trip_id
        )
        return
    _ensure_trip_in_filter(sns_client, existing_arn, trip_id)


def _handle_post_trips(
    event: dict[str, Any],
    cfg: Config,
    ddb_resource: Any,
    ddb_client: Any,
    lambda_client: Any,
    now_fn: Callable[[], datetime],
    sns_client: Any = None,
) -> dict[str, Any]:
    try:
        payload = _parse_json_body(event)
        first_train_id = _require_non_empty_str(payload, "firstTrainId")
        second_train_id = _require_non_empty_str(payload, "secondTrainId")
        connection_station = _require_non_empty_str(payload, "connectionStation")
        destination = _require_non_empty_str(payload, "destination")
        email = _require_non_empty_str(payload, "email")
        walking_time = _parse_walking_time(payload)
    except ValueError as exc:
        return _error(400, "VALIDATION_ERROR", str(exc))

    if first_train_id == second_train_id:
        return _error(400, "VALIDATION_ERROR", "firstTrainId and secondTrainId must be different")
    if not _EMAIL_RE.match(email):
        return _error(400, "VALIDATION_ERROR", "Field 'email' must be a valid email address")

    timetable_table = ddb_resource.Table(cfg.timetable_table)
    station_trains = {
        item["trainId"]: item for item in _query_station_timetable(timetable_table, connection_station)
    }

    first_train = station_trains.get(first_train_id)
    if first_train is None:
        return _error(
            404,
            "TRAIN_NOT_FOUND",
            f"firstTrainId '{first_train_id}' not found at station '{connection_station}'",
        )
    second_train = station_trains.get(second_train_id)
    if second_train is None:
        return _error(
            404,
            "TRAIN_NOT_FOUND",
            f"secondTrainId '{second_train_id}' not found at station '{connection_station}'",
        )

    if second_train.get("destination") != destination:
        return _error(
            400,
            "DESTINATION_MISMATCH",
            f"secondTrainId '{second_train_id}' serves '{second_train.get('destination')}', not '{destination}'",
        )

    try:
        first_arr_dt = parse_utc_timestamp(first_train["scheduledArrival"])
        second_dep_dt = parse_utc_timestamp(second_train["scheduledDeparture"])
    except (KeyError, ValueError) as exc:
        return _error(500, "TIMETABLE_CORRUPT", f"Invalid timetable schedule timestamp: {exc}")

    if first_arr_dt > second_dep_dt:
        return _error(
            400,
            "INVALID_CHRONOLOGY",
            "firstTrain scheduledArrival must not be after secondTrain scheduledDeparture",
        )

    now_dt = now_fn()
    created_at = _format_utc(now_dt)
    expires_at = _format_utc(second_dep_dt + timedelta(minutes=DEFAULT_EXPIRY_BUFFER_MIN))
    trip_id = str(uuid.uuid4())

    trip_item: dict[str, Any] = {
        "tripId": trip_id,
        "firstTrainId": first_train_id,
        "secondTrainId": second_train_id,
        "connectionStation": connection_station,
        "destination": destination,
        "email": email,
        "walkingTime": to_decimal(walking_time),
        "walkingTimeStdDev": to_decimal(DEFAULT_WALKING_TIME_SD_MIN),
        "lifecycleStatus": LifecycleStatus.ACTIVE.value,
        "createdAt": created_at,
        "expiresAt": expires_at,
        "state": RiskState.ON_TRACK.value,
        "stateVersion": to_decimal(1),
        "evaluationRevision": to_decimal(0),
        "pMiss": None,
        "connectionMargin": None,
        "suggestedAlternative": None,
        "rerouted": False,
        "lastEvaluatedAt": None,
        "lastEventTime": None,
    }

    mapping_first = {
        "trainId": first_train_id,
        "tripId": trip_id,
        "role": "FIRST",
        "connectionStation": connection_station,
        "createdAt": created_at,
        "expiresAt": expires_at,
    }
    mapping_second = {
        "trainId": second_train_id,
        "tripId": trip_id,
        "role": "SECOND",
        "connectionStation": connection_station,
        "createdAt": created_at,
        "expiresAt": expires_at,
    }

    ddb_client.transact_write_items(
        TransactItems=[
            {
                "Put": {
                    "TableName": cfg.trips_table,
                    "Item": _serialize_item(trip_item),
                    "ConditionExpression": "attribute_not_exists(tripId)",
                }
            },
            {
                "Put": {
                    "TableName": cfg.trips_by_train_table,
                    "Item": _serialize_item(mapping_first),
                }
            },
            {
                "Put": {
                    "TableName": cfg.trips_by_train_table,
                    "Item": _serialize_item(mapping_second),
                }
            },
        ]
    )

    if cfg.sns_topic_arn:
        try:
            _subscribe_email(sns_client or boto3.client("sns"), cfg.sns_topic_arn, email, trip_id)
        except Exception as exc:  # noqa: BLE001 - best-effort; the trip is already saved
            logger.warning("Best-effort email subscription failed for trip %s: %s", trip_id, exc)

    if cfg.risk_function_name:
        try:
            lambda_client.invoke(
                FunctionName=cfg.risk_function_name,
                InvocationType="Event",
                Payload=json.dumps(
                    {
                        "trigger": RiskTrigger.TRIP_CREATED.value,
                        "tripId": trip_id,
                    }
                ).encode("utf-8"),
            )
        except Exception as exc:  # noqa: BLE001 - best-effort initial evaluation
            logger.warning("Best-effort initial Risk invocation failed for trip %s: %s", trip_id, exc)

    return _response(
        201,
        {
            "tripId": trip_id,
            "state": RiskState.ON_TRACK.value,
            "lifecycleStatus": LifecycleStatus.ACTIVE.value,
        },
    )


def _handle_get_trip(
    trip_id: str,
    cfg: Config,
    ddb_resource: Any,
    now_fn: Callable[[], datetime],
) -> dict[str, Any]:
    trips_table = ddb_resource.Table(cfg.trips_table)
    resp = trips_table.get_item(Key={"tripId": trip_id})
    trip = resp.get("Item")
    if not trip:
        return _error(404, "TRIP_NOT_FOUND", f"Trip '{trip_id}' was not found")

    first_id = trip["firstTrainId"]
    second_id = trip["secondTrainId"]
    station = trip["connectionStation"]

    states = _batch_get_train_states(ddb_resource, cfg.train_state_table, [first_id, second_id])
    first_state = states.get(first_id)
    second_state = states.get(second_id)

    timetable_by_id: dict[str, dict[str, Any]] = {}
    if first_state is None or second_state is None:
        timetable_table = ddb_resource.Table(cfg.timetable_table)
        timetable_by_id = {
            item["trainId"]: item for item in _query_station_timetable(timetable_table, station)
        }

    first_expected_arrival = (
        first_state.get("expectedArrival")
        if first_state
        else timetable_by_id.get(first_id, {}).get("scheduledArrival")
    )
    second_expected_departure = (
        second_state.get("expectedDeparture")
        if second_state
        else timetable_by_id.get(second_id, {}).get("scheduledDeparture")
    )

    now_iso = _format_utc(now_fn())
    lifecycle_status = trip["lifecycleStatus"]
    if lifecycle_status == LifecycleStatus.ACTIVE.value and now_iso >= trip["expiresAt"]:
        lifecycle_status = LifecycleStatus.EXPIRED.value

    update_candidates = [
        ts
        for ts in (
            trip.get("lastEvaluatedAt"),
            first_state.get("eventTime") if first_state else None,
            second_state.get("eventTime") if second_state else None,
        )
        if ts
    ]
    last_updated_at = max(update_candidates) if update_candidates else None

    body = {
        "tripId": trip["tripId"],
        "firstTrainId": first_id,
        "secondTrainId": second_id,
        "connectionStation": station,
        "destination": trip["destination"],
        "firstTrainExpectedArrival": first_expected_arrival,
        "secondTrainExpectedDeparture": second_expected_departure,
        "walkingTime": trip["walkingTime"],
        "walkingTimeStdDev": trip["walkingTimeStdDev"],
        "connectionMargin": trip.get("connectionMargin"),
        "pMiss": trip.get("pMiss"),
        "state": trip["state"],
        "stateVersion": trip["stateVersion"],
        "lifecycleStatus": lifecycle_status,
        "rerouted": bool(trip.get("rerouted", False)),
        "suggestedAlternative": trip.get("suggestedAlternative"),
        "createdAt": trip["createdAt"],
        "expiresAt": trip["expiresAt"],
        "lastEvaluatedAt": trip.get("lastEvaluatedAt"),
        "lastUpdatedAt": last_updated_at,
    }
    return _response(200, body)


def _handle_get_trains(
    event: dict[str, Any],
    cfg: Config,
    ddb_resource: Any,
) -> dict[str, Any]:
    query_params = event.get("queryStringParameters") or {}
    station = query_params.get("station")
    timetable_table = ddb_resource.Table(cfg.timetable_table)

    if isinstance(station, str) and station.strip():
        entries = _query_station_timetable(timetable_table, station.strip())
    else:
        entries = _scan_timetable(timetable_table)

    states = _batch_get_train_states(
        ddb_resource,
        cfg.train_state_table,
        [item["trainId"] for item in entries if "trainId" in item],
    )

    trains: list[dict[str, Any]] = []
    for entry in entries:
        tid = entry["trainId"]
        state = states.get(tid)
        trains.append(
            {
                "trainId": tid,
                "station": entry["station"],
                "origin": entry["origin"],
                "destination": entry["destination"],
                "scheduledArrival": entry["scheduledArrival"],
                "scheduledDeparture": entry["scheduledDeparture"],
                "platform": state.get("platform", entry["platform"]) if state else entry["platform"],
                "serviceDate": entry["serviceDate"],
                "expectedArrival": (
                    state.get("expectedArrival", entry["scheduledArrival"])
                    if state
                    else entry["scheduledArrival"]
                ),
                "expectedDeparture": (
                    state.get("expectedDeparture", entry["scheduledDeparture"])
                    if state
                    else entry["scheduledDeparture"]
                ),
                "lastEventTime": state.get("eventTime") if state else None,
            }
        )

    trains.sort(key=lambda item: (item["scheduledDeparture"], item["trainId"]))
    return _response(200, {"trains": trains, "count": len(trains)})


def _handle_patch_trip_status(
    trip_id: str,
    event: dict[str, Any],
    cfg: Config,
    ddb_resource: Any,
) -> dict[str, Any]:
    try:
        payload = _parse_json_body(event)
        target_status = _require_non_empty_str(payload, "lifecycleStatus")
    except ValueError as exc:
        return _error(400, "VALIDATION_ERROR", str(exc))

    if target_status not in _ALLOWED_PATCH_STATUSES:
        return _error(
            400,
            "VALIDATION_ERROR",
            f"lifecycleStatus must be one of {sorted(_ALLOWED_PATCH_STATUSES)}",
        )

    trips_table = ddb_resource.Table(cfg.trips_table)
    try:
        trips_table.update_item(
            Key={"tripId": trip_id},
            UpdateExpression="SET lifecycleStatus = :status",
            ConditionExpression="attribute_exists(tripId)",
            ExpressionAttributeValues={":status": target_status},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return _error(404, "TRIP_NOT_FOUND", f"Trip '{trip_id}' was not found")
        raise

    return _response(200, {"tripId": trip_id, "lifecycleStatus": target_status})


def _extract_trip_id(event: dict[str, Any]) -> str | None:
    path_params = event.get("pathParameters") or {}
    if isinstance(path_params, dict) and path_params.get("tripId"):
        return str(path_params["tripId"]).strip()
    path = (event.get("path") or "").strip("/")
    parts = path.split("/")
    if len(parts) >= 2 and parts[0] == "trips" and parts[1]:
        return parts[1]
    return None


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    *,
    ddb_resource: Any = None,
    ddb_client: Any = None,
    lambda_client: Any = None,
    sns_client: Any = None,
    now_fn: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Handle API Gateway requests for /trips and /trains.

    SAM handler path: trip.handler.lambda_handler
    """
    method = (event.get("httpMethod") or "").upper()
    if method == "OPTIONS":
        return _response(200, {})

    resource = event.get("resource") or event.get("path") or ""
    cfg = Config.from_env()
    ddb_resource = ddb_resource or boto3.resource("dynamodb")
    ddb_client = ddb_client or boto3.client("dynamodb")
    lambda_client = lambda_client or boto3.client("lambda")

    try:
        if method == "POST" and resource.rstrip("/") == "/trips":
            return _handle_post_trips(
                event, cfg, ddb_resource, ddb_client, lambda_client, now_fn, sns_client
            )

        if method == "GET" and resource.rstrip("/") == "/trains":
            return _handle_get_trains(event, cfg, ddb_resource)

        if method == "GET" and (
            resource == "/trips/{tripId}" or re.fullmatch(r"/trips/[^/]+", resource)
        ):
            trip_id = _extract_trip_id(event)
            if not trip_id:
                return _error(400, "VALIDATION_ERROR", "Missing tripId path parameter")
            return _handle_get_trip(trip_id, cfg, ddb_resource, now_fn)

        if method == "PATCH" and (
            resource == "/trips/{tripId}/status" or re.fullmatch(r"/trips/[^/]+/status", resource)
        ):
            trip_id = _extract_trip_id(event)
            if not trip_id:
                return _error(400, "VALIDATION_ERROR", "Missing tripId path parameter")
            return _handle_patch_trip_status(trip_id, event, cfg, ddb_resource)

        return _error(404, "NOT_FOUND", f"Unsupported route: {method} {resource}")
    except Exception as exc:  # noqa: BLE001 - top-level API Gateway error boundary
        logger.exception("Unhandled error in Trip Lambda: %s", exc)
        return _error(500, "INTERNAL_ERROR", "Internal server error")
