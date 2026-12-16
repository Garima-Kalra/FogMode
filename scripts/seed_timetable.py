"""Seed fictional timetable entries into the DynamoDB Timetable table (owned by Lavanya)."""

from __future__ import annotations

import argparse
import json
import os
import sys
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

from common.config import ENV_TIMETABLE_TABLE  # noqa: E402
from simulator.timetable import build_timetable_items, default_service_date  # noqa: E402


def seed_timetable(
    table_name: str,
    *,
    service_date: str | None = None,
    dry_run: bool = False,
    ddb_resource: Any = None,
    region_name: str | None = None,
) -> list[dict[str, Any]]:
    """Generate and optionally write fictional timetable records to DynamoDB."""
    items = build_timetable_items(service_date=service_date)
    if dry_run:
        return items

    ddb = ddb_resource or boto3.resource("dynamodb", region_name=region_name)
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
        "--date",
        default=default_service_date(),
        help="Journey service date in YYYY-MM-DD UTC (default: today UTC)",
    )
    parser.add_argument("--region", default=None, help="AWS region override")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print generated items without writing to DynamoDB",
    )
    args = parser.parse_args(argv)

    items = seed_timetable(
        args.table,
        service_date=args.date,
        dry_run=args.dry_run,
        region_name=args.region,
    )
    if args.dry_run:
        print(json.dumps(items, indent=2))
    else:
        print(f"Seeded {len(items)} fictional timetable services for {args.date} into {args.table}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
