"""Alert Lambda: sends one email per risk state change (owned by Garima).

Deduplication is best effort, NOT exactly once. Each alert has a deterministic key, and
AlertLog records its progress:

    (no row) -> SENDING -> SENT      normal path
                SENDING -> FAILED    SNS rejected it, so it is safe to retry
                SENDING (old)        we crashed or lost SNS's reply, so we cannot know
                                     whether it was sent; we resend, because a repeated
                                     warning is better than a missing one
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from alert.message import build_body, build_subject
from common.config import Config
from common.contracts import (
    UTC_TIMESTAMP_FORMAT,
    AlertStatus,
    make_alert_key,
    parse_utc_timestamp,
    to_decimal,
)

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

# Longer than the Lambda timeout (15 s), so an older SENDING row has no live owner.
# Shorter than Lambda's first async retry delay (about 1 minute), so that retry can take over.
STALE_SENDING_SEC = 30


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _is_condition_failure(exc: ClientError) -> bool:
    return exc.response["Error"]["Code"] == "ConditionalCheckFailedException"


def _claim(table: Any, alert: dict[str, Any], key: str, now: datetime) -> str | None:
    """Try to become the one sender of this alert. Return None on success, else why not."""
    now_iso = now.strftime(UTC_TIMESTAMP_FORMAT)
    try:
        table.put_item(
            Item={
                "alertKey": key,
                "tripId": alert["tripId"],
                "stateVersion": to_decimal(alert["stateVersion"]),
                "newState": alert["newState"],
                "status": AlertStatus.SENDING.value,
                "createdAt": now_iso,
                "sentAt": None,
                "snsMessageId": None,
                "errorMessage": None,
            },
            ConditionExpression="attribute_not_exists(alertKey)",
        )
        return None
    except ClientError as exc:
        if not _is_condition_failure(exc):
            raise

    row = table.get_item(Key={"alertKey": key}, ConsistentRead=True)["Item"]
    if row["status"] == AlertStatus.SENT.value:
        return "DUPLICATE"
    age = now - parse_utc_timestamp(row["createdAt"])
    if row["status"] == AlertStatus.SENDING.value and age <= timedelta(seconds=STALE_SENDING_SEC):
        return "IN_PROGRESS"

    # Take over. If two retries race, only one still sees the row exactly as we read it.
    # createdAt is reset so it marks the start of the current attempt.
    try:
        table.update_item(
            Key={"alertKey": key},
            UpdateExpression="SET #status = :sending, createdAt = :now, errorMessage = :none",
            ConditionExpression="#status = :seen_status AND createdAt = :seen_created",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":sending": AlertStatus.SENDING.value,
                ":now": now_iso,
                ":none": None,
                ":seen_status": row["status"],
                ":seen_created": row["createdAt"],
            },
        )
        return None
    except ClientError as exc:
        if _is_condition_failure(exc):
            return "IN_PROGRESS"
        raise


def _finish(table: Any, key: str, status: AlertStatus, **fields: Any) -> None:
    names = {"#status": "status"}
    values: dict[str, Any] = {":status": status.value}
    assignments = ["#status = :status"]
    for name, value in fields.items():
        assignments.append(f"{name} = :{name}")
        values[f":{name}"] = value
    table.update_item(
        Key={"alertKey": key},
        UpdateExpression="SET " + ", ".join(assignments),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def lambda_handler(
    event: dict[str, Any],
    context: Any,
    *,
    ddb_resource: Any = None,
    sns_client: Any = None,
    now_fn: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Handle state transition notifications via AlertLog and SNS.

    SAM handler path: alert.handler.lambda_handler
    """
    # Build the email first: a malformed event can never succeed, so retrying is pointless.
    try:
        key = make_alert_key(event["tripId"], event["newState"], int(event["stateVersion"]))
        subject, body = build_subject(event), build_body(event)
    except (KeyError, TypeError, ValueError):
        logger.exception("Ignored malformed alert event")
        return {"status": "IGNORED"}

    cfg = Config.from_env()
    table = (ddb_resource or boto3.resource("dynamodb")).Table(cfg.alert_log_table)
    sns = sns_client or boto3.client("sns")

    not_claimed = _claim(table, event, key, now_fn().astimezone(timezone.utc))
    if not_claimed:
        logger.info("Skipped alert %s: %s", key, not_claimed)
        return {"status": not_claimed, "alertKey": key}

    try:
        response = sns.publish(
            TopicArn=cfg.sns_topic_arn,
            Subject=subject,
            Message=body,
            # Subscriptions filter on tripId, so passengers only get their own alerts.
            MessageAttributes={"tripId": {"DataType": "String", "StringValue": event["tripId"]}},
        )
    except ClientError as exc:
        # SNS answered with an error: not sent. Raise so that Lambda retries.
        _finish(table, key, AlertStatus.FAILED, errorMessage=str(exc)[:500])
        raise
    except BotoCoreError:
        # No usable answer, such as a timeout: it may have been sent. Leave it as SENDING.
        logger.exception("Unknown SNS outcome for %s", key)
        raise

    try:
        _finish(
            table,
            key,
            AlertStatus.SENT,
            sentAt=now_fn().astimezone(timezone.utc).strftime(UTC_TIMESTAMP_FORMAT),
            snsMessageId=response["MessageId"],
        )
    except (ClientError, BotoCoreError):
        # The email is out. Raising would make Lambda retry and send it again.
        logger.exception("Sent %s but could not record it", key)
    return {"status": "SENT", "alertKey": key}
