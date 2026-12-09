"""Authentication helpers: bcrypt password hashing, JWT access/refresh tokens,
Redis-backed token revocation (jti)."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.services.redis_client import get_redis

JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret-change-me")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """Hash a password with bcrypt."""
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against a bcrypt hash."""
    return pwd_context.verify(plain_password, hashed_password)


def _make_jti() -> str:
    return uuid.uuid4().hex


async def _redis():
    try:
        return await get_redis()
    except Exception:
        return None


async def is_revoked(jti: str) -> bool:
    """Return True if the JWT id (jti) has been revoked."""
    redis = await _redis()
    if redis is None:
        return False
    try:
        return await redis.exists(f"revoked:jti:{jti}") == 1
    except Exception:
        return False


async def revoke_jti(jti: str, ttl_seconds: int) -> None:
    """Revoke a JWT id for *ttl_seconds*."""
    redis = await _redis()
    if redis is None:
        return
    try:
        await redis.setex(f"revoked:jti:{jti}", max(1, int(ttl_seconds)), "1")
    except Exception:
        pass


async def revoke_token(token: str) -> None:
    """Decode *token* and revoke its jti for the remaining lifetime."""
    payload = decode_token(token)
    if payload is None:
        return
    jti = payload.get("jti")
    exp = payload.get("exp")
    if not jti or not exp:
        return
    ttl = int(exp) - int(datetime.now(timezone.utc).timestamp())
    if ttl > 0:
        await revoke_jti(jti, ttl)


def create_access_token(
    subject: str,
    pseudonym: str,
    role: str = "user",
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Issue a short-lived access token carrying sub/pseudonym/role/jti."""
    to_encode = {
        "sub": subject,
        "pseudonym": pseudonym,
        "role": role,
        "jti": _make_jti(),
        "type": "access",
    }
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"exp": int(expire.timestamp())})
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)


def create_refresh_token(
    subject: str,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Issue a long-lived refresh token carrying sub/jti."""
    to_encode = {
        "sub": subject,
        "jti": _make_jti(),
        "type": "refresh",
    }
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    )
    to_encode.update({"exp": int(expire.timestamp())})
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    """Decode a JWT without checking revocation."""
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except JWTError:
        return None


async def decode_token_checked(token: str) -> Optional[dict]:
    """Decode a JWT and return None if it is revoked or invalid."""
    payload = decode_token(token)
    if payload is None:
        return None
    jti = payload.get("jti")
    if jti and await is_revoked(jti):
        return None
    return payload
