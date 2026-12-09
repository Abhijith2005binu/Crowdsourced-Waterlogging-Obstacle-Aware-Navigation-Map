"""Pseudonymous auth: issue JWT tokens for devices/users."""

from fastapi import APIRouter, Body

from app.services.auth import create_access_token

router = APIRouter()


@router.post("/token", summary="Issue pseudonymous access token")
def issue_token(
    user_id: str = Body(..., embed=True),
    pseudonym: str = Body("anonymous", embed=True),
):
    """Issue a short-lived pseudonymous JWT. No phone/real name required (DPDP)."""
    token = create_access_token(subject=user_id, pseudonym=pseudonym)
    return {"access_token": token, "token_type": "bearer"}
