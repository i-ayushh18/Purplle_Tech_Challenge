"""Operational anomaly detection."""

from datetime import datetime, timedelta, timezone

from app.config import settings
from app.database import fetch_events, get_db
from app.metrics import compute_metrics
from app.models import Anomaly, AnomalySeverity, StoreAnomalies


def compute_anomalies(store_id: str) -> StoreAnomalies:
    now = datetime.now(timezone.utc)
    anomalies: list[Anomaly] = []

    with get_db() as conn:
        events = fetch_events(conn, store_id, customer_only=True)

    metrics = compute_metrics(store_id)

    # Queue spike
    if metrics.queue_depth >= 4:
        anomalies.append(
            Anomaly(
                type="BILLING_QUEUE_SPIKE",
                severity=AnomalySeverity.WARN
                if metrics.queue_depth < 7
                else AnomalySeverity.CRITICAL,
                message=f"Billing queue depth at {metrics.queue_depth}",
                suggested_action="Open additional billing counter or redirect staff to billing zone.",
                detected_at=now,
            )
        )

    # Conversion drop vs rolling baseline (proto: compare to 0.15 placeholder baseline)
    baseline = 0.15
    if metrics.unique_visitors >= 5 and metrics.conversion_rate < baseline * 0.6:
        anomalies.append(
            Anomaly(
                type="CONVERSION_DROP",
                severity=AnomalySeverity.WARN,
                message=(
                    f"Conversion {metrics.conversion_rate:.1%} below baseline "
                    f"{baseline:.1%}"
                ),
                suggested_action="Review staffing and in-store promotions; check POS feed lag.",
                detected_at=now,
            )
        )

    # Determine reference time: latest event in this store (not wall-clock)
    all_ts = [
        datetime.fromisoformat(str(e["timestamp"]).replace("Z", "+00:00"))
        for e in events
    ]
    reference_ts = max(all_ts) if all_ts else now

    # Dead zone — no zone visits in last 30 minutes relative to reference
    zone_events = [
        e
        for e in events
        if e["event_type"] in ("ZONE_ENTER", "ZONE_DWELL") and e.get("zone_id")
    ]
    if zone_events:
        last_zone_ts = max(
            datetime.fromisoformat(str(e["timestamp"]).replace("Z", "+00:00"))
            for e in zone_events
        )
        if (reference_ts - last_zone_ts) > timedelta(minutes=30):
            anomalies.append(
                Anomaly(
                    type="DEAD_ZONE",
                    severity=AnomalySeverity.INFO,
                    message="No zone activity in the last 30 minutes.",
                    suggested_action="Verify camera feed and detection pipeline for floor cameras.",
                    detected_at=now,
                )
            )
    elif metrics.unique_visitors == 0:
        anomalies.append(
            Anomaly(
                type="DEAD_ZONE",
                severity=AnomalySeverity.INFO,
                message="No customer events recorded today.",
                suggested_action="Confirm detection pipeline is running and ingesting events.",
                detected_at=now,
            )
        )

    return StoreAnomalies(store_id=store_id, anomalies=anomalies)
