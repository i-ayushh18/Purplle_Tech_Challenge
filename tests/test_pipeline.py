# PROMPT: Write pytest unit tests for pipeline modules: SessionTracker
# (ENTRY/EXIT/REENTRY state machine), make_event schema compliance (UUID,
# EventType enum, confidence bounds), and mock_generator event catalogue.
# Do not import ultralytics or cv2 — test schema logic only.
#
# CHANGES MADE: Added group-entry test (3 ENTRY events for 3 track IDs);
# verified REENTRY does not create second visitor_id; checked all event_type
# values against EventType enum.

import uuid
from datetime import datetime, timezone

import pytest
from app.models import EventType, StoreEvent
from pipeline.emit import make_event
from pipeline.mock_generator import generate_demo_events
from pipeline.tracker import SessionTracker

# ── SessionTracker ─────────────────────────────────────────────────────────────


class TestSessionTracker:
    def test_new_track_produces_entry(self):
        tracker = SessionTracker()
        visitor_id, event_type = tracker.on_entry(track_id=1)
        assert event_type == "ENTRY"
        assert visitor_id.startswith("VIS_")

    def test_exit_returns_same_visitor_id(self):
        tracker = SessionTracker()
        visitor_id, _ = tracker.on_entry(track_id=1)
        exited = tracker.on_exit(track_id=1)
        assert exited == visitor_id

    def test_reentry_produces_reentry_event_not_new_entry(self):
        tracker = SessionTracker()
        vid, _ = tracker.on_entry(track_id=1)
        tracker.on_exit(track_id=1)
        vid2, event_type = tracker.on_entry(track_id=1)
        assert event_type == "REENTRY"
        assert vid2 == vid  # same visitor, not a new one

    def test_different_tracks_get_different_visitor_ids(self):
        tracker = SessionTracker()
        vid1, _ = tracker.on_entry(track_id=1)
        vid2, _ = tracker.on_entry(track_id=2)
        assert vid1 != vid2

    def test_group_entry_three_tracks_three_entries(self):
        """3 simultaneous track IDs must yield 3 separate ENTRY visitor_ids."""
        tracker = SessionTracker()
        results = [tracker.on_entry(tid) for tid in (10, 11, 12)]
        event_types = [r[1] for r in results]
        visitor_ids = [r[0] for r in results]
        assert all(et == "ENTRY" for et in event_types)
        assert len(set(visitor_ids)) == 3

    def test_exit_unknown_track_returns_none(self):
        tracker = SessionTracker()
        assert tracker.on_exit(999) is None

    def test_session_seq_increments(self):
        tracker = SessionTracker()
        vid, _ = tracker.on_entry(track_id=1)
        seq1 = tracker.next_seq(vid)
        seq2 = tracker.next_seq(vid)
        assert seq2 > seq1


# ── make_event / emit ──────────────────────────────────────────────────────────


class TestMakeEvent:
    BASE_TS = datetime(2026, 3, 3, 14, 0, 0, tzinfo=timezone.utc)

    def _build(self, **kwargs):
        defaults = dict(
            store_id="STORE_BLR_002",
            camera_id="CAM_ENTRY_01",
            visitor_id="VIS_000001",
            event_type="ENTRY",
            timestamp=self.BASE_TS,
        )
        defaults.update(kwargs)
        return make_event(**defaults)

    def test_event_id_is_uuid(self):
        evt = self._build()
        uuid.UUID(evt["event_id"])  # raises if invalid

    def test_event_type_in_enum(self):
        for et in EventType:
            evt = self._build(event_type=et.value)
            assert evt["event_type"] == et.value

    def test_confidence_bounds(self):
        evt = self._build(confidence=0.75)
        assert 0.0 <= evt["confidence"] <= 1.0

    def test_is_staff_flag_stored(self):
        evt = self._build(is_staff=True)
        assert evt["is_staff"] is True

    def test_metadata_queue_depth(self):
        evt = self._build(
            event_type="BILLING_QUEUE_JOIN", queue_depth=4, zone_id="BILLING"
        )
        assert evt["metadata"]["queue_depth"] == 4

    def test_pydantic_validation_passes(self):
        """make_event output must be accepted by StoreEvent."""
        evt = self._build()
        model = StoreEvent.model_validate(evt)
        assert model.store_id == "STORE_BLR_002"

    def test_zone_dwell_sets_dwell_ms(self):
        evt = self._build(event_type="ZONE_DWELL", zone_id="SKINCARE", dwell_ms=32000)
        assert evt["dwell_ms"] == 32000


# ── mock_generator ─────────────────────────────────────────────────────────────


class TestMockGenerator:
    def setup_method(self):
        self.events = generate_demo_events()

    def test_produces_events(self):
        assert len(self.events) > 0

    def test_all_events_have_unique_event_ids(self):
        ids = [e["event_id"] for e in self.events]
        assert len(ids) == len(set(ids))

    def test_contains_entry_events(self):
        types = {e["event_type"] for e in self.events}
        assert "ENTRY" in types

    def test_contains_reentry_event(self):
        types = {e["event_type"] for e in self.events}
        assert "REENTRY" in types

    def test_contains_billing_queue_abandon(self):
        types = {e["event_type"] for e in self.events}
        assert "BILLING_QUEUE_ABANDON" in types

    def test_staff_flagged(self):
        staff_events = [e for e in self.events if e["is_staff"]]
        assert len(staff_events) > 0

    def test_schema_valid_for_all_events(self):
        """Every generated event must pass Pydantic validation."""
        for evt in self.events:
            StoreEvent.model_validate(evt)

    def test_group_entry_three_events(self):
        """The mock generates 3 simultaneous ENTRY events for group entry scenario."""
        entry_events = [e for e in self.events if e["event_type"] == "ENTRY"]
        assert len(entry_events) >= 3

    def test_confidence_in_valid_range(self):
        for evt in self.events:
            assert 0.0 <= evt["confidence"] <= 1.0