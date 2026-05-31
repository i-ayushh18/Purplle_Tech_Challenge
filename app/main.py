"""FastAPI entrypoint — Store Intelligence API."""

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.anomalies import compute_anomalies
from app.config import settings
from app.database import get_db, init_db, is_db_available, load_pos_csv
from app.funnel import compute_funnel
from app.health import compute_health
from app.ingestion import ingest_events
from app.metrics import compute_metrics
from app.middleware import LoggingMiddleware
from app.models import ErrorResponse, IngestResult

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with get_db() as conn:
        n = load_pos_csv(conn, settings.pos_csv)
        logger.info("Loaded %s POS transactions from %s", n, settings.pos_csv)

    # Auto-ingest demo events so /metrics returns real values immediately
    # after `docker compose up` — no manual pipeline step required.
    # Gated by STORE_INTEL_AUTO_INGEST=true so tests are never polluted.
    import os

    if os.getenv("STORE_INTEL_AUTO_INGEST", "false").lower() == "true":
        _auto_ingest_demo_events()
    yield


def _auto_ingest_demo_events() -> None:
    """Ingest generated_events.jsonl at startup if the DB has no events yet.

    This ensures GET /stores/{id}/metrics returns meaningful values the moment
    the container is up — reviewers do not need to run mock_generator manually.
    Idempotent: skips if events already exist (event_id deduplication).
    """
    import json
    from pathlib import Path

    events_file = Path("data/generated_events.jsonl")
    if not events_file.exists():
        logger.warning("Demo events file not found: %s", events_file)
        return

    try:
        events_raw = [
            json.loads(line)
            for line in events_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not events_raw:
            return
        result = ingest_events(events_raw)
        logger.info(
            "Auto-ingested demo events: accepted=%d duplicates=%d",
            result.accepted,
            result.duplicates,
        )
    except Exception as exc:
        logger.warning("Auto-ingest failed (non-fatal): %s", exc)


app = FastAPI(
    title="Purplle Store Intelligence API",
    description="Proto API — ingest CCTV-derived events, compute live metrics.",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(LoggingMiddleware)


@app.exception_handler(Exception)
async def generic_handler(request: Request, exc: Exception):
    trace_id = getattr(request.state, "trace_id", None)
    logger.exception("unhandled_error trace_id=%s", trace_id)
    return JSONResponse(
        status_code=500,
        content=ErrorResponse(
            error="internal_error",
            detail="An unexpected error occurred.",
            trace_id=trace_id,
        ).model_dump(),
    )


def _db_guard(request: Request):
    if not is_db_available():
        trace_id = getattr(request.state, "trace_id", None)
        return JSONResponse(
            status_code=503,
            content=ErrorResponse(
                error="service_unavailable",
                detail="Database is unavailable.",
                trace_id=trace_id,
            ).model_dump(),
        )
    return None


@app.post("/events/ingest", response_model=IngestResult)
async def post_ingest(request: Request) -> Any:
    guard = _db_guard(request)
    if guard:
        return guard

    body = await request.json()
    events_raw = body.get("events", []) if isinstance(body, dict) else []
    if len(events_raw) > 500:
        return JSONResponse(
            status_code=400,
            content=ErrorResponse(
                error="batch_too_large",
                detail="Maximum 500 events per request.",
                trace_id=getattr(request.state, "trace_id", None),
            ).model_dump(),
        )

    request.state.event_count = len(events_raw)
    return ingest_events(events_raw)


@app.get("/stores/{store_id}/metrics")
async def get_metrics(request: Request, store_id: str) -> Any:
    guard = _db_guard(request)
    if guard:
        return guard
    return compute_metrics(store_id)


@app.get("/stores/{store_id}/funnel")
async def get_funnel(request: Request, store_id: str) -> Any:
    guard = _db_guard(request)
    if guard:
        return guard
    return compute_funnel(store_id)


@app.get("/stores/{store_id}/heatmap")
async def get_heatmap(request: Request, store_id: str) -> Any:
    guard = _db_guard(request)
    if guard:
        return guard
    from app.heatmap import compute_heatmap

    return compute_heatmap(store_id)


@app.get("/stores/{store_id}/anomalies")
async def get_anomalies(request: Request, store_id: str) -> Any:
    guard = _db_guard(request)
    if guard:
        return guard
    return compute_anomalies(store_id)


@app.get("/health")
async def get_health(request: Request) -> Any:
    guard = _db_guard(request)
    if guard:
        return guard
    return compute_health()
