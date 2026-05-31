"""Structured event emission — schema from challenge PDF."""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.models import EventMetadata, EventType, StoreEvent


def make_event(
    *,
    store_id: str,
    camera_id: str,
    visitor_id: str,
    event_type: EventType | str,
    timestamp: datetime,
    zone_id: str | None = None,
    dwell_ms: int = 0,
    is_staff: bool = False,
    confidence: float = 0.85,
    queue_depth: int | None = None,
    sku_zone: str | None = None,
    session_seq: int | None = None,
) -> dict[str, Any]:
    et = event_type if isinstance(event_type, EventType) else EventType(event_type)
    ev = StoreEvent(
        event_id=uuid.uuid4(),
        store_id=store_id,
        camera_id=camera_id,
        visitor_id=visitor_id,
        event_type=et,
        timestamp=timestamp,
        zone_id=zone_id,
        dwell_ms=dwell_ms,
        is_staff=is_staff,
        confidence=confidence,
        metadata=EventMetadata(
            queue_depth=queue_depth,
            sku_zone=sku_zone,
            session_seq=session_seq,
        ),
    )
    return ev.model_dump(mode="json")


def write_jsonl(events: list[dict[str, Any]], path: str, append: bool = False) -> None:
    """Write events to a JSONL file.

    append=True → accumulate across multiple cameras into one file.
    append=False (default) → overwrite, used when a fresh run is intended.
    """
    import json
    from pathlib import Path

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append and p.exists() else "w"
    with p.open(mode, encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, default=str) + "\n")
