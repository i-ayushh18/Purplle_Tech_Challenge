"""Session reconstruction — visitor journeys from event stream."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any


def _parse_ts(ts: str | datetime) -> datetime:
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def build_sessions(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Group events into visit sessions per visitor_id.
    REENTRY continues the same visitor_id; funnel counts unique sessions by ENTRY.
    """
    by_visitor: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in sorted(events, key=lambda x: _parse_ts(x["timestamp"])):
        by_visitor[e["visitor_id"]].append(e)

    sessions: list[dict[str, Any]] = []
    for visitor_id, evs in by_visitor.items():
        current: dict[str, Any] | None = None
        for e in evs:
            et = e["event_type"]
            if et == "ENTRY":
                if current:
                    sessions.append(current)
                current = {
                    "visitor_id": visitor_id,
                    "store_id": e["store_id"],
                    "started_at": _parse_ts(e["timestamp"]),
                    "ended_at": None,
                    "zones_visited": set(),
                    "billing_visited": False,
                    "billing_entered_at": None,
                    "converted": False,
                    "had_reentry": False,
                }
            elif et == "REENTRY" and current:
                current["had_reentry"] = True
            elif et == "EXIT" and current:
                current["ended_at"] = _parse_ts(e["timestamp"])
                sessions.append(current)
                current = None
            elif current:
                zid = (e.get("zone_id") or "").upper()
                if et in ("ZONE_ENTER", "ZONE_DWELL") and e.get("zone_id"):
                    current["zones_visited"].add(e["zone_id"])
                if zid == "BILLING" or et.startswith("BILLING"):
                    current["billing_visited"] = True
                    if current["billing_entered_at"] is None:
                        current["billing_entered_at"] = _parse_ts(e["timestamp"])

        if current:
            sessions.append(current)

    return sessions


def mark_conversions(
    sessions: list[dict[str, Any]],
    pos_rows: list[dict[str, Any]],
    window_minutes: int = 5,
) -> None:
    """Visitor in billing zone within window before POS timestamp counts as converted."""
    window = timedelta(minutes=window_minutes)
    for session in sessions:
        if not session.get("billing_visited"):
            continue
        # Use billing entry time for precise 5-minute window; fall back to session start
        billing_time = session.get("billing_entered_at") or session["started_at"]
        for pos in pos_rows:
            pts = _parse_ts(pos["timestamp"])
            if pos["store_id"] != session["store_id"]:
                continue
            # POS must fall within [billing_time, billing_time + window]
            if billing_time <= pts <= billing_time + window:
                session["converted"] = True
                break
