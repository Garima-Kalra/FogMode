"""Risk Lambda tests: triggers, state transitions, concurrency and freshness."""

import json
from datetime import datetime
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from common.contracts import to_decimal
from risk import handler
from simulator.timetable import build_timetable_items

DAY = "2026-12-14"


def ts(hhmm):
    return f"{DAY}T{hhmm}:00Z"


class World:
    """Mocked tables plus a controllable clock. Trip: T101 (arr 08:50) -> T102 (dep 09:10)."""

    def __init__(self):
        self.ddb = boto3.resource("dynamodb")
        self.lambda_client = MagicMock()
        self.clock = ts("08:40")
        self.train_state = self._table("fogmode-train-state", "trainId")
        self.trips = self._table("fogmode-trips", "tripId")
        self.trips_by_train = self._table("fogmode-trips-by-train", "trainId", "tripId")
        self.timetable = self._table("fogmode-timetable", "station", "departureTrainKey")
        for item in build_timetable_items(DAY):
            self.timetable.put_item(Item=item)

    def _table(self, name, *keys):
        return self.ddb.create_table(
            TableName=name,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in keys],
            KeySchema=[
                {"AttributeName": k, "KeyType": t} for k, t in zip(keys, ("HASH", "RANGE"))
            ],
        )

    def add_trip(self, trip_id="trip-1", **overrides):
        trip = {
            "tripId": trip_id,
            "firstTrainId": "T101",
            "secondTrainId": "T102",
            "connectionStation": "CENTRAL",
            "destination": "NORTHGATE",
            "email": "passenger@example.com",
            "walkingTime": to_decimal(5),
            "walkingTimeStdDev": to_decimal(2),
            "lifecycleStatus": "ACTIVE",
            "createdAt": ts("08:00"),
            "expiresAt": ts("10:10"),
            "state": "ON_TRACK",
            "stateVersion": to_decimal(1),
            "evaluationRevision": to_decimal(0),
            "pMiss": None,
            "connectionMargin": None,
            "suggestedAlternative": None,
            "rerouted": False,
            "lastEvaluatedAt": None,
            "lastEventTime": None,
            **overrides,
        }
        self.trips.put_item(Item=trip)
        for key in ("firstTrainId", "secondTrainId"):
            self.trips_by_train.put_item(
                Item={"trainId": trip[key], "tripId": trip_id, "expiresAt": trip["expiresAt"]}
            )

    def set_train(self, train_id, *, arr, dep, event):
        self.train_state.put_item(
            Item={
                "trainId": train_id,
                "expectedArrival": ts(arr),
                "expectedDeparture": ts(dep),
                "platform": "2",
                "eventTime": ts(event),
                "eventId": f"evt-{event}",
            }
        )

    def run(self, event):
        return handler.lambda_handler(
            event,
            None,
            ddb_resource=self.ddb,
            lambda_client=self.lambda_client,
            now_fn=lambda: datetime.fromisoformat(self.clock),
        )

    def train_update(self, train_id="T101"):
        return self.run({"trigger": "TRAIN_UPDATE", "trainId": train_id})

    def scheduled(self):
        return self.run({"trigger": "SCHEDULED_CHECK"})

    def trip(self, trip_id="trip-1"):
        return self.trips.get_item(Key={"tripId": trip_id})["Item"]

    def alerts(self):
        return [
            json.loads(call.kwargs["Payload"]) for call in self.lambda_client.invoke.call_args_list
        ]


@pytest.fixture
def world():
    with mock_aws():
        yield World()


# --- Triggers ---------------------------------------------------------------


def test_trip_created_uses_timetable_when_no_updates_exist(world):
    world.add_trip()
    world.run({"trigger": "TRIP_CREATED", "tripId": "trip-1"})
    trip = world.trip()
    # 09:10 - 08:50 - 5 = 15 minutes
    assert trip["connectionMargin"] == 15
    assert 0 <= trip["pMiss"] < to_decimal(0.01)
    assert trip["state"] == "ON_TRACK"
    assert trip["evaluationRevision"] == 1
    assert trip["lastEventTime"] is None
    assert world.alerts() == []


@pytest.mark.parametrize(
    "event", [{}, {"trigger": "BANANA"}, {"trigger": "TRAIN_UPDATE"}, {"trigger": "TRIP_CREATED"}]
)
def test_malformed_events_are_ignored_not_raised(world, event):
    assert world.run(event) == {"status": "IGNORED"}


def test_train_update_only_touches_trips_on_that_train(world):
    world.add_trip("trip-1")
    world.add_trip("trip-2", firstTrainId="T103", secondTrainId="T104")
    world.train_update("T101")
    assert world.trip("trip-1")["evaluationRevision"] == 1
    assert world.trip("trip-2")["evaluationRevision"] == 0


# --- Transitions and alerts ---------------------------------------------------


def test_major_delay_becomes_likely_missed_with_alternative(world):
    world.add_trip()
    world.set_train("T101", arr="09:12", dep="09:17", event="08:40")
    world.train_update()

    trip = world.trip()
    assert trip["state"] == "LIKELY_MISSED"
    assert trip["stateVersion"] == 2
    assert trip["connectionMargin"] == -7
    assert trip["rerouted"] is True
    assert trip["suggestedAlternative"]["trainId"] == "T104"
    assert trip["secondTrainId"] == "T102"  # the booked train never changes

    (alert,) = world.alerts()
    assert (alert["oldState"], alert["newState"]) == ("ON_TRACK", "LIKELY_MISSED")
    assert alert["stateVersion"] == 2
    assert alert["reason"] == "TRAIN_UPDATE"
    assert alert["suggestedAlternative"]["trainId"] == "T104"
    assert "email" not in alert


def test_repeating_an_evaluation_does_not_alert_again(world):
    world.add_trip()
    world.set_train("T101", arr="09:12", dep="09:17", event="08:40")
    world.train_update()
    world.train_update()
    assert world.trip()["stateVersion"] == 2
    assert world.trip()["evaluationRevision"] == 2
    assert len(world.alerts()) == 1


def test_recovery_alerts_and_clears_the_alternative(world):
    world.add_trip()
    world.set_train("T101", arr="09:12", dep="09:17", event="08:40")
    world.train_update()
    world.set_train("T101", arr="08:52", dep="08:57", event="08:44")
    world.clock = ts("08:44")
    world.train_update()
    trip = world.trip()
    assert (trip["state"], trip["stateVersion"]) == ("ON_TRACK", 3)
    assert trip["suggestedAlternative"] is None
    assert trip["rerouted"] is False
    assert [a["newState"] for a in world.alerts()] == ["LIKELY_MISSED", "ON_TRACK"]


# --- Outbox: alerts survive a failed hand-over ---------------------------------

THROTTLED = ClientError({"Error": {"Code": "TooManyRequestsException"}}, "Invoke")


def test_outbox_is_empty_after_a_successful_hand_over(world):
    world.add_trip()
    world.set_train("T101", arr="09:12", dep="09:17", event="08:40")
    world.train_update()
    assert "pendingAlert" not in world.trip()


def test_failed_hand_over_is_resent_by_the_next_scheduled_check(world):
    world.add_trip()
    world.set_train("T101", arr="09:12", dep="09:17", event="08:40")
    world.lambda_client.invoke.side_effect = THROTTLED
    assert world.train_update()["status"] == "OK"
    assert world.trip()["state"] == "LIKELY_MISSED"
    assert world.trip()["pendingAlert"]["stateVersion"] == 2

    world.lambda_client.invoke.reset_mock(side_effect=True)
    world.clock = ts("08:41")
    world.scheduled()
    (resent,) = world.alerts()
    assert (resent["newState"], resent["stateVersion"]) == ("LIKELY_MISSED", 2)
    assert "pendingAlert" not in world.trip()

    world.scheduled()
    assert len(world.alerts()) == 1


def test_confirming_an_old_alert_does_not_delete_a_newer_one(world):
    world.add_trip(pendingAlert={"tripId": "trip-1", "stateVersion": to_decimal(3)})

    class Deps:
        lambda_client = world.lambda_client
        alert_function_name = "alert-fn"
        trips = world.trips

    handler._deliver_alert(Deps, {"tripId": "trip-1", "stateVersion": to_decimal(2)})
    assert world.trip()["pendingAlert"]["stateVersion"] == 3


# --- Staleness and lifecycle --------------------------------------------------


def test_silence_alone_can_raise_the_risk(world):
    world.add_trip()
    world.set_train("T101", arr="09:00", dep="09:05", event="08:25")
    world.clock = ts("08:25")
    world.train_update()
    assert world.trip()["state"] == "ON_TRACK"

    world.clock = ts("09:05")  # 40 minutes without an update, same 5-minute margin
    world.scheduled()
    assert world.trip()["state"] == "AT_RISK"
    assert world.alerts()[0]["reason"] == "SCHEDULED_CHECK"


def test_scheduled_check_stops_once_the_connection_has_left(world):
    world.add_trip()
    world.set_train("T101", arr="09:12", dep="09:17", event="08:40")
    world.train_update()
    world.clock = ts("09:40")
    assert world.scheduled()["results"] == {"DEPARTED": 1}
    assert world.trip()["state"] == "LIKELY_MISSED"
    assert len(world.alerts()) == 1


@pytest.mark.parametrize("overrides", [{"lifecycleStatus": "STOPPED"}, {"expiresAt": ts("08:40")}])
def test_stopped_and_expired_trips_are_not_evaluated(world, overrides):
    world.add_trip(**overrides)
    world.train_update()
    world.scheduled()
    world.run({"trigger": "TRIP_CREATED", "tripId": "trip-1"})
    assert world.trip()["evaluationRevision"] == 0


def test_one_broken_trip_does_not_block_the_others(world):
    world.add_trip("trip-1", connectionStation="NOWHERE")
    world.add_trip("trip-2")
    assert world.scheduled()["results"] == {"BAD_DATA": 1, "UPDATED": 1}


# --- Concurrency --------------------------------------------------------------


def test_slow_evaluation_cannot_overwrite_a_newer_one(world, monkeypatch):
    """A reads old train data and pauses. B saves newer data. A must retry, not overwrite."""
    world.add_trip()
    world.set_train("T101", arr="08:50", dep="08:55", event="08:38")
    real_read = handler._read_train_state
    reads = []

    def read_then_get_overtaken(deps, train_id):
        old = real_read(deps, train_id)
        reads.append(train_id)
        if len(reads) == 1:
            world.set_train("T101", arr="09:12", dep="09:17", event="08:40")
            world.train_update()
        return old

    monkeypatch.setattr(handler, "_read_train_state", read_then_get_overtaken)
    world.train_update()

    trip = world.trip()
    assert trip["state"] == "LIKELY_MISSED"
    assert trip["connectionMargin"] == -7
    assert trip["lastEventTime"] == ts("08:40")
    assert trip["stateVersion"] == 2
    assert trip["evaluationRevision"] == 2  # B saved once, then A saved after retrying
    assert len(world.alerts()) == 1


def test_stopping_a_trip_mid_evaluation_wins(world, monkeypatch):
    world.add_trip()
    real_read = handler._read_train_state

    def stop_then_read(deps, train_id):
        world.trips.update_item(
            Key={"tripId": "trip-1"},
            UpdateExpression="SET lifecycleStatus = :s",
            ExpressionAttributeValues={":s": "STOPPED"},
        )
        return real_read(deps, train_id)

    monkeypatch.setattr(handler, "_read_train_state", stop_then_read)
    assert world.train_update()["results"] == {"INACTIVE": 1}
    assert world.trip()["evaluationRevision"] == 0


def test_constant_conflicts_give_up_after_bounded_retries(world, monkeypatch):
    world.add_trip()
    real_read = handler._read_train_state

    def bump_then_read(deps, train_id):
        world.trips.update_item(
            Key={"tripId": "trip-1"},
            UpdateExpression="ADD evaluationRevision :one",
            ExpressionAttributeValues={":one": 1},
        )
        return real_read(deps, train_id)

    monkeypatch.setattr(handler, "_read_train_state", bump_then_read)
    assert world.train_update()["results"] == {"CONTENDED": 1}
    assert world.trip()["pMiss"] is None


def test_older_update_for_one_train_still_counts_after_newer_update_for_the_other(world):
    """lastEventTime spans both trains, so it must not be used to reject updates."""
    world.add_trip()
    world.set_train("T102", arr="09:05", dep="09:10", event="08:40")
    world.train_update("T102")
    world.set_train("T101", arr="09:12", dep="09:17", event="08:39")
    world.train_update("T101")
    assert world.trip()["state"] == "LIKELY_MISSED"
