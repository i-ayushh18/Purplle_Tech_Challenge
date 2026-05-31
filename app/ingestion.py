"""Event ingest — validate, deduplicate by event_id (idempotent)."""

from typing import Any
from uuid import UUID

from pydantic import ValidationError

from app.database import get_db, insert_event
from app.models import IngestResult, StoreEvent


def ingest_events(events: list[dict[str, Any]]) -> IngestResult:
    accepted = duplicates = rejected = 0
    errors: list[dict[str, Any]] = []

    with get_db() as conn:
        for idx, raw in enumerate(events):
            try:
                event = StoreEvent.model_validate(raw)
            except ValidationError as e:
                rejected += 1
                errors.append({"index": idx, "reason": "validation_error", "detail": e.errors()})
                continue

            payload = event.model_dump()
            payload["event_id"] = str(event.event_id)
            payload["event_type"] = event.event_type.value
            payload["metadata"] = event.metadata.model_dump()

            if insert_event(conn, payload):
                accepted += 1
            else:
                duplicates += 1

    return IngestResult(
        accepted=accepted,
        duplicates=duplicates,
        rejected=rejected,
        errors=errors,
    )


def ingest_from_models(events: list[StoreEvent]) -> IngestResult:
    return ingest_events([e.model_dump(mode="json") for e in events])
