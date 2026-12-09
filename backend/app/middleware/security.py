"""Security middleware for the SRP backend.

Provides:
- :class:`RequestIDMiddleware` — correlation/request ID for every request,
  echoed back as ``X-Request-ID`` and exposed to structured loggers via a
  context variable.
- :class:`SecurityHeadersMiddleware` — ``X-Content-Type-Options``,
  ``X-Frame-Options``, HSTS, CSP, referrer and permissions policies.
- A module-level slowapi :class:`Limiter` and :func:`setup_rate_limiting`
  helper to attach rate limiting to the FastAPI app.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.util import get_remote_address
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

logger = logging.getLogger("srp.security")

#: Context variable carrying the correlation ID for the active request so that
#: structured loggers can include it without threading it through every call.
request_id_ctx: ContextVar[str | None] = ContextVar("srp_request_id", default=None)


def get_request_id() -> str | None:
    """Return the correlation ID for the current request, if any."""
    return request_id_ctx.get()


#: Shared slowapi limiter (keyed by remote address). Attached to the app state
#: by :func:`setup_rate_limiting` and reused by route-level decorators.
limiter = Limiter(key_func=get_remote_address)


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Generate (or propagate) a correlation ID per request.

    The incoming ``X-Request-ID`` header is honoured when present; otherwise a
    random id is generated. The id is stored on ``request.state.request_id``,
    in the :data:`request_id_ctx` context var (for loggers), and echoed back
    in the response ``X-Request-ID`` header along with ``X-Process-Time-MS``.
    """

    def __init__(self, app: ASGIApp, header_name: str = "X-Request-ID") -> None:
        super().__init__(app)
        self.header_name = header_name

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get(self.header_name) or uuid.uuid4().hex
        request_id_ctx.set(request_id)
        request.state.request_id = request_id
        start = time.time()
        try:
            response = await call_next(request)
        except Exception:
            request_id_ctx.set(None)
            raise
        process_time_ms = (time.time() - start) * 1000
        response.headers[self.header_name] = request_id
        response.headers["X-Process-Time-MS"] = f"{process_time_ms:.2f}"
        request_id_ctx.set(None)
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add defence-in-depth response headers to every response."""

    def __init__(
        self,
        app: ASGIApp,
        hsts_max_age: int = 31536000,
        content_security_policy: str | None = None,
    ) -> None:
        super().__init__(app)
        self.hsts_max_age = hsts_max_age
        self.content_security_policy = content_security_policy or (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "font-src 'self'; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self';"
        )

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=(), payment=()"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = (
                f"max-age={self.hsts_max_age}; includeSubDomains"
            )
        response.headers["Content-Security-Policy"] = self.content_security_policy
        return response


def setup_rate_limiting(app: FastAPI) -> None:
    """Attach the slowapi limiter and its exception handler to *app*."""
    app.state.limiter = limiter
    app.add_middleware(SlowAPIMiddleware)

    @app.exception_handler(RateLimitExceeded)
    async def _rate_limit_exceeded(request: Request, exc: RateLimitExceeded):
        return JSONResponse(
            status_code=429,
            content={
                "detail": "Rate limit exceeded. Please try again later.",
                "type": "rate_limit_exceeded",
            },
        )
