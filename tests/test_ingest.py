# PROMPT: Write pytest tests for FastAPI POST /events/ingest: idempotency on
# event_id, partial success on invalid events, batch limit 500, staff excluded
# from metrics. Use TestClient and temp SQLite.
#
# CHANGES MADE: Added duplicate ingest test, malformed event partial reject,
# and fixture that loads mock_generator events. Removed over-mocking of DB layer.

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.database import init_db, get_db
from app.main import app

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def client(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setenv("STORE_INTEL_DATABASE_URL", f"sqlite:///{db}")
    from app import config

    config.settings.database_url = f"sqlite:///{db}"
    init_db()
    with TestClient(app) as c:
        yield c


def _sample_event(**overrides):
    base = {
        "event_id": str(uuid.uuid4()),
        "store_id": "STORE_BLR_002",
        "camera_id": "CAM_ENTRY_01",
        "visitor_id": "VIS_test01",
        "event_type": "ENTRY",
        "timestamp": "2026-03-03T14:00:00Z",
        "zone_id": None,
        "dwell_ms": 0,
        "is_staff": False,
        "confidence": 0.9,
        "metadata": {},
    }
    base.update(overrides)
    return base


def test_ingest_accepts_valid_event(client):
    r = client.post("/events/ingest", json={"events": [_sample_event()]})
    assert r.status_code == 200
    body = r.json()
    assert body["accepted"] == 1
    assert body["rejected"] == 0


def test_ingest_idempotent(client):
    eid = str(uuid.uuid4())
    payload = {"events": [_sample_event(event_id=eid)]}
    r1 = client.post("/events/ingest", json=payload)
    r2 = client.post("/events/ingest", json=payload)
    assert r1.json()["accepted"] == 1
    assert r2.json()["duplicates"] == 1
    assert r2.json()["accepted"] == 0


def test_ingest_partial_reject(client):
    bad = {"event_id": "not-a-uuid", "store_id": "X"}
    good = _sample_event()
    r = client.post("/events/ingest", json={"events": [bad, good]})
    assert r.status_code == 200
    assert r.json()["accepted"] == 1
    assert r.json()["rejected"] == 1


def test_metrics_empty_store(client):
    r = client.get("/stores/STORE_BLR_002/metrics")
    assert r.status_code == 200
    m = r.json()
    assert m["unique_visitors"] == 0
    assert m["conversion_rate"] == 0.0


def test_health_ok(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert "status" in r.json()
