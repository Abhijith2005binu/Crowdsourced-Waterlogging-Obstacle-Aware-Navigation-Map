"""GeoFlux FastAPI application — production entry point.

REST routers:
  /api/v1/reports          POST  - submit crowdsourced report (multipart)
  /api/v1/hazards/nearby   GET   - PostGIS ST_DWithin nearby hazards
  /api/v1/route            POST  - fastest vs safest routing
  /api/v1/predictions/future GET - future risk forecast
  /api/v1/moderator/queue  GET   - borderline/flagged clusters
  /api/v1/alerts           WS    - live nearby hazard alerts
  /auth/*                  - authentication (register, login, google, refresh, logout, me)
"""

import json
import logging
import os
import sys
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.middleware.security import (
    RequestIDMiddleware,
    SecurityHeadersMiddleware,
    setup_rate_limiting,
    get_request_id,
)
from app.models.schemas import Base
from app.services.redis_client import close_redis

# ---------------------------------------------------------------------------
# Structured JSON logging with correlation IDs
# ---------------------------------------------------------------------------


class _CorrelationIdFilter(logging.Filter):
    """Inject the current request/correlation id into each log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True


class _JSONFormatter(logging.Formatter):
    """Emit one JSON object per log line, including the correlation id."""

    def format(self, record: logging.LogRecord) -> str:
        record.request_id = get_request_id() or "-"
        log_record: dict = {
            "ts": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": record.request_id,
            "message": record.getMessage(),
        }
        if record.exc_info:
            log_record["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(log_record)


_log_handler = logging.StreamHandler(sys.stdout)
_log_handler.setFormatter(_JSONFormatter())
_log_handler.addFilter(_CorrelationIdFilter())

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    handlers=[_log_handler],
    force=True,
)

logger = logging.getLogger("srp")

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+asyncpg://srp:srp_password@localhost:5432/srp"
)
# Async SQLAlchemy engine requires an async driver (asyncpg).
if DATABASE_URL.startswith("postgresql+psycopg2://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql+psycopg2://", "postgresql+asyncpg://")
elif DATABASE_URL.startswith("postgresql+psycopg://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql+psycopg://", "postgresql+asyncpg://")
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret-change-me")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
PORT = int(os.getenv("PORT", "8000"))
ML_MODEL_PATH = os.getenv("ML_MODEL_PATH", "./ml_models/model.onnx")
ENVIRONMENT = os.getenv("ENVIRONMENT", "development").lower()

# ---------------------------------------------------------------------------
# Database engine / session (module-level for deps)
# ---------------------------------------------------------------------------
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
    logger.info("Database tables ensured.")
    yield
    # Shutdown
    await engine.dispose()
    await close_redis()
    logger.info("Shutdown complete.")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
app = FastAPI(
    title="GeoFlux — Waterlogging & Obstacle-Aware Navigation Map",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# ---------------------------------------------------------------------------
# Security middleware
# ---------------------------------------------------------------------------
# Note: Starlette applies middleware in reverse order of registration for the
# request path (first added = outermost) and forward order for the response
# path. CORSMiddleware is registered first so preflight OPTIONS responses
# always carry CORS headers.

# CORS — safe-by-default: no origins are allowed unless CORS_ORIGINS is set.
# In production (ENVIRONMENT=production) the default is an empty list.
cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
if not cors_origins and ENVIRONMENT != "production":
    cors_origins = ["*"]  # local-dev convenience; set CORS_ORIGINS in production
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Request ID / correlation id — tags every request and times it.
app.add_middleware(RequestIDMiddleware)

# Defence-in-depth response headers (CSP, HSTS, X-Frame-Options, etc.)
app.add_middleware(SecurityHeadersMiddleware)

# Rate limiting (slowapi) — limiter attached to app.state.limiter.
setup_rate_limiting(app)

# Trusted hosts — only enforce when ALLOWED_HOSTS is explicitly configured.
allowed_hosts = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()]
if allowed_hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)


# ---------------------------------------------------------------------------
# WebSocket connection manager (live nearby hazard alerts)
# ---------------------------------------------------------------------------
class ConnectionManager:
    def __init__(self) -> None:
        self.active: dict[str, list[tuple]] = {}

    async def connect(self, websocket, client_id: str, bbox: str | None = None):
        await websocket.accept()
        self.active.setdefault(client_id, []).append((websocket, bbox))

    def disconnect(self, websocket, client_id: str):
        if client_id in self.active:
            self.active[client_id] = [
                (ws, b) for ws, b in self.active[client_id] if ws is not websocket
            ]
            if not self.active[client_id]:
                del self.active[client_id]

    async def broadcast(self, message: dict, bbox: str | None = None):
        import json as _json
        payload = _json.dumps(message)
        dead = []
        for client_id, conns in list(self.active.items()):
            for ws, sub_bbox in conns:
                if bbox is not None and sub_bbox is not None and sub_bbox != bbox:
                    continue
                try:
                    await ws.send_text(payload)
                except Exception:
                    dead.append((ws, client_id))
        for ws, client_id in dead:
            self.disconnect(ws, client_id)


manager = ConnectionManager()


# ---------------------------------------------------------------------------
# Exception handlers
# ---------------------------------------------------------------------------
@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception):
    logger.exception("Unhandled error: %s", exc)
    return JSONResponse(
        status_code=500,
        content={
            "detail": "Internal server error",
            "type": type(exc).__name__,
        },
    )


# ---------------------------------------------------------------------------
# Routers
# ---------------------------------------------------------------------------
from app.api import reports, hazards, routing, predictions, moderator, alerts, auth, demo, subscriptions, authority  # noqa: E402

UPLOAD_DIR = os.getenv("UPLOAD_DIR", "./uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")

app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(reports.router, prefix="/api/v1", tags=["reports"])
app.include_router(hazards.router, prefix="/api/v1", tags=["hazards"])
app.include_router(routing.router, prefix="/api/v1", tags=["routing"])
app.include_router(predictions.router, prefix="/api/v1", tags=["predictions"])
app.include_router(moderator.router, prefix="/api/v1", tags=["moderator"])
app.include_router(alerts.router, prefix="/api/v1", tags=["alerts"])
app.include_router(demo.router, prefix="/api/v1", tags=["demo"])
app.include_router(subscriptions.router, prefix="/api/v1", tags=["subscriptions"])
app.include_router(authority.router, prefix="/api/v1", tags=["authority"])


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------
@app.get("/health", tags=["health"])
async def health():
    return {"status": "ok", "service": "geoflux-backend", "version": "1.0.0"}
