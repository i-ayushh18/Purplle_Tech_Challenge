"""
Live terminal dashboard — polls the Intelligence API and renders real-time metrics.

Uses the `rich` library for a clean in-terminal display. Updates every N seconds
as events are ingested from the detection pipeline, providing proof that the
pipeline and API are genuinely connected (Part E — Live Dashboard).

Install: pip install rich httpx
Run:     python -m pipeline.dashboard --store STORE_BLR_002 --url http://localhost:8000

For simulated real-time demo:
  1. docker compose up -d
  2. python -m pipeline.mock_generator          # write data/generated_events.jsonl
  3. python -m pipeline.dashboard &             # start dashboard in background
  4. python -m pipeline.feed_api                # feed events → API → watch dashboard update
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone

import httpx

try:
    from rich.columns import Columns
    from rich.console import Console
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    _RICH_AVAILABLE = True
except ImportError:
    _RICH_AVAILABLE = False


def _fetch(base_url: str, path: str) -> dict:
    try:
        r = httpx.get(f"{base_url}{path}", timeout=5.0)
        r.raise_for_status()
        return r.json()
    except Exception as exc:
        return {"_error": str(exc)}


def _metrics_panel(data: dict) -> Panel:
    if "_error" in data:
        return Panel(f"[red]{data['_error']}[/red]", title="Metrics")

    rows = [
        ("Unique visitors", str(data.get("unique_visitors", "–"))),
        ("Conversion rate", f"{data.get('conversion_rate', 0):.1%}"),
        ("Queue depth", str(data.get("queue_depth", "–"))),
        ("Abandonment", f"{data.get('abandonment_rate', 0):.1%}"),
    ]
    table = Table.grid(padding=(0, 2))
    table.add_column(style="bold cyan")
    table.add_column(style="white")
    for label, value in rows:
        table.add_row(label, value)

    dwell = data.get("avg_dwell_by_zone", {})
    if dwell:
        table.add_row("", "")
        table.add_row("[dim]Zone dwell (s)[/dim]", "")
        for zone, secs in dwell.items():
            table.add_row(f"  {zone}", f"{secs:.0f}s")

    return Panel(table, title="[bold]Store Metrics[/bold]", border_style="green")


def _anomalies_panel(data: dict) -> Panel:
    if "_error" in data:
        return Panel(f"[red]{data['_error']}[/red]", title="Anomalies")

    anomalies = data.get("anomalies", [])
    if not anomalies:
        return Panel(
            "[green]No active anomalies[/green]", title="[bold]Anomalies[/bold]"
        )

    table = Table.grid(padding=(0, 2))
    table.add_column(style="bold")
    table.add_column()
    table.add_column(style="dim")

    severity_style = {"CRITICAL": "red", "WARN": "yellow", "INFO": "cyan"}
    for a in anomalies:
        sev = a.get("severity", "INFO")
        style = severity_style.get(sev, "white")
        table.add_row(
            f"[{style}]{sev}[/{style}]",
            a.get("type", ""),
            a.get("suggested_action", ""),
        )
    return Panel(table, title="[bold]Anomalies[/bold]", border_style="yellow")


def _health_panel(data: dict) -> Panel:
    if "_error" in data:
        return Panel(f"[red]{data['_error']}[/red]", title="Health")

    table = Table.grid(padding=(0, 2))
    table.add_column(style="bold cyan")
    table.add_column()

    overall = data.get("status", "unknown")
    colour = "green" if overall == "healthy" else "red"
    table.add_row("Overall", f"[{colour}]{overall}[/{colour}]")
    for store in data.get("stores", []):
        st = store.get("status", "?")
        sc = "green" if st == "OK" else ("yellow" if st == "STALE_FEED" else "red")
        table.add_row(store.get("store_id", "?"), f"[{sc}]{st}[/{sc}]")

    return Panel(table, title="[bold]Health[/bold]", border_style="blue")


def _funnel_panel(data: dict) -> Panel:
    if "_error" in data:
        return Panel(f"[red]{data['_error']}[/red]", title="Funnel")

    table = Table.grid(padding=(0, 2))
    table.add_column(style="bold cyan")
    table.add_column(style="white", justify="right")
    table.add_column(style="dim", justify="right")

    for stage in data.get("stages", []):
        drop = stage.get("drop_off_pct")
        drop_str = f"-{drop:.1f}%" if drop is not None else ""
        table.add_row(stage.get("stage", ""), str(stage.get("count", 0)), drop_str)

    return Panel(table, title="[bold]Conversion Funnel[/bold]", border_style="magenta")


def _build_layout(base_url: str, store_id: str) -> object:
    metrics = _fetch(base_url, f"/stores/{store_id}/metrics")
    anomalies = _fetch(base_url, f"/stores/{store_id}/anomalies")
    health = _fetch(base_url, "/health")
    funnel = _fetch(base_url, f"/stores/{store_id}/funnel")
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")

    from rich.layout import Layout

    layout = Layout()
    layout.split_column(
        Layout(name="header", size=3),
        Layout(name="body"),
        Layout(name="footer", size=1),
    )
    layout["body"].split_row(
        Layout(name="left"),
        Layout(name="right"),
    )
    layout["left"].split_column(
        Layout(_metrics_panel(metrics), name="metrics"),
        Layout(_funnel_panel(funnel), name="funnel"),
    )
    layout["right"].split_column(
        Layout(_anomalies_panel(anomalies), name="anomalies"),
        Layout(_health_panel(health), name="health"),
    )
    layout["header"].update(
        Panel(
            Text(
                f"  Purplle Store Intelligence — {store_id}   [{ts}]",
                style="bold white",
            ),
            style="bold on blue",
        )
    )
    layout["footer"].update(Text("  Press Ctrl+C to quit", style="dim"))
    return layout


def run_dashboard(base_url: str, store_id: str, refresh_seconds: int = 5) -> None:
    if not _RICH_AVAILABLE:
        print("rich not installed. Run: pip install rich")
        sys.exit(1)

    import os

    console = Console(force_terminal=True, highlight=False)

    console.print(
        f"[bold cyan]Dashboard starting — polling {base_url} every {refresh_seconds}s[/bold cyan]"
    )
    console.print("[dim]Press Ctrl+C to stop[/dim]\n")
    time.sleep(1)

    try:
        while True:
            # Clear terminal (works on Windows cmd, PowerShell, and Unix)
            os.system("cls" if os.name == "nt" else "clear")

            # Fetch fresh data and render
            layout = _build_layout(base_url, store_id)
            console.print(layout)

            # Show refresh countdown
            ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
            console.print(
                f"\n[dim]Last updated: {ts} — refreshing every {refresh_seconds}s — Ctrl+C to quit[/dim]"
            )
            time.sleep(refresh_seconds)

    except KeyboardInterrupt:
        console.print("\n[dim]Dashboard stopped.[/dim]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Live store intelligence dashboard")
    parser.add_argument("--store", default="STORE_BLR_002", help="Store ID to display")
    parser.add_argument("--url", default="http://localhost:8000", help="API base URL")
    parser.add_argument(
        "--refresh", type=int, default=5, help="Refresh interval in seconds"
    )
    args = parser.parse_args()
    run_dashboard(base_url=args.url, store_id=args.store, refresh_seconds=args.refresh)


if __name__ == "__main__":
    main()
