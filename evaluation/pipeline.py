"""Run the real Ingest, Risk and Alert handlers on a messy feed, using mocked AWS.

Counts duplicate emails and rejected events. This is a local test with moto, NOT a
measurement of the deployed system.

    python -m evaluation.pipeline
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

TABLES = {
    "TRAIN_STATE_TABLE": ("trainId",),
    "TRIPS_TABLE": ("tripId",),
    "TRIPS_BY_TRAIN_TABLE": ("trainId", "tripId"),
    "ALERT_LOG_TABLE": ("alertKey",),
    "TIMETABLE_TABLE": ("station", "departureTrainKey"),
}
# Dummy values: every AWS call below is intercepted by moto.
os.environ.update(
    {name: name.lower() for name in TABLES},
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    AWS_SESSION_TOKEN="testing",
    AWS_DEFAULT_REGION="us-east-1",
    RISK_FUNCTION_NAME="risk",
    ALERT_FUNCTION_NAME="alert",
    SNS_TOPIC_ARN="arn:aws:sns:us-east-1:123456789012:alerts",
)

import boto3  # noqa: E402
from moto import mock_aws  # noqa: E402

from alert import handler as alert_handler  # noqa: E402
from common.contracts import UTC_TIMESTAMP_FORMAT, make_departure_train_key, to_decimal  # noqa: E402
from evaluation.journeys import Journey, simulate  # noqa: E402
from ingest import handler as ingest_handler  # noqa: E402
from risk import handler as risk_handler  # noqa: E402

START = datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc)


def _iso(minutes: float) -> str:
    return (START + timedelta(minutes=minutes)).strftime(UTC_TIMESTAMP_FORMAT)


class Pipeline:
    """Connects the three handlers directly, in place of EventBridge and async invokes."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.now = START
        self.counts: Counter[str] = Counter()
        self.emails: list[str] = []
        self.ddb = boto3.resource("dynamodb")
        for name, keys in TABLES.items():
            self.ddb.create_table(
                TableName=name.lower(),
                BillingMode="PAY_PER_REQUEST",
                AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in keys],
                KeySchema=[
                    {"AttributeName": k, "KeyType": t} for k, t in zip(keys, ("HASH", "RANGE"))
                ],
            )

    # Stands in for the Lambda client.
    def invoke(self, *, FunctionName: str, Payload: bytes, **_: Any) -> dict[str, int]:  # noqa: N803
        event = json.loads(Payload)
        if FunctionName == "risk":
            self.run_risk(event)
            return {"StatusCode": 202}
        # Lambda may deliver an async event more than once, so do that deliberately.
        deliveries = 2 if self.rng.random() < 0.2 else 1
        for _ in range(deliveries):
            outcome = alert_handler.lambda_handler(
                event, None, ddb_resource=self.ddb, sns_client=self, now_fn=lambda: self.now
            )
            self.counts[f"alert_{outcome['status']}"] += 1
        return {"StatusCode": 202}

    # Stands in for the SNS client.
    def publish(self, *, Message: str, Subject: str, MessageAttributes: Any, **_: Any) -> Any:  # noqa: N803
        trip_id = MessageAttributes["tripId"]["StringValue"]
        version = self.ddb.Table("trips_table").get_item(Key={"tripId": trip_id})["Item"]
        self.emails.append(f"{trip_id}#v{version['stateVersion']}")
        return {"MessageId": str(len(self.emails))}

    def run_risk(self, event: dict[str, Any]) -> None:
        risk_handler.lambda_handler(
            event, None, ddb_resource=self.ddb, lambda_client=self, now_fn=lambda: self.now
        )

    def register(self, index: int, journey: Journey) -> tuple[str, str, str]:
        trip_id, first, second = f"trip-{index}", f"A{index}", f"B{index}"
        expires_at = _iso(journey.scheduled_departure + 60)
        for train_id, minutes in (
            (first, journey.scheduled_arrival),
            (second, journey.scheduled_departure),
        ):
            self.ddb.Table("timetable_table").put_item(
                Item={
                    "station": f"S{index}",
                    "departureTrainKey": make_departure_train_key(_iso(minutes), train_id),
                    "trainId": train_id,
                    "scheduledArrival": _iso(minutes),
                    "scheduledDeparture": _iso(minutes),
                    "destination": "NORTHGATE",
                    "platform": "1",
                }
            )
            self.ddb.Table("trips_by_train_table").put_item(
                Item={"trainId": train_id, "tripId": trip_id, "expiresAt": expires_at}
            )
        self.ddb.Table("trips_table").put_item(
            Item={
                "tripId": trip_id,
                "firstTrainId": first,
                "secondTrainId": second,
                "connectionStation": f"S{index}",
                "destination": "NORTHGATE",
                "walkingTime": to_decimal(5),
                "walkingTimeStdDev": to_decimal(2),
                "lifecycleStatus": "ACTIVE",
                "expiresAt": expires_at,
                "state": "ON_TRACK",
                "stateVersion": to_decimal(1),
                "evaluationRevision": to_decimal(0),
            }
        )
        return trip_id, first, second

    def send(self, train_id: str, event_minutes: float, expected: float) -> None:
        self.counts["events_sent"] += 1
        outcome = ingest_handler.lambda_handler(
            {
                "source": "fogmode.feed",
                "detail-type": "TrainUpdate",
                "detail": {
                    "eventId": f"{train_id}-{event_minutes}",
                    "trainId": train_id,
                    "eventTime": _iso(event_minutes),
                    "expectedArrival": _iso(expected),
                    "expectedDeparture": _iso(expected),
                    "platform": "1",
                },
            },
            None,
            ddb_resource=self.ddb,
            lambda_client=self,
            now_fn=lambda: self.now,
        )
        self.counts[f"events_{outcome['status']}"] += 1

    def replay(self, index: int, journey: Journey) -> None:
        trip_id, first, second = self.register(index, journey)
        for train_id, updates in ((first, journey.first_updates), (second, journey.second_updates)):
            deliveries = []
            for update in updates:
                deliveries.append((update.time, update))
                if self.rng.random() < 0.15:
                    self.counts["injected_duplicates"] += 1
                    deliveries.append((update.time + 1, update))
            for older, newer in zip(updates, updates[1:]):
                # An extra copy of the older update turns up after the newer one.
                if self.rng.random() < 0.15:
                    self.counts["injected_late_events"] += 1
                    deliveries.append((newer.time + 2, older))
            for delivered_at, update in sorted(deliveries, key=lambda d: d[0]):
                self.now = START + timedelta(minutes=delivered_at)
                self.send(train_id, update.time, update.expected)
                self.run_risk({"trigger": "SCHEDULED_CHECK"})
        self.ddb.Table("trips_table").update_item(
            Key={"tripId": trip_id},
            UpdateExpression="SET lifecycleStatus = :done",
            ExpressionAttributeValues={":done": "COMPLETED"},
        )


def run(count: int, seed: int) -> dict[str, int]:
    with mock_aws():
        pipeline = Pipeline(random.Random(seed))
        for index, journey in enumerate(simulate(count, seed)):
            pipeline.replay(index, journey)
        counts = pipeline.counts
        return {
            "journeys": count,
            "events_sent": counts["events_sent"],
            "injected_duplicates_and_late_events": counts["injected_duplicates"]
            + counts["injected_late_events"],
            "events_rejected_by_ingest": counts["events_IGNORED_STALE_OR_DUPLICATE"],
            "repeated_alert_deliveries_blocked": counts["alert_DUPLICATE"],
            "emails_sent": len(pipeline.emails),
            "duplicate_emails": len(pipeline.emails) - len(set(pipeline.emails)),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--journeys", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=ROOT / "evaluation" / "results")
    args = parser.parse_args()
    result = run(args.journeys, args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "pipeline.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
