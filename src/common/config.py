"""Environment configuration loader for Fog Mode Lambdas and scripts."""

from __future__ import annotations

import os
from dataclasses import dataclass

ENV_TRAIN_STATE_TABLE = "TRAIN_STATE_TABLE"
ENV_TRIPS_TABLE = "TRIPS_TABLE"
ENV_TRIPS_BY_TRAIN_TABLE = "TRIPS_BY_TRAIN_TABLE"
ENV_ALERT_LOG_TABLE = "ALERT_LOG_TABLE"
ENV_TIMETABLE_TABLE = "TIMETABLE_TABLE"
ENV_RISK_FUNCTION_NAME = "RISK_FUNCTION_NAME"
ENV_ALERT_FUNCTION_NAME = "ALERT_FUNCTION_NAME"
ENV_SNS_TOPIC_ARN = "SNS_TOPIC_ARN"
ENV_EVENT_BUS_NAME = "EVENT_BUS_NAME"

ALL_ENV_VARS: tuple[str, ...] = (
    ENV_TRAIN_STATE_TABLE,
    ENV_TRIPS_TABLE,
    ENV_TRIPS_BY_TRAIN_TABLE,
    ENV_ALERT_LOG_TABLE,
    ENV_TIMETABLE_TABLE,
    ENV_RISK_FUNCTION_NAME,
    ENV_ALERT_FUNCTION_NAME,
    ENV_SNS_TOPIC_ARN,
    ENV_EVENT_BUS_NAME,
)


@dataclass(frozen=True)
class Config:
    """Typed container for canonical Fog Mode environment variables."""

    train_state_table: str = ""
    trips_table: str = ""
    trips_by_train_table: str = ""
    alert_log_table: str = ""
    timetable_table: str = ""
    risk_function_name: str = ""
    alert_function_name: str = ""
    sns_topic_arn: str = ""
    event_bus_name: str = ""
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> Config:
        """Load configuration from process environment variables."""
        return cls(
            train_state_table=os.environ.get(ENV_TRAIN_STATE_TABLE, ""),
            trips_table=os.environ.get(ENV_TRIPS_TABLE, ""),
            trips_by_train_table=os.environ.get(ENV_TRIPS_BY_TRAIN_TABLE, ""),
            alert_log_table=os.environ.get(ENV_ALERT_LOG_TABLE, ""),
            timetable_table=os.environ.get(ENV_TIMETABLE_TABLE, ""),
            risk_function_name=os.environ.get(ENV_RISK_FUNCTION_NAME, ""),
            alert_function_name=os.environ.get(ENV_ALERT_FUNCTION_NAME, ""),
            sns_topic_arn=os.environ.get(ENV_SNS_TOPIC_ARN, ""),
            event_bus_name=os.environ.get(ENV_EVENT_BUS_NAME, ""),
            log_level=os.environ.get("LOG_LEVEL", "INFO"),
        )


def require_env(name: str) -> str:
    """Return a non-empty environment variable value or raise RuntimeError."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value
