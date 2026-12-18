"""Unit tests for Trip API Lambda (owned by Lavanya)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from common.contracts import make_departure_train_key
from trip.handler import lambda_handler


def _create_tables(ddb: boto3.resources.base.ServiceResource) -> None:
    ddb.create_table(
        TableName="fogmode-timetable",
        KeySchema=[
            {"AttributeName": "station", "KeyType": "HASH"},
            {"AttributeName": "departureTrainKey", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "station", "AttributeType": "S"},
            {"AttributeName": "departureTrainKey", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    ddb.create_table(
        TableName="fogmode-train-state",
        KeySchema=[{"AttributeName": "trainId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "trainId", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    ddb.create_table(
        TableName="fogmode-trips",
        KeySchema=[{"AttributeName": "tripId", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "tripId", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    ddb.create_table(
        TableName="fogmode-trips-by-train",
        KeySchema=[
            {"AttributeName": "trainId", "KeyType": "HASH"},
            {"AttributeName": "tripId", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "trainId", "AttributeType": "S"},
            {"AttributeName": "tripId", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )


def _seed_sample_timetable(ddb: boto3.resources.base.ServiceResource) -> None:
    table = ddb.Table("fogmode-timetable")
    services = [
        {
            "station": "CENTRAL",
            "trainId": "T101",
            "scheduledArrival": "2026-12-16T08:50:00Z",
            "scheduledDeparture": "2026-12-16T08:55:00Z",
            "origin": "WESTPORT",
            "destination": "CENTRAL",
            "platform": "2",
            "serviceDate": "2026-12-16",
        },
        {
            "station": "CENTRAL",
            "trainId": "T102",
            "scheduledArrival": "2026-12-16T09:05:00Z",
            "scheduledDeparture": "2026-12-16T09:10:00Z",
            "origin": "CENTRAL",
            "destination": "NORTHGATE",
            "platform": "4",
            "serviceDate": "2026-12-16",
        },
        {
            "station": "NORTHGATE",
            "trainId": "T201",
            "scheduledArrival": "2026-12-16T10:00:00Z",
            "scheduledDeparture": "2026-12-16T10:05:00Z",
            "origin": "CENTRAL",
            "destination": "EASTBAY",
            "platform": "1",
            "serviceDate": "2026-12-16",
        },
    ]
    for svc in services:
        svc["departureTrainKey"] = make_departure_train_key(svc["scheduledDeparture"], svc["trainId"])
        table.put_item(Item=svc)


@mock_aws
def test_post_trips_creates_trip_and_reverse_mappings_atomically() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_tables(ddb)
    _seed_sample_timetable(ddb)

    mock_lambda = MagicMock()
    fixed_now = lambda: datetime(2026, 12, 16, 8, 0, 0, tzinfo=timezone.utc)

    event = {
        "httpMethod": "POST",
        "resource": "/trips",
        "body": json.dumps(
            {
                "firstTrainId": "T101",
                "secondTrainId": "T102",
                "connectionStation": "CENTRAL",
                "destination": "NORTHGATE",
                "email": "passenger@example.com",
                "walkingTime": 6,
            }
        ),
    }

    resp = lambda_handler(event, None, lambda_client=mock_lambda, now_fn=fixed_now)
    assert resp["statusCode"] == 201
    assert resp["headers"]["Access-Control-Allow-Origin"] == "*"

    body = json.loads(resp["body"])
    trip_id = body["tripId"]
    assert body["state"] == "ON_TRACK"
    assert body["lifecycleStatus"] == "ACTIVE"

    trip = ddb.Table("fogmode-trips").get_item(Key={"tripId": trip_id})["Item"]
    assert trip["email"] == "passenger@example.com"
    assert trip["walkingTime"] == Decimal("6")
    assert trip["walkingTimeStdDev"] == Decimal("2")
    assert trip["stateVersion"] == Decimal("1")
    assert trip["evaluationRevision"] == Decimal("0")
    assert trip["pMiss"] is None
    assert trip["expiresAt"] == "2026-12-16T10:10:00Z"

    map1 = ddb.Table("fogmode-trips-by-train").get_item(Key={"trainId": "T101", "tripId": trip_id})["Item"]
    map2 = ddb.Table("fogmode-trips-by-train").get_item(Key={"trainId": "T102", "tripId": trip_id})["Item"]
    assert map1["role"] == "FIRST"
    assert map2["role"] == "SECOND"

    mock_lambda.invoke.assert_called_once()
    call_kwargs = mock_lambda.invoke.call_args.kwargs
    assert call_kwargs["FunctionName"] == "fogmode-risk-fn"
    assert call_kwargs["InvocationType"] == "Event"
    assert json.loads(call_kwargs["Payload"].decode("utf-8")) == {
        "trigger": "TRIP_CREATED",
        "tripId": trip_id,
    }


@mock_aws
@pytest.mark.parametrize(
    ("payload_overrides", "expected_status"),
    [
        ({"firstTrainId": "T102", "secondTrainId": "T102"}, 400),
        ({"email": "not-an-email"}, 400),
        ({"walkingTime": -1}, 400),
        ({"walkingTime": True}, 400),
        ({"destination": "WRONG_DEST"}, 400),
        ({"firstTrainId": "T999"}, 404),
        ({"secondTrainId": "T999"}, 404),
        ({"firstTrainId": "T102", "secondTrainId": "T101"}, 400),
    ],
)
def test_post_trips_validation_errors(
    payload_overrides: dict[str, object],
    expected_status: int,
) -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_tables(ddb)
    _seed_sample_timetable(ddb)

    base = {
        "firstTrainId": "T101",
        "secondTrainId": "T102",
        "connectionStation": "CENTRAL",
        "destination": "NORTHGATE",
        "email": "passenger@example.com",
    }
    base.update(payload_overrides)

    resp = lambda_handler(
        {"httpMethod": "POST", "resource": "/trips", "body": json.dumps(base)},
        None,
        lambda_client=MagicMock(),
    )
    assert resp["statusCode"] == expected_status
    assert "error" in json.loads(resp["body"])


@mock_aws
def test_get_trip_omits_email_and_reflects_train_state_and_expiry() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_tables(ddb)
    _seed_sample_timetable(ddb)

    create_resp = lambda_handler(
        {
            "httpMethod": "POST",
            "resource": "/trips",
            "body": json.dumps(
                {
                    "firstTrainId": "T101",
                    "secondTrainId": "T102",
                    "connectionStation": "CENTRAL",
                    "destination": "NORTHGATE",
                    "email": "secret@example.com",
                }
            ),
        },
        None,
        lambda_client=MagicMock(),
        now_fn=lambda: datetime(2026, 12, 16, 8, 0, 0, tzinfo=timezone.utc),
    )
    trip_id = json.loads(create_resp["body"])["tripId"]

    # Simulate Risk update and TrainState update
    ddb.Table("fogmode-train-state").put_item(
        Item={
            "trainId": "T101",
            "expectedArrival": "2026-12-16T09:02:00Z",
            "expectedDeparture": "2026-12-16T09:05:00Z",
            "platform": "2",
            "eventTime": "2026-12-16T08:50:00Z",
            "eventId": "evt-1",
        }
    )
    ddb.Table("fogmode-trips").update_item(
        Key={"tripId": trip_id},
        UpdateExpression="SET #s = :s, stateVersion = :sv, pMiss = :pm, connectionMargin = :cm, lastEvaluatedAt = :le",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues={
            ":s": "AT_RISK",
            ":sv": Decimal("2"),
            ":pm": Decimal("0.42"),
            ":cm": Decimal("3"),
            ":le": "2026-12-16T08:50:02Z",
        },
    )

    get_resp = lambda_handler(
        {
            "httpMethod": "GET",
            "resource": "/trips/{tripId}",
            "pathParameters": {"tripId": trip_id},
        },
        None,
        now_fn=lambda: datetime(2026, 12, 16, 8, 51, 0, tzinfo=timezone.utc),
    )
    assert get_resp["statusCode"] == 200
    body = json.loads(get_resp["body"])
    assert "email" not in body
    assert body["state"] == "AT_RISK"
    assert body["stateVersion"] == 2
    assert body["pMiss"] == pytest.approx(0.42)
    assert body["connectionMargin"] == 3
    assert body["firstTrainExpectedArrival"] == "2026-12-16T09:02:00Z"
    assert body["secondTrainExpectedDeparture"] == "2026-12-16T09:10:00Z"
    assert body["lifecycleStatus"] == "ACTIVE"
    assert body["lastUpdatedAt"] == "2026-12-16T08:50:02Z"

    # Past expiresAt -> reports EXPIRED
    expired_resp = lambda_handler(
        {
            "httpMethod": "GET",
            "resource": "/trips/{tripId}",
            "pathParameters": {"tripId": trip_id},
        },
        None,
        now_fn=lambda: datetime(2026, 12, 16, 10, 15, 0, tzinfo=timezone.utc),
    )
    assert expired_resp["statusCode"] == 200
    assert json.loads(expired_resp["body"])["lifecycleStatus"] == "EXPIRED"


@mock_aws
def test_get_trains_and_patch_trip_status() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_tables(ddb)
    _seed_sample_timetable(ddb)

    ddb.Table("fogmode-train-state").put_item(
        Item={
            "trainId": "T101",
            "expectedArrival": "2026-12-16T08:58:00Z",
            "expectedDeparture": "2026-12-16T09:02:00Z",
            "platform": "5",
            "eventTime": "2026-12-16T08:45:00Z",
            "eventId": "evt-1",
        }
    )

    all_resp = lambda_handler({"httpMethod": "GET", "resource": "/trains"}, None)
    assert all_resp["statusCode"] == 200
    all_body = json.loads(all_resp["body"])
    assert all_body["count"] == 3
    assert [t["trainId"] for t in all_body["trains"]] == ["T101", "T102", "T201"]
    assert all_body["trains"][0]["expectedArrival"] == "2026-12-16T08:58:00Z"
    assert all_body["trains"][0]["platform"] == "5"
    assert all_body["trains"][1]["lastEventTime"] is None

    filtered_resp = lambda_handler(
        {
            "httpMethod": "GET",
            "resource": "/trains",
            "queryStringParameters": {"station": "CENTRAL"},
        },
        None,
    )
    filtered_body = json.loads(filtered_resp["body"])
    assert filtered_body["count"] == 2

    # Create trip and PATCH status to STOPPED
    create_resp = lambda_handler(
        {
            "httpMethod": "POST",
            "resource": "/trips",
            "body": json.dumps(
                {
                    "firstTrainId": "T101",
                    "secondTrainId": "T102",
                    "connectionStation": "CENTRAL",
                    "destination": "NORTHGATE",
                    "email": "user@example.com",
                }
            ),
        },
        None,
        lambda_client=MagicMock(),
    )
    trip_id = json.loads(create_resp["body"])["tripId"]

    patch_resp = lambda_handler(
        {
            "httpMethod": "PATCH",
            "resource": "/trips/{tripId}/status",
            "pathParameters": {"tripId": trip_id},
            "body": json.dumps({"lifecycleStatus": "STOPPED"}),
        },
        None,
    )
    assert patch_resp["statusCode"] == 200
    assert json.loads(patch_resp["body"]) == {"tripId": trip_id, "lifecycleStatus": "STOPPED"}

    missing_patch = lambda_handler(
        {
            "httpMethod": "PATCH",
            "resource": "/trips/{tripId}/status",
            "pathParameters": {"tripId": "missing-id"},
            "body": json.dumps({"lifecycleStatus": "COMPLETED"}),
        },
        None,
    )
    assert missing_patch["statusCode"] == 404


# --- Email subscription on POST /trips ------------------------------------------------

TOPIC_ARN = "arn:aws:sns:us-east-1:123456789012:fogmode-alerts"
FIXED_NOW = lambda: datetime(2026, 12, 16, 8, 0, 0, tzinfo=timezone.utc)  # noqa: E731


def _post_trip(email: str = "passenger@example.com", **clients):
    event = {
        "httpMethod": "POST",
        "resource": "/trips",
        "body": json.dumps(
            {
                "firstTrainId": "T101",
                "secondTrainId": "T102",
                "connectionStation": "CENTRAL",
                "destination": "NORTHGATE",
                "email": email,
            }
        ),
    }
    return lambda_handler(event, None, lambda_client=MagicMock(), now_fn=FIXED_NOW, **clients)


def _filter_for(sns, email: str) -> dict:
    subs = sns.list_subscriptions_by_topic(TopicArn=TOPIC_ARN)["Subscriptions"]
    (sub,) = [s for s in subs if s["Endpoint"] == email]
    attrs = sns.get_subscription_attributes(SubscriptionArn=sub["SubscriptionArn"])["Attributes"]
    return {"policy": json.loads(attrs["FilterPolicy"]), "scope": attrs.get("FilterPolicyScope")}


@mock_aws
def test_post_trips_subscribes_email_with_trip_filter() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_tables(ddb)
    _seed_sample_timetable(ddb)
    sns = boto3.client("sns", region_name="us-east-1")
    sns.create_topic(Name="fogmode-alerts")

    resp = _post_trip(sns_client=sns)

    assert resp["statusCode"] == 201
    trip_id = json.loads(resp["body"])["tripId"]
    assert _filter_for(sns, "passenger@example.com") == {
        "policy": {"tripId": [trip_id]},
        "scope": "MessageAttributes",
    }


@mock_aws
def test_second_trip_with_same_email_is_added_to_the_filter() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_tables(ddb)
    _seed_sample_timetable(ddb)
    sns = boto3.client("sns", region_name="us-east-1")
    sns.create_topic(Name="fogmode-alerts")

    first = json.loads(_post_trip(sns_client=sns)["body"])["tripId"]
    second = json.loads(_post_trip(sns_client=sns)["body"])["tripId"]

    subs = sns.list_subscriptions_by_topic(TopicArn=TOPIC_ARN)["Subscriptions"]
    assert len(subs) == 1  # one subscription per email, covering both trips
    assert _filter_for(sns, "passenger@example.com")["policy"] == {"tripId": [first, second]}


@mock_aws
def test_already_exists_error_updates_existing_subscription() -> None:
    """Another request subscribes the same email between our lookup and our subscribe."""
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_tables(ddb)
    _seed_sample_timetable(ddb)
    sub_arn = TOPIC_ARN + ":abc"
    sns = MagicMock()
    sns.subscribe.side_effect = ClientError(
        {"Error": {"Code": "InvalidParameter", "Message": "Subscription already exists with different attributes"}},
        "Subscribe",
    )
    sns.get_paginator.return_value.paginate.side_effect = [
        [{"Subscriptions": []}],
        [{"Subscriptions": [{"Protocol": "email", "Endpoint": "Passenger@Example.com", "SubscriptionArn": sub_arn}]}],
    ]
    sns.get_subscription_attributes.return_value = {
        "Attributes": {"FilterPolicy": json.dumps({"tripId": ["old-trip"]}), "FilterPolicyScope": "MessageAttributes"}
    }

    resp = _post_trip(sns_client=sns)

    assert resp["statusCode"] == 201
    trip_id = json.loads(resp["body"])["tripId"]
    sns.set_subscription_attributes.assert_called_once_with(
        SubscriptionArn=sub_arn,
        AttributeName="FilterPolicy",
        AttributeValue=json.dumps({"tripId": ["old-trip", trip_id]}),
    )


@mock_aws
def test_unconfirmed_existing_subscription_is_left_alone() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_tables(ddb)
    _seed_sample_timetable(ddb)
    sns = MagicMock()
    sns.get_paginator.return_value.paginate.return_value = [
        {"Subscriptions": [{"Protocol": "email", "Endpoint": "passenger@example.com", "SubscriptionArn": "PendingConfirmation"}]}
    ]

    resp = _post_trip(sns_client=sns)

    assert resp["statusCode"] == 201
    sns.subscribe.assert_not_called()  # would replace the earlier trip's filter
    sns.set_subscription_attributes.assert_not_called()


@mock_aws
def test_subscription_failure_does_not_fail_trip_creation() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    _create_tables(ddb)
    _seed_sample_timetable(ddb)
    sns = MagicMock()
    sns.subscribe.side_effect = ClientError(
        {"Error": {"Code": "AuthorizationError", "Message": "not allowed"}}, "Subscribe"
    )

    resp = _post_trip(sns_client=sns)

    assert resp["statusCode"] == 201
    trip_id = json.loads(resp["body"])["tripId"]
    assert ddb.Table("fogmode-trips").get_item(Key={"tripId": trip_id})["Item"]["email"] == "passenger@example.com"
