"""FastAPI dependencies: DB session, Redis, pseudonymous auth."""

from typing import Annotated, Optional
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from app.main import async_session
from app.services.auth import decode_token
from app.services.redis_client import get_redis

oauth2_scheme = HTTPBearer(auto_error=False)


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]
RedisDep = Annotated[object, Depends(get_redis)]


async def get_current_user(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(oauth2_scheme)],
) -> dict:
    """Pseudonymous auth: returns {user_id, pseudonym} or raises 401.

    In production this validates a JWT; for the MVP a missing/invalid token
    still allows anonymous reporting (user_id derived from device fingerprint).
    """
    if credentials is None:
        return {"user_id": "anon", "pseudonym": "anonymous", "authenticated": False}
    token = credentials.credentials
    payload = decode_token(token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "user_id": payload.get("sub", "anon"),
        "pseudonym": payload.get("pseudonym", "anonymous"),
        "authenticated": True,
    }


UserDep = Annotated[dict, Depends(get_current_user)]
