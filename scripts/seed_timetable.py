"""Seed fictional timetable entries into the DynamoDB Timetable table (owned by Lavanya)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import boto3

# Allow direct CLI execution (`python scripts/seed_timetable.py`) without manual PYTHONPATH
_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

_ROOT_DIR = str(Path(__file__).resolve().parents[1])
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from common.config import (  # noqa: E402
    ENV_ALERT_LOG_TABLE,
    ENV_TIMETABLE_TABLE,
    ENV_TRAIN_STATE_TABLE,
    ENV_TRIPS_BY_TRAIN_TABLE,
    ENV_TRIPS_TABLE,
)
from simulator.timetable import build_timetable_items, default_service_date  # noqa: E402


def clear_table_items(
    table_name: str,
    key_names: tuple[str, ...],
    *,
    ddb_resource: Any = None,
    region_name: str | None = None,
) -> int:
    """Delete all items from a DynamoDB table using paginated scans and batch_writer."""
    ddb = ddb_resource or boto3.resource("dynamodb", region_name=region_name)
    table = ddb.Table(table_name)

    expr_names = {f"#k{idx}": key for idx, key in enumerate(key_names)}
    projection = ", ".join(expr_names.keys())

    keys_to_delete: list[dict[str, Any]] = []
    scan_kwargs: dict[str, Any] = {
        "ProjectionExpression": projection,
        "ExpressionAttributeNames": expr_names,
    }
    while True:
        resp = table.scan(**scan_kwargs)
        for item in resp.get("Items", []):
            keys_to_delete.append({key: item[key] for key in key_names})
        last_key = resp.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key

    if keys_to_delete:
        with table.batch_writer() as batch:
            for key_obj in keys_to_delete:
                batch.delete_item(Key=key_obj)

    return len(keys_to_delete)


def seed_timetable(
    table_name: str,
    *,
    service_date: str | None = None,
    relative_to: datetime | None = None,
    start_in_minutes: int | None = None,
    run_id: str | None = None,
    clear_tables: bool = False,
    clear_all_tables: bool = False,
    train_state_table: str | None = None,
    trips_table: str | None = None,
    trips_by_train_table: str | None = None,
    alert_log_table: str | None = None,
    dry_run: bool = False,
    ddb_resource: Any = None,
    region_name: str | None = None,
) -> list[dict[str, Any]]:
    """Generate and optionally write fictional timetable records to DynamoDB."""
    items = build_timetable_items(
        service_date=service_date,
        relative_to=relative_to,
        start_in_minutes=start_in_minutes,
        run_id=run_id,
    )
    if dry_run:
        return items

    ddb = ddb_resource or boto3.resource("dynamodb", region_name=region_name)

    if clear_tables or clear_all_tables:
        clear_table_items(table_name, ("station", "departureTrainKey"), ddb_resource=ddb)
        if train_state_table:
            clear_table_items(train_state_table, ("trainId",), ddb_resource=ddb)
    if clear_all_tables:
        if trips_table:
            clear_table_items(trips_table, ("tripId",), ddb_resource=ddb)
        if trips_by_train_table:
            clear_table_items(trips_by_train_table, ("trainId", "tripId"), ddb_resource=ddb)
        if alert_log_table:
            clear_table_items(alert_log_table, ("alertKey",), ddb_resource=ddb)

    table = ddb.Table(table_name)
    with table.batch_writer() as batch:
        for item in items:
            batch.put_item(Item=item)
    return items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Seed Fog Mode fictional timetable into DynamoDB (simulation only)."
    )
    parser.add_argument(
        "--table",
        default=os.environ.get(ENV_TIMETABLE_TABLE, "fogmode-dev-timetable"),
        help="Target DynamoDB Timetable table name",
    )
    parser.add_argument(
        "--train-state-table",
        default=os.environ.get(ENV_TRAIN_STATE_TABLE, "fogmode-dev-train-state"),
        help="TrainState table cleared when --clear is used",
    )
    parser.add_argument(
        "--trips-table",
        default=os.environ.get(ENV_TRIPS_TABLE, "fogmode-dev-trips"),
        help="Trips table cleared when --clear-all is used",
    )
    parser.add_argument(
        "--trips-by-train-table",
        default=os.environ.get(ENV_TRIPS_BY_TRAIN_TABLE, "fogmode-dev-trips-by-train"),
        help="TripsByTrain table cleared when --clear-all is used",
    )
    parser.add_argument(
        "--alert-log-table",
        default=os.environ.get(ENV_ALERT_LOG_TABLE, "fogmode-dev-alert-log"),
        help="AlertLog table cleared when --clear-all is used",
    )
    parser.add_argument(
        "--date",
        default=default_service_date(),
        help="Journey service date in YYYY-MM-DD UTC (ignored when --relative/--start-in is set)",
    )
    parser.add_argument(
        "--relative",
        action="store_true",
        help="Anchor T101 arrival relative to current UTC time (default +30 minutes)",
    )
    parser.add_argument(
        "--start-in",
        type=int,
        default=None,
        help="Minutes from now until T101 arrives (implies --relative)",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Optional suffix for trainIds (e.g. 'r2' -> T101-r2) for isolated demo runs",
    )
    parser.add_argument(
        "--clear",
        action="store_true",
        help="Clear Timetable and TrainState tables before seeding",
    )
    parser.add_argument(
        "--clear-all",
        action="store_true",
        help="Clear all 5 demo DynamoDB tables before seeding",
    )
    parser.add_argument("--region", default=None, help="AWS region override")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print generated items without writing to DynamoDB",
    )
    args = parser.parse_args(argv)

    use_relative = args.relative or args.start_in is not None
    relative_to = datetime.now(timezone.utc) if use_relative else None
    start_in_minutes = (30 if args.start_in is None else args.start_in) if use_relative else None

    items = seed_timetable(
        args.table,
        service_date=None if use_relative else args.date,
        relative_to=relative_to,
        start_in_minutes=start_in_minutes,
        run_id=args.run_id,
        clear_tables=args.clear,
        clear_all_tables=args.clear_all,
        train_state_table=args.train_state_table,
        trips_table=args.trips_table,
        trips_by_train_table=args.trips_by_train_table,
        alert_log_table=args.alert_log_table,
        dry_run=args.dry_run,
        region_name=args.region,
    )
    if args.dry_run:
        print(json.dumps(items, indent=2))
    else:
        first = items[0]
        print(
            f"Seeded {len(items)} fictional timetable services into {args.table} "
            f"(first train {first['trainId']} arrives {first['scheduledArrival']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
