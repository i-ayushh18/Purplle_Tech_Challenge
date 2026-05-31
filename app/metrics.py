"""Real-time store metrics — excludes staff, handles zero traffic."""

from datetime import datetime, timedelta, timezone

from app.config import settings
from app.database import get_db
from app.models import StoreMetrics
from app.sessions import build_sessions, mark_conversions


def _day_start(dt: datetime) -> datetime:
    dt = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _metrics_since(conn, store_id: str) -> datetime:
    """Use UTC day of latest ingested event (proto-friendly when clips are historical)."""
    row = conn.execute(
        "SELECT MAX(timestamp) AS ts FROM events WHERE store_id = ?",
        (store_id,),
    ).fetchone()
    if row and row["ts"]:
        last = datetime.fromisoformat(str(row["ts"]).replace("Z", "+00:00"))
        return _day_start(last)
    return _day_start(datetime.now(timezone.utc))


def _fetch_pos(conn, store_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT store_id, transaction_id, timestamp, basket_value_inr "
        "FROM pos_transactions WHERE store_id = ?",
        (store_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def compute_metrics(store_id: str) -> StoreMetrics:
    with get_db() as conn:
        from app.database import fetch_events

        since = _metrics_since(conn, store_id)
        events = fetch_events(conn, store_id, since=since, customer_only=True)
        pos = _fetch_pos(conn, store_id)

    sessions = build_sessions(events)
    mark_conversions(sessions, pos, settings.conversion_window_minutes)

    entry_visitors = {
        e["visitor_id"]
        for e in events
        if e["event_type"] == "ENTRY"
    }
    unique_visitors = len(entry_visitors)

    converted = sum(1 for s in sessions if s.get("converted"))
    conversion_rate = (converted / unique_visitors) if unique_visitors else 0.0

    dwell_by_zone: dict[str, list[int]] = {}
    for e in events:
        if e["event_type"] == "ZONE_DWELL" and e.get("zone_id"):
            dwell_by_zone.setdefault(e["zone_id"], []).append(e["dwell_ms"])

    avg_dwell = {
        z: (sum(v) / len(v) / 1000.0) if v else 0.0
        for z, v in dwell_by_zone.items()
    }

    queue_depths = [
        e.get("metadata", {}).get("queue_depth")
        for e in events
        if e["event_type"] == "BILLING_QUEUE_JOIN"
    ]
    queue_depths = [q for q in queue_depths if q is not None]
    queue_depth = max(queue_depths) if queue_depths else 0

    billing_joins = sum(1 for e in events if e["event_type"] == "BILLING_QUEUE_JOIN")
    abandons = sum(1 for e in events if e["event_type"] == "BILLING_QUEUE_ABANDON")
    abandonment_rate = (abandons / billing_joins) if billing_joins else 0.0

    return StoreMetrics(
        store_id=store_id,
        unique_visitors=unique_visitors,
        conversion_rate=round(conversion_rate, 4),
        avg_dwell_by_zone={k: round(v, 2) for k, v in avg_dwell.items()},
        queue_depth=int(queue_depth),
        abandonment_rate=round(abandonment_rate, 4),
        as_of=datetime.now(timezone.utc),
    )
