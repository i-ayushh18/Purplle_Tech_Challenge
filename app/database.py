"""SQLite persistence — events and POS."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from uuid import UUID

from app.config import settings


def _connect() -> sqlite3.Connection:
    path = settings.database_url.replace("sqlite:///", "")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                store_id TEXT NOT NULL,
                camera_id TEXT NOT NULL,
                visitor_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                zone_id TEXT,
                dwell_ms INTEGER NOT NULL,
                is_staff INTEGER NOT NULL,
                confidence REAL NOT NULL,
                metadata_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_store_ts
                ON events(store_id, timestamp);
            CREATE INDEX IF NOT EXISTS idx_events_visitor
                ON events(visitor_id, store_id);

            CREATE TABLE IF NOT EXISTS pos_transactions (
                store_id TEXT NOT NULL,
                transaction_id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                basket_value_inr REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_pos_store_ts
                ON pos_transactions(store_id, timestamp);
            """
        )


def event_to_row(event: dict[str, Any]) -> tuple:
    return (
        str(event["event_id"]),
        event["store_id"],
        event["camera_id"],
        event["visitor_id"],
        event["event_type"],
        event["timestamp"].isoformat()
        if isinstance(event["timestamp"], datetime)
        else event["timestamp"],
        event.get("zone_id"),
        event["dwell_ms"],
        1 if event["is_staff"] else 0,
        event["confidence"],
        json.dumps(event.get("metadata") or {}),
    )


def row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    meta = json.loads(row["metadata_json"])
    return {
        "event_id": row["event_id"],
        "store_id": row["store_id"],
        "camera_id": row["camera_id"],
        "visitor_id": row["visitor_id"],
        "event_type": row["event_type"],
        "timestamp": row["timestamp"],
        "zone_id": row["zone_id"],
        "dwell_ms": row["dwell_ms"],
        "is_staff": bool(row["is_staff"]),
        "confidence": row["confidence"],
        "metadata": meta,
    }


def insert_event(conn: sqlite3.Connection, event: dict[str, Any]) -> bool:
    """Returns True if inserted, False if duplicate."""
    try:
        conn.execute(
            """
            INSERT INTO events (
                event_id, store_id, camera_id, visitor_id, event_type,
                timestamp, zone_id, dwell_ms, is_staff, confidence, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            event_to_row(event),
        )
        return True
    except sqlite3.IntegrityError:
        return False


def fetch_events(
    conn: sqlite3.Connection,
    store_id: str,
    since: datetime | None = None,
    customer_only: bool = True,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM events WHERE store_id = ?"
    params: list[Any] = [store_id]
    if since:
        sql += " AND timestamp >= ?"
        params.append(since.isoformat())
    if customer_only:
        sql += " AND is_staff = 0"
    sql += " ORDER BY timestamp"
    rows = conn.execute(sql, params).fetchall()
    return [row_to_event(r) for r in rows]


def load_pos_csv(conn: sqlite3.Connection, path: Path) -> int:
    if not path.exists():
        return 0
    import csv

    count = 0
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO pos_transactions
                    (store_id, transaction_id, timestamp, basket_value_inr)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        row["store_id"],
                        row["transaction_id"],
                        row["timestamp"],
                        float(row["basket_value_inr"]),
                    ),
                )
                count += 1
            except (KeyError, ValueError):
                continue
    return count


def is_db_available() -> bool:
    try:
        with get_db() as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False
