"""SRP FastAPI application — production entry point.

REST routers:
  /api/v1/reports          POST  - submit crowdsourced report (multipart)
  /api/v1/hazards/nearby   GET   - PostGIS ST_DWithin nearby hazards
  /api/v1/route            POST  - fastest vs safest routing
  /api/v1/predictions/future GET - future risk forecast
  /api/v1/moderator/queue  GET   - borderline/flagged clusters
  /api/v1/alerts           WS    - live nearby hazard alerts
  /auth/...                POST/GET - authentication (register, login, google,
                              refresh, logout, me, token)
  /health                  GET   - health check
  /health/live             GET   - liveness probe
  /health/ready            GET   - readiness probe
  /metrics                 GET   - Prometheus metrics
"""

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import (  # noqa: E402
    alerts,
    auth,
    demo,
    health,
    hazards,
    moderator,
    predictions,
    reports,
    routing,
)
from app.middleware.logging import LoggingMiddleware, configure_logging, logger
from app.middleware.metrics import MetricsMiddleware, setup_metrics
from app.middleware.security import SecurityHeadersMiddleware, limiter, setup_rate_limiting
from app.models.schemas import Base
from app.services.redis_client import close_redis

# ---------------------------------------------------------------------------
# Configure structured JSON logging (must be first)
# ---------------------------------------------------------------------------
configure_logging(log_level=os.getenv("LOG_LEVEL", "INFO"))

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg2://srp:srp_password@localhost:5432/srp"
)
# psycopg2 is the sync driver; SQLAlchemy wraps it in async via greenlet.
# asyncpg URLs are also accepted and passed through as-is.
if DATABASE_URL.startswith("postgresql+asyncpg://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql+asyncpg://", "postgresql+psycopg2://")

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret-change-me")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
PORT = int(os.getenv("PORT", "8000"))
ML_MODEL_PATH = os.getenv("ML_MODEL_PATH", "./ml_models/model.onnx")
UPLOAD_DIR = os.getenv("UPLOAD_DIR", "./uploads")

# CORS origins (comma-separated, no wildcard in production)
_cors_origins_raw = os.getenv("CORS_ORIGINS", "")
CORS_ORIGINS = [o.strip() for o in _cors_origins_raw.split(",") if o.strip()]

ALLOWED_HOSTS_RAW = os.getenv("ALLOWED_HOSTS", "")
ALLOWED_HOSTS = [h.strip() for h in ALLOWED_HOSTS_RAW.split(",") if h.strip()]

ALLOW_ANONYMOUS_REPORTS = os.getenv("ALLOW_ANONYMOUS_REPORTS", "true").lower() == "true"

# ---------------------------------------------------------------------------
# Database engine / session
# ---------------------------------------------------------------------------
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

engine = create_async_engine(DATABASE_URL, echo=False, pool_pre_ping=True)
async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database tables ensured.", extra={"event": "startup"})
    yield
    # Shutdown
    await engine.dispose()
    await close_redis()
    logger.info("Shutdown complete.", extra={"event": "shutdown"})


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
app = FastAPI(
    title="SRP — Waterlogging & Obstacle-Aware Navigation Map",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if os.getenv("APP_ENV", "development") == "production" else "/docs",
    redoc_url=None if os.getenv("APP_ENV", "development") == "production" else "/redoc",
)

# ---------------------------------------------------------------------------
# Middleware (order matters — outermost first)
# ---------------------------------------------------------------------------

# 1. Metrics middleware (outermost — sees all traffic including errors)
app.add_middleware(MetricsMiddleware)

# 2. Security headers
app.add_middleware(SecurityHeadersMiddleware)

# 3. Request ID + structured logging
app.add_middleware(LoggingMiddleware)

# 4. SlowAPI rate limiting
setup_rate_limiting(app)

# 5. CORS
if CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# 6. TrustedHost
if ALLOWED_HOSTS:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------
app.include_router(health.router)
app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(reports.router, prefix="/api/v1", tags=["reports"])
app.include_router(hazards.router, prefix="/api/v1", tags=["hazards"])
app.include_router(routing.router, prefix="/api/v1", tags=["routing"])
app.include_router(predictions.router, prefix="/api/v1", tags=["predictions"])
app.include_router(moderator.router, prefix="/api/v1", tags=["moderator"])
app.include_router(alerts.router, prefix="/api/v1", tags=["alerts"])
app.include_router(demo.router, prefix="/api/v1", tags=["demo"])

# ---------------------------------------------------------------------------
# Static file serving (uploaded images)
# ---------------------------------------------------------------------------
os.makedirs(UPLOAD_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
