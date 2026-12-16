"""Shared pytest fixtures for offline AWS mocking in Fog Mode."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def aws_test_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide dummy AWS credentials and canonical table/function env vars for tests."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SECURITY_TOKEN", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")

    monkeypatch.setenv("TRAIN_STATE_TABLE", "fogmode-train-state")
    monkeypatch.setenv("TRIPS_TABLE", "fogmode-trips")
    monkeypatch.setenv("TRIPS_BY_TRAIN_TABLE", "fogmode-trips-by-train")
    monkeypatch.setenv("ALERT_LOG_TABLE", "fogmode-alert-log")
    monkeypatch.setenv("TIMETABLE_TABLE", "fogmode-timetable")
    monkeypatch.setenv("RISK_FUNCTION_NAME", "fogmode-risk-fn")
    monkeypatch.setenv("ALERT_FUNCTION_NAME", "fogmode-alert-fn")
    monkeypatch.setenv("SNS_TOPIC_ARN", "arn:aws:sns:us-east-1:123456789012:fogmode-alerts")
    monkeypatch.setenv("EVENT_BUS_NAME", "fogmode-bus")
