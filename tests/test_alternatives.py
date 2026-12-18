from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from risk.alternatives import find_alternative
from simulator.timetable import build_timetable_items

DAY = "2026-12-14"


def at(hhmm):
    return datetime.fromisoformat(f"{DAY}T{hhmm}:00+00:00").astimezone(timezone.utc)


@pytest.fixture
def timetable():
    with mock_aws():
        table = boto3.resource("dynamodb").create_table(
            TableName="fogmode-timetable",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "station", "AttributeType": "S"},
                {"AttributeName": "departureTrainKey", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "station", "KeyType": "HASH"},
                {"AttributeName": "departureTrainKey", "KeyType": "RANGE"},
            ],
        )
        for item in build_timetable_items(DAY):
            table.put_item(Item=item)
        yield table


def find(table, ready, now="08:40", destination="NORTHGATE", exclude=("T101", "T102")):
    return find_alternative(
        table,
        station="CENTRAL",
        destination=destination,
        ready_at=at(ready),
        now=at(now),
        exclude_train_ids=set(exclude),
    )


def test_earliest_train_to_the_same_destination(timetable):
    # T112 leaves sooner (09:20) but goes to EASTBAY.
    alternative = find(timetable, "09:17")
    assert alternative["trainId"] == "T104"
    assert alternative["scheduledDeparture"] == f"{DAY}T09:40:00Z"
    assert float(alternative["marginMinutes"]) == 23


def test_original_connection_is_never_suggested(timetable):
    assert find(timetable, "09:00")["trainId"] == "T104"


def test_train_leaving_before_passenger_is_ready_is_skipped(timetable):
    assert find(timetable, "09:41")["trainId"] == "T106"


def test_train_that_already_left_is_skipped(timetable):
    assert find(timetable, "09:17", now="09:45")["trainId"] == "T106"


def test_no_candidate_returns_none(timetable):
    assert find(timetable, "11:30") is None
    assert find(timetable, "09:00", destination="NOWHERE") is None
