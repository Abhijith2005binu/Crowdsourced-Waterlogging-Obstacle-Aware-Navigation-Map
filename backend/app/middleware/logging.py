"""Structured JSON logging with per-request correlation IDs.

Configures :mod:`structlog` to emit one JSON event per line on stdout and
provides an ASGI middleware that:

* generates (or propagates) a correlation id via the ``x-request-id`` header,
* binds that id to the logging context so every log emitted during the
  request carries it,
* logs ``method``, ``path``, ``status_code``, ``duration_ms`` and ``user_id``
  for every request.

Example log line::

  {"event": "request_completed", "level": "info", "timestamp": "2026-...",
   "request_id": "5f4dcc...", "user_id": "user-123", "method": "GET",
   "path": "/api/v1/hazards/nearby", "status_code": 200, "duration_ms": 12.4}
"""

import time
import uuid
import logging as stdlib_logging

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

import structlog
from structlog.contextvars import bind_contextvars, clear_contextvars, merge_contextvars


def configure_logging(log_level: str = "INFO") -> None:
    """Configure structlog to emit JSON on stdout.

    Call once at application startup (before the first request).
    """
    stdlib_logging.basicConfig(
        level=getattr(stdlib_logging, log_level.upper(), stdlib_logging.INFO),
        format="%(message)s",
        force=True,
    )

    structlog.configure(
        processors=[
            merge_contextvars,  # inject request_id / user_id from context vars
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.dict_tracebacks,  # nice stack traces for errors
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(stdlib_logging, log_level.upper(), stdlib_logging.INFO)
        ),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


logger = structlog.get_logger("srp.request")


class LoggingMiddleware(BaseHTTPMiddleware):
    """Correlation-id + structured request logging middleware.

    The ``/metrics`` path is intentionally skipped so Prometheus scrape
    traffic does not flood the logs.
    """

    def __init__(self, app: ASGIApp, header_name: str = "x-request-id") -> None:
        super().__init__(app)
        self.header_name = header_name

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        clear_contextvars()

        # Correlation id: propagate incoming header or generate a UUID.
        request_id = request.headers.get(self.header_name) or str(uuid.uuid4())
        bind_contextvars(request_id=request_id)
        request.state.request_id = request_id

        # Best-effort user id: resolved upstream state, else decode the bearer
        # token so logs remain attributable without duplicating auth logic.
        user_id = self._extract_user_id(request)
        bind_contextvars(user_id=user_id)

        # Prometheus scrape traffic is frequent; keep it out of the logs.
        if request.url.path == "/metrics":
            return await call_next(request)

        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.exception(
                "request_failed",
                method=request.method,
                path=request.url.path,
                duration_ms=duration_ms,
                user_id=user_id,
            )
            clear_contextvars()
            raise

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.info(
            "request_completed",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=duration_ms,
            user_id=user_id,
        )
        response.headers[self.header_name] = request_id
        clear_contextvars()
        return response

    @staticmethod
    def _extract_user_id(request: Request) -> str:
        """Resolve a user id for the current request.

        Priority: request.state set by an upstream dependency/middleware,
        otherwise a best-effort decode of the ``Authorization: Bearer`` JWT.
        Falls back to "-" when nothing is available.
        """
        state_user = getattr(request.state, "user_id", None)
        if not state_user:
            state_user = getattr(request.state, "user", None)
        if state_user:
            if isinstance(state_user, dict):
                return str(state_user.get("user_id", "-"))
            return str(state_user)

        authorization = request.headers.get("authorization", "")
        if authorization.lower().startswith("bearer "):
            token = authorization.split(" ", 1)[1]
            try:
                # Lazy import keeps this module decoupled from the auth layer.
                from app.services.auth import decode_token

                payload = decode_token(token)
                if payload:
                    return str(payload.get("sub", "-"))
            except Exception:
                pass
        return "-"
