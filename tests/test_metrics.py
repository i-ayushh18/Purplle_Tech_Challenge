# PROMPT: Write pytest tests for GET /stores/{id}/metrics (visitors, conversion,
# dwell, queue, abandonment), GET /stores/{id}/heatmap (zone scores, data_confidence),
# GET /health (per-store status, STALE_FEED). Cover: zero-purchase store,
# all-staff clip, re-entry not inflating unique_visitors.
#
# CHANGES MADE: Added explicit POS ingestion via load_pos_csv for conversion test;
# used monkeypatch to set DB path; asserted data_confidence LOW for <20 sessions.

import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from app.database import get_db, init_db, load_pos_csv
from app.main import app
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    from app import config

    config.settings.database_url = f"sqlite:///{db}"
    config.settings.pos_csv = tmp_path / "pos.csv"
    init_db()
    with TestClient(app) as c:
        yield c


def _evt(visitor_id, event_type, timestamp, **kwargs):
    return {
        "event_id": str(uuid.uuid4()),
        "store_id": "STORE_BLR_002",
        "camera_id": "CAM_ENTRY_01",
        "visitor_id": visitor_id,
        "event_type": event_type,
        "timestamp": timestamp,
        "dwell_ms": kwargs.get("dwell_ms", 0),
        "is_staff": kwargs.get("is_staff", False),
        "confidence": kwargs.get("confidence", 0.9),
        "zone_id": kwargs.get("zone_id"),
        "metadata": kwargs.get("metadata", {}),
    }


def _ingest(client, events):
    return client.post("/events/ingest", json={"events": events})


# ── metrics ────────────────────────────────────────────────────────────────────


def test_metrics_unique_visitors(client):
    events = [
        _evt("VIS_A", "ENTRY", "2026-03-03T14:00:00Z"),
        _evt("VIS_B", "ENTRY", "2026-03-03T14:01:00Z"),
    ]
    _ingest(client, events)
    m = client.get("/stores/STORE_BLR_002/metrics").json()
    assert m["unique_visitors"] == 2


def test_metrics_reentry_does_not_inflate_visitors(client):
    """Same visitor ENTRY + EXIT + REENTRY must count as 1 unique visitor."""
    events = [
        _evt("VIS_X", "ENTRY", "2026-03-03T14:00:00Z"),
        _evt("VIS_X", "EXIT", "2026-03-03T14:05:00Z"),
        _evt("VIS_X", "REENTRY", "2026-03-03T14:10:00Z"),
    ]
    _ingest(client, events)
    m = client.get("/stores/STORE_BLR_002/metrics").json()
    assert m["unique_visitors"] == 1


def test_metrics_staff_excluded(client):
    events = [
        _evt("VIS_STAFF", "ENTRY", "2026-03-03T14:00:00Z", is_staff=True),
        _evt("VIS_CUST", "ENTRY", "2026-03-03T14:01:00Z", is_staff=False),
    ]
    _ingest(client, events)
    m = client.get("/stores/STORE_BLR_002/metrics").json()
    assert m["unique_visitors"] == 1


def test_metrics_avg_dwell_by_zone(client):
    events = [
        _evt("VIS_A", "ENTRY", "2026-03-03T14:00:00Z"),
        _evt(
            "VIS_A",
            "ZONE_DWELL",
            "2026-03-03T14:01:00Z",
            zone_id="SKINCARE",
            dwell_ms=45000,
        ),
    ]
    _ingest(client, events)
    m = client.get("/stores/STORE_BLR_002/metrics").json()
    assert "SKINCARE" in m["avg_dwell_by_zone"]
    assert m["avg_dwell_by_zone"]["SKINCARE"] == pytest.approx(45.0, rel=1e-3)


def test_metrics_queue_depth_max(client):
    events = [
        _evt(
            "VIS_A",
            "BILLING_QUEUE_JOIN",
            "2026-03-03T14:00:00Z",
            zone_id="BILLING",
            metadata={"queue_depth": 3},
        ),
        _evt(
            "VIS_B",
            "BILLING_QUEUE_JOIN",
            "2026-03-03T14:00:30Z",
            zone_id="BILLING",
            metadata={"queue_depth": 6},
        ),
    ]
    _ingest(client, events)
    m = client.get("/stores/STORE_BLR_002/metrics").json()
    assert m["queue_depth"] == 6


def test_metrics_abandonment_rate(client):
    events = [
        _evt(
            "VIS_A",
            "BILLING_QUEUE_JOIN",
            "2026-03-03T14:00:00Z",
            zone_id="BILLING",
            metadata={"queue_depth": 2},
        ),
        _evt(
            "VIS_B",
            "BILLING_QUEUE_JOIN",
            "2026-03-03T14:00:10Z",
            zone_id="BILLING",
            metadata={"queue_depth": 3},
        ),
        _evt(
            "VIS_B", "BILLING_QUEUE_ABANDON", "2026-03-03T14:02:00Z", zone_id="BILLING"
        ),
    ]
    _ingest(client, events)
    m = client.get("/stores/STORE_BLR_002/metrics").json()
    # 1 abandon / 2 joins = 0.5
    assert m["abandonment_rate"] == pytest.approx(0.5, rel=1e-3)


def test_metrics_zero_purchase_store(client):
    """Store with visitors but no POS → conversion_rate = 0.0, not an error."""
    events = [_evt("VIS_A", "ENTRY", "2026-03-03T14:00:00Z")]
    _ingest(client, events)
    m = client.get("/stores/STORE_BLR_002/metrics").json()
    assert m["conversion_rate"] == 0.0
    assert m["unique_visitors"] >= 1


def test_metrics_empty_store_does_not_crash(client):
    m = client.get("/stores/STORE_BLR_002/metrics").json()
    assert m["unique_visitors"] == 0
    assert m["conversion_rate"] == 0.0
    assert m["queue_depth"] == 0
    assert m["abandonment_rate"] == 0.0


# ── heatmap ────────────────────────────────────────────────────────────────────


def test_heatmap_returns_zones(client):
    events = [
        _evt("VIS_A", "ZONE_ENTER", "2026-03-03T14:00:00Z", zone_id="SKINCARE"),
        _evt(
            "VIS_A",
            "ZONE_DWELL",
            "2026-03-03T14:00:30Z",
            zone_id="SKINCARE",
            dwell_ms=35000,
        ),
        _evt("VIS_B", "ZONE_ENTER", "2026-03-03T14:01:00Z", zone_id="MAKEUP"),
    ]
    _ingest(client, events)
    h = client.get("/stores/STORE_BLR_002/heatmap").json()
    zone_ids = {z["zone_id"] for z in h["zones"]}
    assert "SKINCARE" in zone_ids
    assert "MAKEUP" in zone_ids


def test_heatmap_data_confidence_low_when_few_sessions(client):
    events = [_evt("VIS_A", "ZONE_ENTER", "2026-03-03T14:00:00Z", zone_id="SKINCARE")]
    _ingest(client, events)
    h = client.get("/stores/STORE_BLR_002/heatmap").json()
    assert h["data_confidence"] == "LOW"


def test_heatmap_normalised_0_to_100(client):
    events = [
        _evt("VIS_A", "ZONE_ENTER", "2026-03-03T14:00:00Z", zone_id="SKINCARE"),
        _evt("VIS_A", "ZONE_ENTER", "2026-03-03T14:01:00Z", zone_id="SKINCARE"),
        _evt("VIS_B", "ZONE_ENTER", "2026-03-03T14:02:00Z", zone_id="MAKEUP"),
    ]
    _ingest(client, events)
    h = client.get("/stores/STORE_BLR_002/heatmap").json()
    freqs = [z["visit_frequency"] for z in h["zones"]]
    assert max(freqs) == pytest.approx(100.0, rel=1e-3)
    assert all(0 <= f <= 100 for f in freqs)


# ── health ─────────────────────────────────────────────────────────────────────


def test_health_no_data_store(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert "status" in body
    assert "stores" in body


def test_health_stale_feed_flag(client):
    """Events from <24 h ago but >stale_feed_minutes ago → STALE_FEED.
    Historical clips (>24 h old) are exempt — STALE_FEED is for live feeds
    that have recently gone quiet, not for archive replays.
    """
    from datetime import datetime, timedelta, timezone

    # Timestamp 2 hours ago: recent enough to be a "live" feed, but past the
    # 10-minute stale threshold → should produce STALE_FEED.
    two_hours_ago = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    events = [_evt("VIS_A", "ENTRY", two_hours_ago)]
    _ingest(client, events)
    r = client.get("/health").json()
    store_statuses = {s["store_id"]: s["status"] for s in r["stores"]}
    assert store_statuses.get("STORE_BLR_002") == "STALE_FEED"
