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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

_ROOT_DIR = str(Path(__file__).resolve().parents[1])
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from common.config import ENV_EVENT_BUS_NAME, ENV_TIMETABLE_TABLE  # noqa: E402
from common.contracts import (  # noqa: E402
    EVENT_DETAIL_TYPE,
    EVENT_SOURCE,
    UTC_TIMESTAMP_FORMAT,
    parse_utc_timestamp,
)
from simulator.timetable import (  # noqa: E402
    build_timetable_items,
    default_service_date,
    format_train_id,
)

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


def _add_seconds(dt: datetime, seconds: int) -> str:
    return (dt.astimezone(timezone.utc) + timedelta(seconds=seconds)).strftime(
        UTC_TIMESTAMP_FORMAT
    )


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


def load_timetable_from_ddb(
    table_name: str,
    *,
    station: str = "CENTRAL",
    ddb_resource: Any = None,
    region_name: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch seeded Timetable items for a station so replays match live scheduled times."""
    ddb = ddb_resource or boto3.resource("dynamodb", region_name=region_name)
    table = ddb.Table(table_name)
    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {"KeyConditionExpression": Key("station").eq(station)}
    while True:
        resp = table.query(**kwargs)
        items.extend(resp.get("Items", []))
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        kwargs["ExclusiveStartKey"] = last_key
    return items


def generate_scenario_events(
    scenario: str,
    *,
    service_date: str | None = None,
    seed: int = 42,
    train_id: str = "T101",
    timetable_items: list[dict[str, Any]] | None = None,
    live_clock: bool = False,
    now: datetime | None = None,
    start_in_minutes: int | None = None,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    """Generate deterministic EventBridge TrainUpdate event payloads for a scenario.

    When ``live_clock=True`` or ``now`` is provided, ``eventTime`` values are stamped
    at recent strictly-increasing UTC seconds relative to ``now`` (never stale and
    never in the future), so Risk Lambda computes fresh ``age_min`` (~0 min) and
    repeated live runs do not collide on fixed timestamps.
    """
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario {scenario!r}. Choose from {SCENARIOS}")

    rng = random.Random(seed)
    use_live = live_clock or now is not None
    now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)

    if timetable_items is not None:
        items_list = timetable_items
    elif use_live or start_in_minutes is not None:
        items_list = build_timetable_items(
            relative_to=now_dt,
            start_in_minutes=30 if start_in_minutes is None else start_in_minutes,
            run_id=run_id,
        )
    else:
        items_list = build_timetable_items(service_date=service_date, run_id=run_id)

    items = {item["trainId"]: item for item in items_list}
    resolved_train_id = format_train_id(train_id, run_id)
    if resolved_train_id not in items:
        raise ValueError(
            f"Unknown fictional trainId {resolved_train_id!r}; available={sorted(items.keys())}"
        )

    svc = items[resolved_train_id]
    base_arr = svc["scheduledArrival"]
    base_dep = svc["scheduledDeparture"]
    base_platform = svc["platform"]

    def _evt_time(fixed_offset_min: float, live_offset_sec: int) -> str:
        if use_live:
            return _add_seconds(now_dt, live_offset_sec)
        t0 = _add_minutes(base_arr, -20)
        return _add_minutes(t0, fixed_offset_min)

    id_tag = f"{seed}-{int(now_dt.timestamp())}" if use_live else f"{seed}"
    details: list[dict[str, str]] = []

    if scenario == "normal":
        for idx, (offset_m, live_s) in enumerate(((0, -10), (5, -6), (10, -2)), start=1):
            jitter = rng.choice([-1, 0, 1])
            details.append(
                _make_detail(
                    event_id=f"sim-normal-{id_tag}-{idx}",
                    train_id=resolved_train_id,
                    event_time=_evt_time(offset_m, live_s),
                    expected_arrival=_add_minutes(base_arr, jitter),
                    expected_departure=_add_minutes(base_dep, jitter),
                    platform=base_platform,
                )
            )
    elif scenario == "delay":
        # +15 min delay hits AT_RISK (pMiss ~0.50 when fresh), +22 min hits LIKELY_MISSED (~0.99)
        for idx, (offset_m, live_s, delay_min) in enumerate(
            ((0, -10, 2), (5, -6, 15), (10, -2, 22)), start=1
        ):
            details.append(
                _make_detail(
                    event_id=f"sim-delay-{id_tag}-{idx}",
                    train_id=resolved_train_id,
                    event_time=_evt_time(offset_m, live_s),
                    expected_arrival=_add_minutes(base_arr, delay_min),
                    expected_departure=_add_minutes(base_dep, delay_min),
                    platform=base_platform,
                )
            )
    elif scenario == "recovery":
        for idx, (offset_m, live_s, delay_min) in enumerate(
            ((0, -10, 15), (4, -6, 8), (8, -2, 1)), start=1
        ):
            details.append(
                _make_detail(
                    event_id=f"sim-recovery-{id_tag}-{idx}",
                    train_id=resolved_train_id,
                    event_time=_evt_time(offset_m, live_s),
                    expected_arrival=_add_minutes(base_arr, delay_min),
                    expected_departure=_add_minutes(base_dep, delay_min),
                    platform=base_platform,
                )
            )
    elif scenario == "duplicate":
        evt = _make_detail(
            event_id=f"sim-dup-{id_tag}-1",
            train_id=resolved_train_id,
            event_time=_evt_time(5, -4),
            expected_arrival=_add_minutes(base_arr, 15),
            expected_departure=_add_minutes(base_dep, 15),
            platform=base_platform,
        )
        details.extend([evt, dict(evt, eventId=f"sim-dup-{id_tag}-1-repeat")])
    elif scenario == "out-of-order":
        details.extend(
            [
                _make_detail(
                    event_id=f"sim-ooo-{id_tag}-newer",
                    train_id=resolved_train_id,
                    event_time=_evt_time(8, -2),
                    expected_arrival=_add_minutes(base_arr, 15),
                    expected_departure=_add_minutes(base_dep, 15),
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-ooo-{id_tag}-older",
                    train_id=resolved_train_id,
                    event_time=_evt_time(3, -30),
                    expected_arrival=_add_minutes(base_arr, 0),
                    expected_departure=_add_minutes(base_dep, 0),
                    platform=base_platform,
                ),
            ]
        )
    elif scenario == "dropped":
        details.extend(
            [
                _make_detail(
                    event_id=f"sim-drop-{id_tag}-1",
                    train_id=resolved_train_id,
                    event_time=_evt_time(0, -10),
                    expected_arrival=_add_minutes(base_arr, 10),
                    expected_departure=_add_minutes(base_dep, 10),
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-drop-{id_tag}-4",
                    train_id=resolved_train_id,
                    event_time=_evt_time(15, -2),
                    expected_arrival=_add_minutes(base_arr, 12),
                    expected_departure=_add_minutes(base_dep, 12),
                    platform=base_platform,
                ),
            ]
        )
    elif scenario == "outage":
        details.append(
            _make_detail(
                event_id=f"sim-outage-{id_tag}-1",
                train_id=resolved_train_id,
                event_time=_evt_time(0, -10),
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
                    event_id=f"sim-plat-{id_tag}-1",
                    train_id=resolved_train_id,
                    event_time=_evt_time(0, -6),
                    expected_arrival=base_arr,
                    expected_departure=base_dep,
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-plat-{id_tag}-2",
                    train_id=resolved_train_id,
                    event_time=_evt_time(4, -2),
                    expected_arrival=base_arr,
                    expected_departure=base_dep,
                    platform=new_platform,
                ),
            ]
        )
    elif scenario == "mixed":
        details.extend(
            [
                _make_detail(
                    event_id=f"sim-mixed-{id_tag}-1",
                    train_id=resolved_train_id,
                    event_time=_evt_time(0, -12),
                    expected_arrival=base_arr,
                    expected_departure=base_dep,
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-mixed-{id_tag}-2",
                    train_id=resolved_train_id,
                    event_time=_evt_time(4, -10),
                    expected_arrival=_add_minutes(base_arr, 15),
                    expected_departure=_add_minutes(base_dep, 15),
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-mixed-{id_tag}-2-dup",
                    train_id=resolved_train_id,
                    event_time=_evt_time(4, -10),
                    expected_arrival=_add_minutes(base_arr, 15),
                    expected_departure=_add_minutes(base_dep, 15),
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-mixed-{id_tag}-stale",
                    train_id=resolved_train_id,
                    event_time=_evt_time(2, -30),
                    expected_arrival=base_arr,
                    expected_departure=base_dep,
                    platform=base_platform,
                ),
                _make_detail(
                    event_id=f"sim-mixed-{id_tag}-3",
                    train_id=resolved_train_id,
                    event_time=_evt_time(9, -6),
                    expected_arrival=_add_minutes(base_arr, 24),
                    expected_departure=_add_minutes(base_dep, 24),
                    platform="7",
                ),
                _make_detail(
                    event_id=f"sim-mixed-{id_tag}-4",
                    train_id=resolved_train_id,
                    event_time=_evt_time(14, -2),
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
    parser.add_argument(
        "--run-id",
        default=None,
        help="Optional run suffix matching seeded trainIds (e.g. 'r2' -> T101-r2)",
    )
    parser.add_argument("--date", default=default_service_date(), help="YYYY-MM-DD UTC")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Stamp eventTime relative to current UTC time so updates are fresh for live AWS demos",
    )
    parser.add_argument(
        "--timetable-table",
        default=os.environ.get(ENV_TIMETABLE_TABLE),
        help="Optional DynamoDB Timetable table to read live scheduled times from",
    )
    parser.add_argument(
        "--start-in",
        type=int,
        default=None,
        help="Minutes from now for relative fallback if --timetable-table is not read",
    )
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

    timetable_items: list[dict[str, Any]] | None = None
    if args.timetable_table and not args.dry_run:
        timetable_items = load_timetable_from_ddb(
            args.timetable_table,
            region_name=args.region,
        )

    events = generate_scenario_events(
        args.scenario,
        service_date=args.date,
        seed=args.seed,
        train_id=args.train_id,
        timetable_items=timetable_items,
        live_clock=args.live,
        start_in_minutes=args.start_in,
        run_id=args.run_id,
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
