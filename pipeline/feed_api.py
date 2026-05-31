"""POST generated or sample events to the Intelligence API.

Normal mode  : python -m pipeline.feed_api data/events.jsonl
                 Batches all events and posts immediately.

Live mode    : python -m pipeline.feed_api data/events.jsonl --live
                 Posts one event per second in timestamp order,
                 simulating a real-time detection feed so the dashboard
                 visibly updates while events drip in.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

API_URL = "http://localhost:8000/events/ingest"
BATCH_SIZE = 500


def load_jsonl(path: Path) -> list[dict]:
    events = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return events


def ingest_file(path: Path, base_url: str = API_URL) -> None:
    """Batch ingest — posts all events as fast as possible."""
    events = load_jsonl(path)
    for i in range(0, len(events), BATCH_SIZE):
        batch = events[i : i + BATCH_SIZE]
        r = httpx.post(base_url, json={"events": batch}, timeout=60.0)
        r.raise_for_status()
        print(r.json())


def ingest_live(path: Path, base_url: str = API_URL, delay: float = 0.5) -> None:
    """Live drip-feed — posts events one at a time with a delay.

    Events are sorted by timestamp so the dashboard shows a realistic
    progression: visitors entering, browsing zones, joining billing queue.
    Press Ctrl+C to stop early.
    """
    events = sorted(load_jsonl(path), key=lambda e: e["timestamp"])
    total = len(events)
    print(
        f"Live feed: {total} events, {delay}s delay each (~{total * delay:.0f}s total)"
    )
    print("Run the dashboard in another terminal to watch live updates.")
    print("Ctrl+C to stop early.\n")

    try:
        for i, event in enumerate(events, 1):
            r = httpx.post(base_url, json={"events": [event]}, timeout=10.0)
            r.raise_for_status()
            et = event["event_type"]
            vid = event["visitor_id"]
            cam = event["camera_id"]
            print(f"  [{i:>4}/{total}] {et:<25} {vid}  {cam}")
            time.sleep(delay)
    except KeyboardInterrupt:
        print("\nLive feed stopped.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest events into the API")
    parser.add_argument(
        "path",
        nargs="?",
        default=str(
            Path(__file__).resolve().parent.parent / "data" / "generated_events.jsonl"
        ),
        help="Path to JSONL events file",
    )
    parser.add_argument(
        "url",
        nargs="?",
        default=API_URL,
        help="API ingest URL",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Drip-feed events one at a time so the dashboard updates in real-time",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Seconds between events in live mode (default 0.5)",
    )
    args = parser.parse_args()
    path = Path(args.path)

    if not path.exists():
        print(f"File not found: {path}")
        print("Run: python -m pipeline.mock_generator first")
        sys.exit(1)

    if args.live:
        ingest_live(path, args.url, delay=args.delay)
    else:
        ingest_file(path, args.url)


if __name__ == "__main__":
    main()
