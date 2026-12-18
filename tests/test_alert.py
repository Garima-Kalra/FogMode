"""Alert Lambda tests: deduplication, SNS failures, crash recovery and email text."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from moto import mock_aws

from alert import handler
from alert.message import build_body, build_subject
from test_concurrency import World, ts

START = datetime(2026, 12, 14, 8, 55, tzinfo=timezone.utc)
KEY = "trip-1#LIKELY_MISSED#v2"
REJECTED = ClientError({"Error": {"Code": "InternalError", "Message": "boom"}}, "Publish")
TIMEOUT = ReadTimeoutError(endpoint_url="https://sns")


def make_alert(**overrides):
    return {
        "tripId": "trip-1",
        "oldState": "ON_TRACK",
        "newState": "LIKELY_MISSED",
        "stateVersion": 2,
        "pMiss": 0.993,
        "connectionMargin": -7,
        "firstTrainId": "T101",
        "secondTrainId": "T102",
        "connectionStation": "CENTRAL",
        "destination": "NORTHGATE",
        "expectedArrival": ts("09:12"),
        "expectedDeparture": ts("09:10"),
        "walkingTime": 5,
        "eventTime": ts("08:40"),
        "evaluatedAt": ts("08:40"),
        "reason": "TRAIN_UPDATE",
        "suggestedAlternative": {
            "trainId": "T104",
            "scheduledDeparture": ts("09:40"),
            "platform": "4",
            "destination": "NORTHGATE",
            "marginMinutes": 23,
        },
        **overrides,
    }


class AlertWorld:
    def __init__(self):
        self.ddb = boto3.resource("dynamodb")
        self.log = self.ddb.create_table(
            TableName="fogmode-alert-log",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "alertKey", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "alertKey", "KeyType": "HASH"}],
        )
        self.sns = MagicMock()
        self.sns.publish.return_value = {"MessageId": "msg-1"}
        self.clock = START

    def send(self, alert=None):
        return handler.lambda_handler(
            alert or make_alert(),
            None,
            ddb_resource=self.ddb,
            sns_client=self.sns,
            now_fn=lambda: self.clock,
        )["status"]

    def later(self, seconds):
        self.clock += timedelta(seconds=seconds)

    def row(self, key=KEY):
        return self.log.get_item(Key={"alertKey": key}).get("Item")


@pytest.fixture
def world():
    with mock_aws():
        yield AlertWorld()


# --- Sending and deduplication ------------------------------------------------


def test_sends_once_and_records_it(world):
    assert world.send() == "SENT"
    call = world.sns.publish.call_args.kwargs
    assert call["TopicArn"].endswith(":fogmode-alerts")
    assert call["MessageAttributes"]["tripId"]["StringValue"] == "trip-1"
    assert world.row()["status"] == "SENT"
    assert world.row()["snsMessageId"] == "msg-1"


def test_duplicate_invocation_is_skipped(world):
    world.send()
    world.later(3600)
    assert world.send() == "DUPLICATE"
    assert world.sns.publish.call_count == 1


def test_a_later_transition_to_the_same_state_is_a_new_alert(world):
    world.send(make_alert(stateVersion=2))
    world.send(make_alert(stateVersion=4))
    assert world.sns.publish.call_count == 2


def test_malformed_event_is_ignored_not_raised(world):
    assert world.send({"tripId": "trip-1"}) == "IGNORED"
    assert world.send(make_alert(newState="BANANA")) == "IGNORED"
    assert world.sns.publish.call_count == 0


# --- Failures -----------------------------------------------------------------


def test_rejected_publish_is_marked_failed_and_can_be_retried(world):
    world.sns.publish.side_effect = REJECTED
    with pytest.raises(ClientError):
        world.send()
    assert world.row()["status"] == "FAILED"
    assert "boom" in world.row()["errorMessage"]

    world.sns.publish.side_effect = None
    assert world.send() == "SENT"
    assert world.row()["status"] == "SENT"
    assert world.row()["errorMessage"] is None


def test_unknown_outcome_waits_then_resends(world):
    world.sns.publish.side_effect = TIMEOUT
    with pytest.raises(ReadTimeoutError):
        world.send()
    assert world.row()["status"] == "SENDING"

    world.sns.publish.side_effect = None
    world.later(5)
    assert world.send() == "IN_PROGRESS"  # the first sender might still be running
    world.later(60)
    assert world.send() == "SENT"


def test_two_retries_cannot_both_take_over(world):
    world.sns.publish.side_effect = REJECTED
    with pytest.raises(ClientError):
        world.send()
    world.sns.publish.side_effect = None
    world.later(60)

    racer = MagicMock(wraps=world.log)

    def read_then_lose_the_race(**kwargs):
        seen = world.log.get_item(**kwargs)
        assert world.send() == "SENT"
        return seen

    racer.get_item.side_effect = read_then_lose_the_race
    assert handler._claim(racer, make_alert(), KEY, world.clock) == "IN_PROGRESS"


def test_failure_to_record_success_does_not_resend(world, monkeypatch):
    monkeypatch.setattr(handler, "_finish", MagicMock(side_effect=REJECTED))
    assert world.send() == "SENT"


# --- Email text ---------------------------------------------------------------


def test_likely_missed_email_contents():
    body = build_body(make_alert())
    for expected in ("99%", "09:12 UTC", "09:10 UTC", "-7 min", "T104 at 09:40 UTC", "simulation"):
        assert expected in body


def test_email_without_an_alternative_says_so():
    assert "No later train to NORTHGATE" in build_body(make_alert(suggestedAlternative=None))


def test_recovery_email_has_no_alternative_section():
    body = build_body(make_alert(newState="ON_TRACK", suggestedAlternative=None, eventTime=None))
    assert "back on track" in body
    assert "later train" not in body
    assert "none yet" in body


def test_subject_is_safe_for_sns():
    subject = build_subject(make_alert(connectionStation="Zürich\n" + "x" * 200))
    assert subject.isascii() and "\n" not in subject and len(subject) <= 100


# --- Risk Lambda -> Alert Lambda ----------------------------------------------


def test_real_risk_lambda_output_is_accepted(world):
    risk_world = World()
    risk_world.add_trip()
    risk_world.set_train("T101", arr="09:12", dep="09:17", event="08:40")
    risk_world.train_update()
    (payload,) = risk_world.alerts()
    assert world.send(payload) == "SENT"
    assert "T104" in world.sns.publish.call_args.kwargs["Message"]
