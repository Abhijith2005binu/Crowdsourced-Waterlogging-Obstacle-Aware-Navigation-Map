"""Authentication endpoints: register, login, google, refresh, logout, me.

- Passwords are hashed with bcrypt (passlib).
- Access + refresh JWTs (python-jose) carry a unique ``jti``.
- Tokens are revoked via Redis (``revoked:jti:<jti>`` keyed with a TTL).
- DPDP consent is recorded on the user record.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from app.api.deps import SessionDep, get_current_user, require_moderator
from app.models.schemas import User
from app.services.auth import (
    JWT_ALGORITHM,
    JWT_SECRET,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    is_revoked,
    revoke_token,
    verify_password,
)

router = APIRouter()
oauth2_scheme = HTTPBearer(auto_error=False)


class RegisterRequest(BaseModel):
    pseudonym: str = Field(..., min_length=3, max_length=64)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)
    dpdp_consent: bool = False


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class GoogleRequest(BaseModel):
    credential: str = Field(..., description="Google ID token")


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = None


def _issue_tokens(user: User) -> TokenResponse:
    access_token = create_access_token(
        subject=str(user.id),
        pseudonym=user.pseudonym,
        role=user.role,
    )
    refresh_token = create_refresh_token(subject=str(user.id))
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user",
)
async def register(session: SessionDep, payload: RegisterRequest):
    """Create a new account with email + password (bcrypt hashed)."""
    exists = await session.execute(
        select(User).where((User.email == payload.email) | (User.pseudonym == payload.pseudonym))
    )
    if exists.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email or pseudonym already registered",
        )

    user = User(
        pseudonym=payload.pseudonym,
        email=payload.email,
        password_hash=hash_password(payload.password),
        role="user",
        is_active=True,
        consent=payload.dpdp_consent,
        consent_at=datetime.now(timezone.utc) if payload.dpdp_consent else None,
        auth_provider="local",
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return _issue_tokens(user)


@router.post("/login", response_model=TokenResponse, summary="Log in with email and password")
async def login(session: SessionDep, payload: LoginRequest):
    """Verify credentials and issue an access + refresh token pair."""
    result = await session.execute(select(User).where(User.email == payload.email))
    user = result.scalar_one_or_none()
    if user is None or not user.password_hash or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    return _issue_tokens(user)


@router.post("/google", response_model=TokenResponse, summary="Sign in / register with Google")
async def google_login(session: SessionDep, payload: GoogleRequest):
    """Sign in or create an account from a Google ID token.

    NOTE: For local development the ID token is decoded without signature
    verification. Production MUST verify the signature and audience, e.g. with
    the ``google-auth`` library:
        from google.oauth2 import id_token
        id_token.verify_oauth2_token(credential, requests.Request())
    """
    try:
        idinfo = jwt.decode(payload.credential, options={"verify_signature": False})
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Google credential",
        )

    email = idinfo.get("email")
    if not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google credential did not contain an email",
        )

    result = await session.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if user is None:
        base_pseudonym = email.split("@", 1)[0]
        pseudonym = base_pseudonym
        counter = 1
        while (
            await session.execute(select(User).where(User.pseudonym == pseudonym))
        ).scalar_one_or_none() is not None:
            pseudonym = f"{base_pseudonym}{counter}"
            counter += 1
        user = User(
            pseudonym=pseudonym,
            email=email,
            password_hash=None,
            role="user",
            is_active=True,
            consent=False,
            auth_provider="google",
            google_sub=idinfo.get("sub"),
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
    return _issue_tokens(user)


@router.post("/refresh", response_model=TokenResponse, summary="Refresh the access token")
async def refresh(session: SessionDep, payload: RefreshRequest):
    """Rotate the refresh token and issue a new access token pair."""
    try:
        idinfo = jwt.decode(
            payload.refresh_token, JWT_SECRET, algorithms=[JWT_ALGORITHM]
        )
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )
    if idinfo.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not a refresh token",
        )
    jti = idinfo.get("jti")
    if jti and await is_revoked(jti):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token revoked",
        )

    subject = idinfo.get("sub")
    result = await session.execute(select(User).where(User.id == int(subject)))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )

    # Rotate: revoke the old refresh token, issue a new pair.
    await revoke_token(payload.refresh_token)
    return _issue_tokens(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="Log out and revoke tokens")
async def logout(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(oauth2_scheme)],
    payload: Annotated[Optional[LogoutRequest], Body()] = None,
):
    """Revoke the current access token and, if provided, the refresh token."""
    tokens = []
    if credentials and credentials.credentials:
        tokens.append(credentials.credentials)
    if payload and payload.refresh_token:
        tokens.append(payload.refresh_token)
    for token in tokens:
        await revoke_token(token)
    return None


@router.get("/me", summary="Get the current authenticated user")
async def get_me(
    user: Annotated[dict, Depends(get_current_user)],
    session: SessionDep,
):
    """Return the profile of the authenticated user."""
    raw_id = user.get("user_id")
    if not raw_id or not str(raw_id).isdigit():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    db_user = await session.get(User, int(raw_id))
    if db_user is None or not db_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )
    return {
        "id": db_user.id,
        "pseudonym": db_user.pseudonym,
        "email": db_user.email,
        "role": db_user.role,
        "is_active": db_user.is_active,
        "consent": db_user.consent,
        "consent_at": db_user.consent_at.isoformat() if db_user.consent_at else None,
        "auth_provider": db_user.auth_provider,
        "reputation": db_user.reputation,
        "report_count": db_user.report_count,
        "created_at": db_user.created_at.isoformat() if db_user.created_at else None,
    }
