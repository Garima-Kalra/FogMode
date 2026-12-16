"""Unit tests for Ingest Lambda (owned by Lavanya)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.stub import Stubber
from moto import mock_aws

from ingest.handler import lambda_handler


def _create_train_state_table(ddb: boto3.resources.base.ServiceResource) -> None:
    ddb.create_table(
        TableName="fogmode-train-state",
        KeySchema=[{"AttributeName": "trainId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "trainId", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )


def _make_event(
    *,
    event_id: str = "evt101",
    train_id: str = "T101",
    event_time: str = "2026-12-16T04:00:00Z",
    expected_arrival: str = "2026-12-16T08:55:00Z",
    expected_departure: str = "2026-12-16T09:00:00Z",
    platform: str = "2",
    source: str = "fogmode.feed",
    detail_type: str = "TrainUpdate",
) -> dict[str, object]:
    return {
        "source": source,
        "detail-type": detail_type,
        "detail": {
            "eventId": event_id,
            "trainId": train_id,
            "eventTime": event_time,
            "expectedArrival": expected_arrival,
            "expectedDeparture": expected_departure,
            "platform": platform,
        },
    }


@mock_aws
def test_ingest_accepts_new_update_and_invokes_risk_with_exact_contract() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_train_state_table(ddb)

    raw_lambda = boto3.client("lambda", region_name="us-east-1")
    stubber = Stubber(raw_lambda)
    expected_payload = json.dumps(
        {
            "trigger": "TRAIN_UPDATE",
            "trainId": "T101",
            "eventId": "evt101",
            "eventTime": "2026-12-16T04:00:00Z",
        }
    ).encode("utf-8")
    stubber.add_response(
        "invoke",
        {"StatusCode": 202},
        {
            "FunctionName": "fogmode-risk-fn",
            "InvocationType": "Event",
            "Payload": expected_payload,
        },
    )

    with stubber:
        result = lambda_handler(
            _make_event(),
            None,
            lambda_client=raw_lambda,
            now_fn=lambda: datetime(2026, 12, 16, 4, 0, 1, tzinfo=timezone.utc),
        )

    assert result["status"] == "ACCEPTED"
    stored = ddb.Table("fogmode-train-state").get_item(Key={"trainId": "T101"})["Item"]
    assert stored["eventId"] == "evt101"
    assert stored["eventTime"] == "2026-12-16T04:00:00Z"
    assert stored["expectedArrival"] == "2026-12-16T08:55:00Z"
    assert stored["platform"] == "2"


@mock_aws
def test_ingest_ignores_duplicate_and_older_events_without_invoking_risk() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_train_state_table(ddb)
    mock_lambda = MagicMock()
    mock_lambda.invoke.return_value = {"StatusCode": 202}

    # Initial accepted event at 04:05:00Z
    first = lambda_handler(
        _make_event(event_id="evt-2", event_time="2026-12-16T04:05:00Z", platform="3"),
        None,
        lambda_client=mock_lambda,
    )
    assert first["status"] == "ACCEPTED"
    assert mock_lambda.invoke.call_count == 1

    # Duplicate timestamp -> ignored, no Risk invocation
    dup = lambda_handler(
        _make_event(event_id="evt-2-dup", event_time="2026-12-16T04:05:00Z", platform="9"),
        None,
        lambda_client=mock_lambda,
    )
    assert dup["status"] == "IGNORED_STALE_OR_DUPLICATE"
    assert mock_lambda.invoke.call_count == 1

    # Older timestamp -> ignored, no overwrite, no Risk invocation
    stale = lambda_handler(
        _make_event(event_id="evt-1-old", event_time="2026-12-16T04:02:00Z", platform="1"),
        None,
        lambda_client=mock_lambda,
    )
    assert stale["status"] == "IGNORED_STALE_OR_DUPLICATE"
    assert mock_lambda.invoke.call_count == 1

    stored = ddb.Table("fogmode-train-state").get_item(Key={"trainId": "T101"})["Item"]
    assert stored["eventId"] == "evt-2"
    assert stored["platform"] == "3"

    # Newer timestamp with +05:30 offset normalizes to UTC 04:10:00Z and overwrites
    newer = lambda_handler(
        _make_event(
            event_id="evt-3",
            event_time="2026-12-16T09:40:00+05:30",
            expected_arrival="2026-12-16T09:05:00Z",
            expected_departure="2026-12-16T09:10:00Z",
            platform="4",
        ),
        None,
        lambda_client=mock_lambda,
    )
    assert newer["status"] == "ACCEPTED"
    assert newer["eventTime"] == "2026-12-16T04:10:00Z"
    assert mock_lambda.invoke.call_count == 2


@mock_aws
@pytest.mark.parametrize(
    "bad_event",
    [
        _make_event(source="wrong.source"),
        _make_event(detail_type="WrongType"),
        _make_event(event_id=""),
        _make_event(event_time="2026-12-16T04:00:00"),  # naive timestamp rejected
        _make_event(
            expected_arrival="2026-12-16T09:10:00Z",
            expected_departure="2026-12-16T09:00:00Z",
        ),
    ],
)
def test_ingest_rejects_invalid_events_without_side_effects(bad_event: dict[str, object]) -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_train_state_table(ddb)
    mock_lambda = MagicMock()

    with pytest.raises(ValueError):
        lambda_handler(bad_event, None, lambda_client=mock_lambda)

    mock_lambda.invoke.assert_not_called()
    assert ddb.Table("fogmode-train-state").scan()["Count"] == 0
