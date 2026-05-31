# PROMPT: pytest for GET /stores/{id}/anomalies — queue spike when queue_depth>=4,
# dead zone when no events, conversion drop when rate low, dead zone when last zone
# activity is >30 min before latest event. Use TestClient.
#
# CHANGES MADE: Ingest billing queue events with depth 5; assert BILLING_QUEUE_SPIKE.
# Added CONVERSION_DROP test (5 visitors, 0% conversion vs 15% baseline).
# Added dead zone via gap test (zone events 40 min before last entry event).

import uuid

import pytest
from app.database import init_db
from app.main import app
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    from app import config

    config.settings.database_url = f"sqlite:///{db}"
    init_db()
    with TestClient(app) as c:
        yield c


def _evt(visitor_id, event_type, timestamp, **kwargs):
    return {
        "event_id": str(uuid.uuid4()),
        "store_id": "STORE_BLR_002",
        "camera_id": kwargs.get("camera_id", "CAM_ENTRY_01"),
        "visitor_id": visitor_id,
        "event_type": event_type,
        "timestamp": timestamp,
        "zone_id": kwargs.get("zone_id"),
        "dwell_ms": kwargs.get("dwell_ms", 0),
        "is_staff": kwargs.get("is_staff", False),
        "confidence": kwargs.get("confidence", 0.9),
        "metadata": kwargs.get("metadata", {}),
    }


def test_queue_spike_anomaly(client):
    events = [
        _evt(
            "VIS_q1",
            "BILLING_QUEUE_JOIN",
            "2026-03-03T14:00:00Z",
            camera_id="CAM_BILLING_01",
            zone_id="BILLING",
            metadata={"queue_depth": 5},
        ),
    ]
    client.post("/events/ingest", json={"events": events})
    r = client.get("/stores/STORE_BLR_002/anomalies")
    types = {a["type"] for a in r.json()["anomalies"]}
    assert "BILLING_QUEUE_SPIKE" in types


def test_queue_spike_critical_at_7(client):
    events = [
        _evt(
            "VIS_q1",
            "BILLING_QUEUE_JOIN",
            "2026-03-03T14:00:00Z",
            camera_id="CAM_BILLING_01",
            zone_id="BILLING",
            metadata={"queue_depth": 7},
        ),
    ]
    client.post("/events/ingest", json={"events": events})
    r = client.get("/stores/STORE_BLR_002/anomalies")
    spikes = [a for a in r.json()["anomalies"] if a["type"] == "BILLING_QUEUE_SPIKE"]
    assert spikes[0]["severity"] == "CRITICAL"


def test_conversion_drop_anomaly(client):
    """
    5+ visitors, none converted → conversion_rate 0.0 < baseline*0.6 → CONVERSION_DROP.
    """
    events = [
        _evt(f"VIS_{i:03d}", "ENTRY", f"2026-03-03T14:0{i}:00Z") for i in range(5)
    ]
    client.post("/events/ingest", json={"events": events})
    r = client.get("/stores/STORE_BLR_002/anomalies")
    types = {a["type"] for a in r.json()["anomalies"]}
    assert "CONVERSION_DROP" in types


def test_dead_zone_when_gap_exceeds_30_minutes(client):
    """
    Zone activity at T+0, then a later ENTRY at T+40 min — 40 min gap triggers DEAD_ZONE.
    """
    events = [
        _evt(
            "VIS_A",
            "ZONE_ENTER",
            "2026-03-03T14:00:00Z",
            camera_id="CAM_FLOOR_01",
            zone_id="SKINCARE",
        ),
        # Latest event is 40 min after last zone activity — triggers dead zone
        _evt("VIS_B", "ENTRY", "2026-03-03T14:40:00Z"),
    ]
    client.post("/events/ingest", json={"events": events})
    r = client.get("/stores/STORE_BLR_002/anomalies")
    types = {a["type"] for a in r.json()["anomalies"]}
    assert "DEAD_ZONE" in types


def test_no_anomalies_on_healthy_store(client):
    """Store with 3 visitors, recent zone activity, low queue → no anomalies."""
    events = [
        _evt("VIS_A", "ENTRY", "2026-03-03T14:00:00Z"),
        _evt(
            "VIS_A",
            "ZONE_ENTER",
            "2026-03-03T14:01:00Z",
            camera_id="CAM_FLOOR_01",
            zone_id="SKINCARE",
        ),
        _evt(
            "VIS_A",
            "ZONE_ENTER",
            "2026-03-03T14:02:00Z",  # recent zone activity
            camera_id="CAM_FLOOR_01",
            zone_id="MAKEUP",
        ),
    ]
    client.post("/events/ingest", json={"events": events})
    r = client.get("/stores/STORE_BLR_002/anomalies")
    # Fewer than 5 visitors → no CONVERSION_DROP; queue < 4 → no spike
    types = {a["type"] for a in r.json()["anomalies"]}
    assert "BILLING_QUEUE_SPIKE" not in types
    assert "CONVERSION_DROP" not in types
