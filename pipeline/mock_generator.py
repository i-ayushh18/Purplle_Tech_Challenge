"""
Generate explainable demo events for proto — no CCTV required.

Simulates: 3 customers, 1 staff, 1 re-entry, billing queue, one conversion window.
"""

from datetime import datetime, timedelta, timezone

from pipeline.emit import make_event, write_jsonl

STORE = "STORE_BLR_002"
BASE = datetime(2026, 3, 3, 14, 0, 0, tzinfo=timezone.utc)


def generate_demo_events() -> list[dict]:
    events: list[dict] = []
    seq = 0

    def add(visitor: str, et: str, offset_s: int, **kwargs):
        nonlocal seq
        seq += 1
        kwargs.setdefault("session_seq", seq)
        events.append(
            make_event(
                store_id=STORE,
                camera_id=kwargs.pop("camera_id", "CAM_ENTRY_01"),
                visitor_id=visitor,
                event_type=et,
                timestamp=BASE + timedelta(seconds=offset_s),
                **kwargs,
            )
        )

    # Customer A — full journey + conversion
    add("VIS_DEMO_001", "ENTRY", 60, confidence=0.92)
    add("VIS_DEMO_001", "ZONE_ENTER", 120, zone_id="SKINCARE", camera_id="CAM_FLOOR_01")
    add(
        "VIS_DEMO_001",
        "ZONE_DWELL",
        150,
        zone_id="SKINCARE",
        dwell_ms=32000,
        camera_id="CAM_FLOOR_01",
        sku_zone="MOISTURISER",
    )
    add(
        "VIS_DEMO_001",
        "BILLING_QUEUE_JOIN",
        400,
        zone_id="BILLING",
        camera_id="CAM_BILLING_01",
        queue_depth=2,
    )
    add("VIS_DEMO_001", "EXIT", 500, confidence=0.88)

    # Customer B — abandons billing
    add("VIS_DEMO_002", "ENTRY", 70, confidence=0.89)
    add(
        "VIS_DEMO_002",
        "BILLING_QUEUE_JOIN",
        200,
        zone_id="BILLING",
        camera_id="CAM_BILLING_01",
        queue_depth=3,
    )
    add(
        "VIS_DEMO_002",
        "BILLING_QUEUE_ABANDON",
        280,
        zone_id="BILLING",
        camera_id="CAM_BILLING_01",
    )
    add("VIS_DEMO_002", "EXIT", 320)

    # Staff — excluded from metrics
    add("VIS_STAFF_01", "ENTRY", 80, is_staff=True, confidence=0.95)
    add(
        "VIS_STAFF_01",
        "ZONE_ENTER",
        100,
        zone_id="BILLING",
        camera_id="CAM_FLOOR_01",
        is_staff=True,
    )

    # Customer C — re-entry
    add("VIS_DEMO_003", "ENTRY", 90)
    add("VIS_DEMO_003", "EXIT", 150)
    add("VIS_DEMO_003", "REENTRY", 200)
    add("VIS_DEMO_003", "EXIT", 260)

    # Group entry — 3 ENTRY events (PDF requirement)
    for i, off in enumerate((300, 301, 302), start=4):
        add(f"VIS_DEMO_00{i}", "ENTRY", off, confidence=0.78 + i * 0.02)

    return events


def main() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    out = root / "data" / "generated_events.jsonl"
    events = generate_demo_events()
    write_jsonl(events, str(out))
    print(f"Wrote {len(events)} events to {out}")


if __name__ == "__main__":
    main()
