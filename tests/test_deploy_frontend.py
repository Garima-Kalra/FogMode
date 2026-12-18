"""Tests for scripts/deploy_frontend.py (frontend upload to S3)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import boto3
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from deploy_frontend import FRONTEND_DIR, config_js, empty_bucket, upload_frontend  # noqa: E402

BUCKET = "fogmode-frontend-test"
API = "https://abc123.execute-api.ap-southeast-2.amazonaws.com/prod"


def _bucket():
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=BUCKET)
    return s3


@mock_aws
def test_uploads_site_with_generated_config_and_content_types() -> None:
    s3 = _bucket()

    keys = upload_frontend(s3, BUCKET, API)

    assert "index.html" in keys and "app.js" in keys and keys[-1] == "config.js"
    assert keys.count("config.js") == 1  # the local config.js is never uploaded
    index = s3.get_object(Bucket=BUCKET, Key="index.html")
    assert index["ContentType"] == "text/html; charset=utf-8"
    assert index["Body"].read() == (FRONTEND_DIR / "index.html").read_bytes()
    assert s3.get_object(Bucket=BUCKET, Key="styles.css")["ContentType"].startswith("text/css")
    config = s3.get_object(Bucket=BUCKET, Key="config.js")
    assert config["ContentType"].startswith("text/javascript")
    assert f'"apiBaseUrl": "{API}"' in config["Body"].read().decode()


def test_config_js_is_valid_assignment() -> None:
    text = config_js("")
    body = text.split("window.FOGMODE_CONFIG = ", 1)[1].rstrip().rstrip(";")
    assert json.loads(body) == {"apiBaseUrl": "", "pollSeconds": 5}


@mock_aws
def test_empty_bucket_removes_everything() -> None:
    s3 = _bucket()
    upload_frontend(s3, BUCKET, API)

    assert empty_bucket(s3, BUCKET) > 0
    assert s3.list_objects_v2(Bucket=BUCKET).get("KeyCount") == 0
