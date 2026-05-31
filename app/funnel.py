"""Conversion funnel — session unit, re-entry does not double-count visitor."""

from datetime import datetime, timezone

from app.config import settings
from app.database import fetch_events, get_db
from app.models import FunnelStage, StoreFunnel
from app.sessions import build_sessions, mark_conversions


def compute_funnel(store_id: str) -> StoreFunnel:
    with get_db() as conn:
        events = fetch_events(conn, store_id, customer_only=True)
        pos_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT store_id, transaction_id, timestamp, basket_value_inr "
                "FROM pos_transactions WHERE store_id = ?",
                (store_id,),
            ).fetchall()
        ]

    sessions = build_sessions(events)
    mark_conversions(sessions, pos_rows, settings.conversion_window_minutes)

    # Entry stage = unique visitors with ENTRY (REENTRY must not inflate this count)
    n_entry = len({e["visitor_id"] for e in events if e["event_type"] == "ENTRY"})
    entry_sessions = [s for s in sessions if s.get("started_at")]
    # Billing is a downstream zone stage, so a billing-session has necessarily
    # reached the broader "Zone Visit" funnel stage even if we never saw a
    # non-billing zone event for that visitor.
    n_zone = sum(
        1 for s in entry_sessions if s.get("zones_visited") or s.get("billing_visited")
    )
    n_billing = sum(1 for s in entry_sessions if s.get("billing_visited"))
    n_purchase = sum(1 for s in entry_sessions if s.get("converted"))

    def drop(curr: int, prev: int) -> float | None:
        if prev == 0:
            return None
        return round(100.0 * (1 - curr / prev), 2)

    stages = [
        FunnelStage(stage="Entry", count=n_entry, drop_off_pct=None),
        FunnelStage(
            stage="Zone Visit", count=n_zone, drop_off_pct=drop(n_zone, n_entry)
        ),
        FunnelStage(
            stage="Billing Queue",
            count=n_billing,
            drop_off_pct=drop(n_billing, n_zone),
        ),
        FunnelStage(
            stage="Purchase",
            count=n_purchase,
            drop_off_pct=drop(n_purchase, n_billing),
        ),
    ]

    return StoreFunnel(
        store_id=store_id,
        stages=stages,
        session_count=n_entry,
    )
