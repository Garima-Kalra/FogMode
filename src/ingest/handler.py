"""Train update ingestion Lambda handler (owned by Lavanya)."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable

import boto3
from botocore.exceptions import ClientError

from common.config import Config
from common.contracts import (
    EVENT_DETAIL_TYPE,
    EVENT_SOURCE,
    UTC_TIMESTAMP_FORMAT,
    RiskTrigger,
    normalize_utc_timestamp,
    parse_utc_timestamp,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _require_str(detail: dict[str, Any], field: str) -> str:
    value = detail.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Event detail field '{field}' must be a non-empty string")
    return value.strip()


def _validate_and_normalize(event: dict[str, Any]) -> dict[str, str]:
    if not isinstance(event, dict):
        raise ValueError("Event must be a JSON object")

    source = event.get("source")
    detail_type = event.get("detail-type")
    if source != EVENT_SOURCE or detail_type != EVENT_DETAIL_TYPE:
        raise ValueError(
            f"Unsupported EventBridge envelope: source={source!r}, detail-type={detail_type!r}"
        )

    detail = event.get("detail")
    if not isinstance(detail, dict):
        raise ValueError("Event 'detail' must be an object")

    event_id = _require_str(detail, "eventId")
    train_id = _require_str(detail, "trainId")
    platform = _require_str(detail, "platform")
    event_time = normalize_utc_timestamp(_require_str(detail, "eventTime"))
    expected_arrival = normalize_utc_timestamp(_require_str(detail, "expectedArrival"))
    expected_departure = normalize_utc_timestamp(_require_str(detail, "expectedDeparture"))

    if parse_utc_timestamp(expected_arrival) > parse_utc_timestamp(expected_departure):
        raise ValueError("expectedArrival must not be after expectedDeparture")

    return {
        "eventId": event_id,
        "trainId": train_id,
        "platform": platform,
        "eventTime": event_time,
        "expectedArrival": expected_arrival,
        "expectedDeparture": expected_departure,
    }


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    *,
    ddb_resource: Any = None,
    lambda_client: Any = None,
    now_fn: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Handle EventBridge TrainUpdate events and invoke Risk Lambda asynchronously.

    SAM handler path: ingest.handler.lambda_handler

    Failure note:
    If DynamoDB PutItem succeeds and the subsequent asynchronous Lambda.Invoke fails,
    retrying this same event will hit ConditionalCheckFailedException because
    TrainState already holds eventTime. The 1-minute EventBridge Scheduler periodic
    check provides eventual catch-up evaluation for affected active trips.
    """
    normalized = _validate_and_normalize(event)

    cfg = Config.from_env()
    ddb_resource = ddb_resource or boto3.resource("dynamodb")
    lambda_client = lambda_client or boto3.client("lambda")

    train_state_table = ddb_resource.Table(cfg.train_state_table)
    item = {
        "trainId": normalized["trainId"],
        "expectedArrival": normalized["expectedArrival"],
        "expectedDeparture": normalized["expectedDeparture"],
        "platform": normalized["platform"],
        "eventTime": normalized["eventTime"],
        "eventId": normalized["eventId"],
        "updatedAt": now_fn().astimezone(timezone.utc).strftime(UTC_TIMESTAMP_FORMAT),
    }

    try:
        train_state_table.put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(eventTime) OR eventTime < :eventTime",
            ExpressionAttributeValues={":eventTime": normalized["eventTime"]},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            logger.info(
                "Ignored duplicate or stale TrainUpdate for trainId=%s eventId=%s eventTime=%s",
                normalized["trainId"],
                normalized["eventId"],
                normalized["eventTime"],
            )
            return {
                "status": "IGNORED_STALE_OR_DUPLICATE",
                "trainId": normalized["trainId"],
                "eventId": normalized["eventId"],
                "eventTime": normalized["eventTime"],
            }
        raise

    risk_payload = {
        "trigger": RiskTrigger.TRAIN_UPDATE.value,
        "trainId": normalized["trainId"],
        "eventId": normalized["eventId"],
        "eventTime": normalized["eventTime"],
    }

    if cfg.risk_function_name:
        resp = lambda_client.invoke(
            FunctionName=cfg.risk_function_name,
            InvocationType="Event",
            Payload=json.dumps(risk_payload).encode("utf-8"),
        )
        status_code = resp.get("StatusCode", 202)
        if status_code >= 400:
            raise RuntimeError(
                f"Risk Lambda async invocation failed with status {status_code}"
            )

    return {
        "status": "ACCEPTED",
        "trainId": normalized["trainId"],
        "eventId": normalized["eventId"],
        "eventTime": normalized["eventTime"],
    }
