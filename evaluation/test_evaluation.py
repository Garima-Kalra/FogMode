"""Run with: python -m pytest evaluation"""

import csv
import gzip

import pytest

from common.contracts import RiskState
from evaluation.journeys import Journey, Update, from_dutch_archive, simulate
from evaluation.metrics import baseline_policy, evaluate, model_policy, score, views

WARN = model_policy(RiskState.AT_RISK, RiskState.LIKELY_MISSED)


def journey(**overrides):
    return Journey(
        **{
            "scheduled_arrival": 60,
            "scheduled_departure": 75,
            "actual_arrival": 60,
            "actual_departure": 75,
            "actual_walk": 5,
            **overrides,
        }
    )


def test_same_seed_gives_same_journeys():
    assert simulate(20, seed=1) == simulate(20, seed=1) != simulate(20, seed=2)


def test_views_never_use_future_updates():
    late = journey(first_updates=[Update(30, 85)])
    by_time = {view.time: view for view in views(late)}
    assert by_time[29].margin == 10
    assert by_time[30].margin == -15


def test_caught_miss_lead_time_is_measured_to_actual_departure():
    missed = journey(actual_arrival=85, first_updates=[Update(30, 85)])
    result = score([missed], [list(views(missed))], WARN)
    assert result["recall"] == 1
    assert result["median_lead_min"] == 45


def test_uncaught_miss_and_false_alarm():
    silent_miss = journey(actual_arrival=85)
    scare = journey(first_updates=[Update(30, 85), Update(35, 60)])
    journeys = [silent_miss, scare]
    result = score(journeys, [list(views(j)) for j in journeys], baseline_policy(0))
    assert result["recall"] == 0
    assert result["false_alarm_rate"] == 1
    assert result["precision"] == 0


def test_evaluate_counts_misses():
    journeys = simulate(50, seed=3)
    assert evaluate(journeys)["missed"] == sum(j.missed for j in journeys)


def test_dutch_loader_uses_real_delays_and_skips_cancelled(tmp_path):
    header = [
        "Service:RDT-ID", "Service:Date", "Stop:Station code", "Stop:Arrival time",
        "Stop:Arrival delay", "Stop:Arrival cancelled", "Stop:Departure time",
        "Stop:Departure delay", "Stop:Departure cancelled",
    ]
    t = "2026-11-02T10:{:02d}:00+01:00".format
    day = "2026-11-02"
    rows = [
        ["1", day, "A", "", "", "", t(0), "1", "false"],
        ["1", day, "B", t(5), "1", "false", t(6), "2", "false"],
        ["1", day, "C", t(10), "3", "false", t(11), "4", "false"],
        ["1", day, "HUB", t(20), "9", "false", "", "", ""],
        ["2", day, "HUB", "", "", "", t(30), "2", "false"],
        ["3", day, "HUB", "", "", "", t(31), "0", "true"],
    ]
    path = tmp_path / "services.csv.gz"
    with gzip.open(path, "wt", newline="") as file:
        csv.writer(file).writerows([header, *rows])

    (only,) = from_dutch_archive(path, 10, seed=1, first_date=day, last_date=day)
    base = only.scheduled_arrival - 20
    assert only.actual_arrival - base == 29
    assert only.scheduled_departure - base == 30
    assert only.actual_departure - base == 32
    assert [(u.time - base, u.expected - base) for u in only.first_updates] == [
        (1, 21), (8, 22), (15, 24)
    ]


def test_messy_feed_sends_no_duplicate_emails():
    pytest.importorskip("moto")
    from evaluation.pipeline import run

    result = run(count=15, seed=7)
    assert result["events_rejected_by_ingest"] == result["injected_duplicates_and_late_events"] > 0
    assert result["emails_sent"] > 0
    assert result["duplicate_emails"] == 0
