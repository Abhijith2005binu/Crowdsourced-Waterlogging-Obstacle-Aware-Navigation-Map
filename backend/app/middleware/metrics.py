"""Prometheus metrics middleware and /metrics endpoint.

Exposes:

* ``srp_http_requests_total``      - request count by method / path / status
* ``srp_http_request_duration_seconds`` - request duration histogram
* ``srp_http_requests_active``     - number of in-flight requests

The endpoint is served at ``GET /metrics`` in Prometheus exposition format.
"""

import time

from fastapi import APIRouter
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from starlette.responses import Response
from starlette.types import ASGIApp

# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

REQUEST_COUNT = Counter(
    "srp_http_requests_total",
    "Total number of HTTP requests handled by the backend",
    labelnames=("method", "path", "status_code"),
)

REQUEST_DURATION = Histogram(
    "srp_http_request_duration_seconds",
    "HTTP request duration in seconds",
    labelnames=("method", "path"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

ACTIVE_REQUESTS = Gauge(
    "srp_http_requests_active",
    "Number of HTTP requests currently being processed",
)


# ---------------------------------------------------------------------------
# Endpoint / router
# ---------------------------------------------------------------------------

router = APIRouter(tags=["metrics"])


@router.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Return all metrics in the Prometheus exposition format."""
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )


# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------

class MetricsMiddleware:
    """Raw ASGI middleware counting every request, timing it and tracking
    concurrency. Placed outermost so it sees all traffic including errors
    raised by inner middleware."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # type: ignore[no-untyped-def]
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope["method"]
        path = scope["path"]

        ACTIVE_REQUESTS.inc()
        start = time.perf_counter()
        status_code = "500"

        async def send_wrapper(message):  # type: ignore[no-untyped-def]
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = str(message.get("status", 500))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration = time.perf_counter() - start
            REQUEST_COUNT.labels(method=method, path=path, status_code=status_code).inc()
            REQUEST_DURATION.labels(method=method, path=path).observe(duration)
            ACTIVE_REQUESTS.dec()


def setup_metrics(app) -> None:
    """Attach the metrics middleware (outermost) and the /metrics route."""
    app.add_middleware(MetricsMiddleware)
    app.include_router(router)
