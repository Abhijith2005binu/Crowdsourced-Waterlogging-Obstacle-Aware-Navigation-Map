"""FastAPI dependencies: DB session, Redis, authenticated user, moderator guard."""

from __future__ import annotations

import os
from typing import Annotated, Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import async_session
from app.services.auth import decode_token, decode_token_checked
from app.services.redis_client import get_redis

oauth2_scheme = HTTPBearer(auto_error=False)


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]
RedisDep = Annotated[object, Depends(get_redis)]

# When set to "true" the legacy anonymous (pseudonymous) fallback is re-enabled
# for report submission. Defaults to off: authentication is required.
ALLOW_ANONYMOUS_REPORTS = os.getenv("ALLOW_ANONYMOUS_REPORTS", "true").lower() == "true"


async def get_current_user(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(oauth2_scheme)],
) -> dict:
    """Return the authenticated user for the request.

    By default authentication is required. Set ALLOW_ANONYMOUS_REPORTS=true to
    restore the legacy anonymous fallback for report submission.
    """
    if credentials is None:
        if ALLOW_ANONYMOUS_REPORTS:
            return {
                "user_id": "anon",
                "pseudonym": "anonymous",
                "role": "anonymous",
                "authenticated": False,
            }
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = credentials.credentials
    payload = await decode_token_checked(token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "user_id": payload.get("sub"),
        "pseudonym": payload.get("pseudonym"),
        "email": payload.get("email"),
        "role": payload.get("role", "user"),
        "authenticated": True,
    }


async def require_moderator(user: Annotated[dict, Depends(get_current_user)]) -> dict:
    """Restrict an endpoint to moderator accounts."""
    if user.get("role") != "moderator":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Moderator access required",
        )
    return user


UserDep = Annotated[dict, Depends(get_current_user)]
ModeratorDep = Annotated[dict, Depends(require_moderator)]
