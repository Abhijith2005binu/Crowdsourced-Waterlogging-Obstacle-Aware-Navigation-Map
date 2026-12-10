"""Health check endpoints.

GET /health        - overall service status
GET /health/live   - liveness probe (process is up)
GET /health/ready  - readiness probe (DB + Redis reachable)
"""

import time

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.deps import SessionDep
from app.services.redis_client import get_redis

router = APIRouter(tags=["health"])


@router.get("/health", summary="Overall service status")
async def health():
    """Overall status of the GeoFlux backend service."""
    return {
        "status": "ok",
        "service": "geoflux-backend",
        "version": "1.0.0",
    }


@router.get("/health/live", summary="Liveness probe")
async def live():
    """Liveness check: returns as long as the process is running.

    Used by orchestrators to decide whether to restart the container.
    """
    return {"status": "alive"}


@router.get("/health/ready", summary="Readiness probe (DB + Redis)")
async def ready(session: SessionDep):
    """Readiness check: verifies database and Redis connectivity.

    Returns HTTP 200 when every dependency is reachable, 503 otherwise.
    Suitable for Kubernetes-style readiness gates and Docker healthchecks.
    """
    checks = {}
    overall = "ok"

    # ---- Database connectivity -------------------------------------------
    t0 = time.perf_counter()
    try:
        await session.execute(text("SELECT 1"))
        checks["database"] = {
            "status": "ok",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        }
    except Exception as exc:  # noqa: BLE001 - report any DB failure
        checks["database"] = {"status": "fail", "error": str(exc)}
        overall = "fail"

    # ---- Redis connectivity ----------------------------------------------
    t0 = time.perf_counter()
    try:
        redis_client = await get_redis()
        await redis_client.ping()
        checks["redis"] = {
            "status": "ok",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        }
    except Exception as exc:  # noqa: BLE001 - report any Redis failure
        checks["redis"] = {"status": "fail", "error": str(exc)}
        overall = "fail"

    status_code = 200 if overall == "ok" else 503
    return JSONResponse(content={"status": overall, "checks": checks}, status_code=status_code)
