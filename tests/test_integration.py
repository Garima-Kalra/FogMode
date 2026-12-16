"""Platform integration tests across Timetable, Trip API, Simulator, and Ingest (owned by Lavanya)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock

import boto3
from moto import mock_aws

from ingest.handler import lambda_handler as ingest_handler
from scripts.seed_timetable import seed_timetable
from simulator.replay import SCENARIOS, generate_scenario_events, send_events
from trip.handler import lambda_handler as trip_handler


def _provision_platform_tables(ddb: boto3.resources.base.ServiceResource) -> None:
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


@mock_aws
def test_end_to_end_platform_flow_with_mocked_risk() -> None:
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    events_client = boto3.client("events", region_name="us-east-1")
    _provision_platform_tables(ddb)
    events_client.create_event_bus(Name="fogmode-bus")

    # 1. Seed 12 fictional timetable services
    seeded = seed_timetable("fogmode-timetable", service_date="2026-12-16", ddb_resource=ddb)
    assert len(seeded) == 12

    # 2. List trains via Trip API
    trains_resp = trip_handler(
        {"httpMethod": "GET", "resource": "/trains", "queryStringParameters": {"station": "CENTRAL"}},
        None,
    )
    assert trains_resp["statusCode"] == 200
    assert json.loads(trains_resp["body"])["count"] == 12

    # 3. Register trip via POST /trips (Risk Lambda mocked)
    mock_risk_lambda = MagicMock()
    mock_risk_lambda.invoke.return_value = {"StatusCode": 202}
    create_resp = trip_handler(
        {
            "httpMethod": "POST",
            "resource": "/trips",
            "body": json.dumps(
                {
                    "firstTrainId": "T101",
                    "secondTrainId": "T102",
                    "connectionStation": "CENTRAL",
                    "destination": "NORTHGATE",
                    "email": "lavanya@example.com",
                    "walkingTime": 5,
                }
            ),
        },
        None,
        lambda_client=mock_risk_lambda,
        now_fn=lambda: datetime(2026, 12, 16, 8, 0, 0, tzinfo=timezone.utc),
    )
    assert create_resp["statusCode"] == 201
    trip_id = json.loads(create_resp["body"])["tripId"]
    assert mock_risk_lambda.invoke.call_count == 1

    # 4. Generate mixed simulator events, publish to mocked EventBridge, and process via Ingest
    sim_events = generate_scenario_events("mixed", service_date="2026-12-16", seed=7)
    pub_summary = send_events(
        sim_events,
        event_bus_name="fogmode-bus",
        events_client=events_client,
    )
    assert pub_summary["published"] == len(sim_events)

    mock_risk_lambda.reset_mock()
    statuses = [
        ingest_handler(evt, None, lambda_client=mock_risk_lambda)["status"]
        for evt in sim_events
    ]
    # mixed has 6 events: 1st accepted, 2nd accepted, 3rd dup ignored, 4th stale ignored, 5th accepted, 6th accepted
    assert statuses == [
        "ACCEPTED",
        "ACCEPTED",
        "IGNORED_STALE_OR_DUPLICATE",
        "IGNORED_STALE_OR_DUPLICATE",
        "ACCEPTED",
        "ACCEPTED",
    ]
    assert mock_risk_lambda.invoke.call_count == 4

    # 5. Simulate Risk Lambda targeted UpdateItem on Trips and verify GET /trips/{tripId}
    ddb.Table("fogmode-trips").update_item(
        Key={"tripId": trip_id},
        UpdateExpression="SET #s = :s, stateVersion = :sv, pMiss = :pm, connectionMargin = :cm, lastEvaluatedAt = :le",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues={
            ":s": "ON_TRACK",
            ":sv": Decimal("1"),
            ":pm": Decimal("0.04"),
            ":cm": Decimal("13"),
            ":le": "2026-12-16T08:44:05Z",
        },
    )

    get_resp = trip_handler(
        {
            "httpMethod": "GET",
            "resource": "/trips/{tripId}",
            "pathParameters": {"tripId": trip_id},
        },
        None,
        now_fn=lambda: datetime(2026, 12, 16, 8, 45, 0, tzinfo=timezone.utc),
    )
    assert get_resp["statusCode"] == 200
    trip_body = json.loads(get_resp["body"])
    assert "email" not in trip_body
    assert trip_body["pMiss"] == 0.04
    assert trip_body["firstTrainExpectedArrival"] == "2026-12-16T08:52:00Z"
    assert trip_body["secondTrainExpectedDeparture"] == "2026-12-16T09:10:00Z"


def test_all_simulator_scenarios_generate_valid_envelopes_deterministically() -> None:
    for scenario in SCENARIOS:
        first_run = generate_scenario_events(scenario, service_date="2026-12-16", seed=99)
        second_run = generate_scenario_events(scenario, service_date="2026-12-16", seed=99)
        assert first_run == second_run
        assert len(first_run) >= 1
        for evt in first_run:
            assert evt["source"] == "fogmode.feed"
            assert evt["detail-type"] == "TrainUpdate"
            assert evt["detail"]["eventTime"].endswith("Z")
