"""Deterministic synthetic train feed simulator for Fog Mode (owned by Lavanya).

Emits EventBridge TrainUpdate events (source='fogmode.feed', detail-type='TrainUpdate')
for fictional timetable services. Not connected to any live railway system.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import boto3

_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

_ROOT_DIR = str(Path(__file__).resolve().parents[1])
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from common.config import ENV_EVENT_BUS_NAME  # noqa: E402
from common.contracts import EVENT_DETAIL_TYPE, EVENT_SOURCE, UTC_TIMESTAMP_FORMAT, parse_utc_timestamp  # noqa: E402
from simulator.timetable import build_timetable_items, default_service_date  # noqa: E402

SCENARIOS = (
    "normal",
    "delay",
    "recovery",
    "duplicate",
    "out-of-order",
    "dropped",
    "outage",
    "platform-change",
    "mixed",
)


def _add_minutes(iso_ts: str, minutes: float) -> str:
    dt = parse_utc_timestamp(iso_ts) + timedelta(minutes=minutes)
    return dt.strftime(UTC_TIMESTAMP_FORMAT)


def _make_detail(
    *,
    event_id: str,
    train_id: str,
    event_time: str,
    expected_arrival: str,
    expected_departure: str,
    platform: str,
) -> dict[str, str]:
    return {
        "eventId": event_id,
        "trainId": train_id,
        "eventTime": event_time,
        "expectedArrival": expected_arrival,
        "expectedDeparture": expected_departure,
        "platform": platform,
    }


def generate_scenario_events(
    scenario: str,
    *,
    service_date: str | None = None,
    seed: int = 42,
    train_id: str = "T101",
) -> list[dict[str, Any]]:
    """Generate deterministic EventBridge TrainUpdate event payloads for a scenario."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario {scenario!r}. Choose from {SCENARIOS}")

    rng = random.Random(seed)
    items = {item["trainId"]: item for item in build_timetable_items(service_date=service_date)}
    if train_id not in items:
        raise ValueError(f"Unknown fictional trainId {train_id!r}")

    svc = items[train_id]
    base_arr = svc["scheduledArrival"]
    base_dep = svc["scheduledDeparture"]
    base_platform = svc["platform"]
    t0 = _add_minutes(base_arr, -20)

    details: list[dict[str, str]] = []
    if scenario == "normal":
        for idx, offset in enumerate((0, 5, 10), start=1):
            jitter = rng.choice([-1, 0, 1])
            details.append(
                _make_detail(
                    event_id=f"sim-normal-{seed}-{idx}",
                    train_id=train_id,
                    event_time=_add_minutes(t0, offset),
                    expected_arrival=_add_minutes(base_arr, jitter),
                    expected_departure=_add_minutes(base_dep, jitter),
                    platform=base_platform,
                )
            )
    elif scenario == "delay":
        for idx, (offset, delay_min) in enumerate(((0, 2), (5, 13), (10, 22)), start=1):
            details.append(
                _make_detail(
                    event_id=f"sim-delay-{seed}-{idx}",
                    train_id=train_id,
                    event_time=_add_minutes(t0, offset),
                    expected_arrival=_add_minutes(base_arr, delay_min),
                    expected_departure=_add_minutes(base_dep, delay_min),
                    platform=base_platform,
                )
            )
    elif scenario == "recovery":
        for idx, (offset, delay_min) in enumerate(((0, 14), (4, 8), (8, 1)), start=1):
            details.append(
                _make_detail(
                    event_id=f"sim-recovery-{seed}-{idx}",
                    train_id=train_id,
                    event_time=_add_minutes(t0, offset),
                    expected_arrival=_add_minutes(base_arr, delay_min),
                    expected_departure=_add_minutes(base_dep, delay_min),
                    platform=base_platform,
                )
            )
    elif scenario == "duplicate":
        evt = _make_detail(
            event_id=f"sim-dup-{seed}-1",
            train_id=train_id,
            event_time=_add_minutes(t0, 5),
            expected_arrival=_add_minutes(base_arr, 13),
            expected_departure=_add_minutes(base_dep, 13),
            platform=base_platform,
        )
        details.extend([evt, dict(evt, eventId=f"sim-dup-{seed}-1-repeat")])
    elif scenario == "out-of-order":
        details.extend(
            [
                _make_detail(
                    event_id=f"sim-ooo-{seed}-newer",
                    train_id=train_id,
                    event_time=_add_minutes(t0, 8),
                    expected_arrival=_add_minutes(base_arr, 14),
                    expected_departure=_add_minutes(base_dep, 14),
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-ooo-{seed}-older",
                    train_id=train_id,
                    event_time=_add_minutes(t0, 3),
                    expected_arrival=_add_minutes(base_arr, 0),
                    expected_departure=_add_minutes(base_dep, 0),
                    platform=base_platform,
                ),
            ]
        )
    elif scenario == "dropped":
        # Emits an early update, silently drops intermediate updates, then resumes later
        details.extend(
            [
                _make_detail(
                    event_id=f"sim-drop-{seed}-1",
                    train_id=train_id,
                    event_time=t0,
                    expected_arrival=_add_minutes(base_arr, 10),
                    expected_departure=_add_minutes(base_dep, 10),
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-drop-{seed}-4",
                    train_id=train_id,
                    event_time=_add_minutes(t0, 15),
                    expected_arrival=_add_minutes(base_arr, 12),
                    expected_departure=_add_minutes(base_dep, 12),
                    platform=base_platform,
                ),
            ]
        )
    elif scenario == "outage":
        # Feed outage: emits initial healthy update then stops transmitting
        details.append(
            _make_detail(
                event_id=f"sim-outage-{seed}-1",
                train_id=train_id,
                event_time=t0,
                expected_arrival=_add_minutes(base_arr, 4),
                expected_departure=_add_minutes(base_dep, 4),
                platform=base_platform,
            )
        )
    elif scenario == "platform-change":
        new_platform = "9A" if base_platform != "9A" else "1B"
        details.extend(
            [
                _make_detail(
                    event_id=f"sim-plat-{seed}-1",
                    train_id=train_id,
                    event_time=t0,
                    expected_arrival=base_arr,
                    expected_departure=base_dep,
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-plat-{seed}-2",
                    train_id=train_id,
                    event_time=_add_minutes(t0, 4),
                    expected_arrival=base_arr,
                    expected_departure=base_dep,
                    platform=new_platform,
                ),
            ]
        )
    elif scenario == "mixed":
        # Full acceptance sequence: healthy -> delay -> duplicate -> stale out-of-order -> major delay -> recovery
        details.extend(
            [
                _make_detail(
                    event_id=f"sim-mixed-{seed}-1",
                    train_id=train_id,
                    event_time=t0,
                    expected_arrival=base_arr,
                    expected_departure=base_dep,
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-mixed-{seed}-2",
                    train_id=train_id,
                    event_time=_add_minutes(t0, 4),
                    expected_arrival=_add_minutes(base_arr, 13),
                    expected_departure=_add_minutes(base_dep, 13),
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-mixed-{seed}-2-dup",
                    train_id=train_id,
                    event_time=_add_minutes(t0, 4),
                    expected_arrival=_add_minutes(base_arr, 13),
                    expected_departure=_add_minutes(base_dep, 13),
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-mixed-{seed}-stale",
                    train_id=train_id,
                    event_time=_add_minutes(t0, 2),
                    expected_arrival=base_arr,
                    expected_departure=base_dep,
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-mixed-{seed}-3",
                    train_id=train_id,
                    event_time=_add_minutes(t0, 9),
                    expected_arrival=_add_minutes(base_arr, 24),
                    expected_departure=_add_minutes(base_dep, 24),
                    platform="7",
                ),
                _make_detail(
                    event_id=f"sim-mixed-{seed}-4",
                    train_id=train_id,
                    event_time=_add_minutes(t0, 14),
                    expected_arrival=_add_minutes(base_arr, 2),
                    expected_departure=_add_minutes(base_dep, 2),
                    platform=base_platform,
                ),
            ]
        )

    return [
        {
            "source": EVENT_SOURCE,
            "detail-type": EVENT_DETAIL_TYPE,
            "detail": detail,
        }
        for detail in details
    ]


def send_events(
    events: list[dict[str, Any]],
    *,
    event_bus_name: str,
    interval_sec: float = 0.0,
    dry_run: bool = False,
    events_client: Any = None,
    region_name: str | None = None,
) -> dict[str, Any]:
    """Publish generated TrainUpdate events to EventBridge and check FailedEntryCount."""
    if dry_run:
        return {"published": 0, "failed": 0, "dryRun": True, "events": events}

    client = events_client or boto3.client("events", region_name=region_name)
    published = 0
    failed_entries: list[dict[str, Any]] = []

    for idx, evt in enumerate(events):
        resp = client.put_events(
            Entries=[
                {
                    "Source": evt["source"],
                    "DetailType": evt["detail-type"],
                    "Detail": json.dumps(evt["detail"]),
                    "EventBusName": event_bus_name,
                }
            ]
        )
        failed_count = resp.get("FailedEntryCount", 0)
        if failed_count > 0:
            for entry in resp.get("Entries", []):
                if entry.get("ErrorCode"):
                    failed_entries.append(
                        {
                            "eventId": evt["detail"]["eventId"],
                            "ErrorCode": entry.get("ErrorCode"),
                            "ErrorMessage": entry.get("ErrorMessage"),
                        }
                    )
        else:
            published += 1

        if interval_sec > 0 and idx < len(events) - 1:
            time.sleep(interval_sec)

    if failed_entries:
        raise RuntimeError(f"EventBridge PutEvents reported failed entries: {failed_entries}")

    return {"published": published, "failed": 0, "dryRun": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Replay synthetic Fog Mode TrainUpdate events into EventBridge (simulation only)."
    )
    parser.add_argument("--scenario", choices=SCENARIOS, default="mixed")
    parser.add_argument("--train-id", default="T101")
    parser.add_argument("--date", default=default_service_date(), help="YYYY-MM-DD UTC")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--interval", type=float, default=0.5, help="Seconds between events")
    parser.add_argument(
        "--bus",
        default=os.environ.get(ENV_EVENT_BUS_NAME, "fogmode-dev-bus"),
        help="Target EventBridge custom bus name",
    )
    parser.add_argument("--region", default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    events = generate_scenario_events(
        args.scenario,
        service_date=args.date,
        seed=args.seed,
        train_id=args.train_id,
    )
    result = send_events(
        events,
        event_bus_name=args.bus,
        interval_sec=args.interval,
        dry_run=args.dry_run,
        region_name=args.region,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
