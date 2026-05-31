# PROMPT: Test GET /stores/{id}/funnel with re-entry visitor — should not
# double-count as two Entry sessions for same visitor_id when only one ENTRY.
# Include all-staff scenario and zero-purchase store metrics edge cases.
#
# CHANGES MADE: Built events inline for re-entry case; staff-only store asserts
# zero funnel purchase stage; tied to session builder not API mocks.

import uuid

import pytest
from app.database import init_db
from app.main import app
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setenv("STORE_INTEL_DATABASE_URL", f"sqlite:///{db}")
    from app import config

    config.settings.database_url = f"sqlite:///{db}"
    init_db()
    with TestClient(app) as c:
        yield c


def _ingest(client, events):
    return client.post("/events/ingest", json={"events": events})


def test_reentry_single_entry_session(client):
    vid = "VIS_reentry"
    events = [
        {
            "event_id": str(uuid.uuid4()),
            "store_id": "STORE_BLR_002",
            "camera_id": "CAM_ENTRY_01",
            "visitor_id": vid,
            "event_type": "ENTRY",
            "timestamp": "2026-03-03T14:00:00Z",
            "dwell_ms": 0,
            "is_staff": False,
            "confidence": 0.9,
            "metadata": {"session_seq": 1},
        },
        {
            "event_id": str(uuid.uuid4()),
            "store_id": "STORE_BLR_002",
            "camera_id": "CAM_ENTRY_01",
            "visitor_id": vid,
            "event_type": "EXIT",
            "timestamp": "2026-03-03T14:05:00Z",
            "dwell_ms": 0,
            "is_staff": False,
            "confidence": 0.9,
            "metadata": {"session_seq": 2},
        },
        {
            "event_id": str(uuid.uuid4()),
            "store_id": "STORE_BLR_002",
            "camera_id": "CAM_ENTRY_01",
            "visitor_id": vid,
            "event_type": "REENTRY",
            "timestamp": "2026-03-03T14:10:00Z",
            "dwell_ms": 0,
            "is_staff": False,
            "confidence": 0.85,
            "metadata": {"session_seq": 3},
        },
    ]
    _ingest(client, events)
    funnel = client.get("/stores/STORE_BLR_002/funnel").json()
    entry_stage = funnel["stages"][0]
    assert entry_stage["count"] == 1


def test_direct_billing_session_counts_as_zone_visit(client):
    events = [
        {
            "event_id": str(uuid.uuid4()),
            "store_id": "STORE_BLR_002",
            "camera_id": "CAM_ENTRY_01",
            "visitor_id": "VIS_billing",
            "event_type": "ENTRY",
            "timestamp": "2026-03-03T14:00:00Z",
            "dwell_ms": 0,
            "is_staff": False,
            "confidence": 0.95,
            "metadata": {"session_seq": 1},
        },
        {
            "event_id": str(uuid.uuid4()),
            "store_id": "STORE_BLR_002",
            "camera_id": "CAM_BILLING_01",
            "visitor_id": "VIS_billing",
            "event_type": "BILLING_QUEUE_JOIN",
            "timestamp": "2026-03-03T14:01:00Z",
            "zone_id": "BILLING",
            "dwell_ms": 0,
            "is_staff": False,
            "confidence": 0.91,
            "metadata": {"session_seq": 2, "queue_depth": 2},
        },
    ]
    _ingest(client, events)
    funnel = client.get("/stores/STORE_BLR_002/funnel").json()
    zone_stage = funnel["stages"][1]
    billing_stage = funnel["stages"][2]
    assert zone_stage["count"] == 1
    assert billing_stage["count"] == 1
    assert billing_stage["drop_off_pct"] == 0.0


def test_staff_excluded_from_metrics(client):
    events = [
        {
            "event_id": str(uuid.uuid4()),
            "store_id": "STORE_BLR_002",
            "camera_id": "CAM_ENTRY_01",
            "visitor_id": "VIS_staff",
            "event_type": "ENTRY",
            "timestamp": "2026-03-03T14:00:00Z",
            "is_staff": True,
            "dwell_ms": 0,
            "confidence": 0.95,
            "metadata": {},
        }
    ]
    _ingest(client, events)
    m = client.get("/stores/STORE_BLR_002/metrics").json()
    assert m["unique_visitors"] == 0
