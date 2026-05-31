"""Zone heatmap — normalized 0-100, data_confidence flag."""

from app.config import settings
from app.database import get_db, fetch_events
from app.models import HeatmapZone, StoreHeatmap
from app.sessions import build_sessions


def compute_heatmap(store_id: str) -> StoreHeatmap:
    with get_db() as conn:
        events = fetch_events(conn, store_id, customer_only=True)

    sessions = build_sessions(events)
    session_count = len(sessions)

    zone_visits: dict[str, int] = {}
    zone_dwell: dict[str, list[int]] = {}

    for e in events:
        zid = e.get("zone_id")
        if not zid:
            continue
        if e["event_type"] in ("ZONE_ENTER", "ZONE_DWELL"):
            zone_visits[zid] = zone_visits.get(zid, 0) + 1
        if e["event_type"] == "ZONE_DWELL":
            zone_dwell.setdefault(zid, []).append(e["dwell_ms"])

    max_visits = max(zone_visits.values()) if zone_visits else 1
    zones: list[HeatmapZone] = []
    for zid, visits in zone_visits.items():
        freq_norm = round(100.0 * visits / max_visits, 2)
        dwells = zone_dwell.get(zid, [])
        avg_dwell = sum(dwells) / len(dwells) if dwells else 0.0
        zones.append(
            HeatmapZone(
                zone_id=zid,
                visit_frequency=freq_norm,
                avg_dwell_ms=round(avg_dwell, 2),
            )
        )

    confidence = "HIGH" if session_count >= settings.heatmap_min_sessions else "LOW"
    return StoreHeatmap(
        store_id=store_id,
        zones=zones,
        data_confidence=confidence,
    )
