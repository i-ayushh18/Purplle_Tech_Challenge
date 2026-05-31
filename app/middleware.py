"""Structured request logging — trace_id, latency, event_count."""

import logging
import time
import uuid
from typing import Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger("store_intel.access")


class LoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        trace_id = request.headers.get("X-Trace-Id", str(uuid.uuid4()))
        request.state.trace_id = trace_id
        start = time.perf_counter()

        response = await call_next(request)
        latency_ms = round((time.perf_counter() - start) * 1000, 2)

        store_id = request.path_params.get("store_id") if request.path_params else None
        event_count = getattr(request.state, "event_count", None)

        logger.info(
            "request",
            extra={
                "trace_id": trace_id,
                "store_id": store_id,
                "endpoint": request.url.path,
                "method": request.method,
                "latency_ms": latency_ms,
                "event_count": event_count,
                "status_code": response.status_code,
            },
        )
        response.headers["X-Trace-Id"] = trace_id
        return response
