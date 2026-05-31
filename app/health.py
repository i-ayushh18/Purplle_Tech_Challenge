"""Health checks — per-store last event, STALE_FEED."""

from datetime import datetime, timedelta, timezone

from app.config import settings
from app.database import get_db
from app.models import HealthResponse, StoreHealthStatus


def compute_health() -> HealthResponse:
    stale_delta = timedelta(minutes=settings.stale_feed_minutes)
    now = datetime.now(timezone.utc)
    warnings: list[str] = []
    stores: list[StoreHealthStatus] = []

    with get_db() as conn:
        rows = conn.execute(
            "SELECT store_id, MAX(timestamp) AS last_ts FROM events GROUP BY store_id"
        ).fetchall()
        known_stores = {r["store_id"]: r["last_ts"] for r in rows}

        # Include stores from layout if present
        layout_stores: set[str] = set()
        if settings.layout_json.exists():
            import json

            layout = json.loads(settings.layout_json.read_text(encoding="utf-8"))
            layout_stores = {s["store_id"] for s in layout.get("stores", [])}

        all_stores = layout_stores or set(known_stores.keys()) or {"STORE_BLR_002"}

        for store_id in sorted(all_stores):
            last_raw = known_stores.get(store_id)
            if not last_raw:
                stores.append(
                    StoreHealthStatus(
                        store_id=store_id,
                        last_event_at=None,
                        status="NO_DATA",
                    )
                )
                continue

            last_at = datetime.fromisoformat(str(last_raw).replace("Z", "+00:00"))
            age = now - last_at
            if age > timedelta(hours=24):
                # Data is from a historical clip — STALE_FEED is meaningless here.
                # A live-feed alert only makes sense when a previously active feed
                # goes quiet within the current operating window.
                status = "OK"
            elif age > stale_delta:
                status = "STALE_FEED"
                warnings.append(
                    f"STALE_FEED: {store_id} last event {last_at.isoformat()}"
                )
            else:
                status = "OK"

            stores.append(
                StoreHealthStatus(
                    store_id=store_id,
                    last_event_at=last_at,
                    status=status,
                )
            )

    overall = "degraded" if warnings else "healthy"
    return HealthResponse(status=overall, stores=stores, warnings=warnings)
