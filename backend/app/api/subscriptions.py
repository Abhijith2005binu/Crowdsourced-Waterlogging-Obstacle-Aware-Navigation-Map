"""Push subscription & area-based hazard alert delivery (Web Push / VAPID).

Endpoints:
  POST   /api/v1/subscriptions/subscribe    - register a push subscription for an area
  POST   /api/v1/subscriptions/unsubscribe  - deactivate a subscription
  GET    /api/v1/subscriptions/me           - list my active subscriptions
  GET    /api/v1/subscriptions/vapid-public - get the VAPID public key (base64url)
  POST   /api/v1/subscriptions/test         - send a test push to my subscriptions (dev)
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import SessionDep, UserDep
from app.models.schemas import PushSubscription, User
from app.services.subscriptions import deliver_hazard_push, get_vapid_public_key

router = APIRouter()


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------


class SubscriptionRequest(BaseModel):
    endpoint: str = Field(..., description="Push service endpoint URL")
    p256dh: str = Field(..., description="Client P-256 public key (base64url)")
    auth: str = Field(..., description="Client auth secret (base64url)")
    area_lat: Optional[float] = Field(None, ge=-90, le=90)
    area_lon: Optional[float] = Field(None, ge=-180, le=180)
    radius_m: float = Field(5000.0, ge=100, le=100000)


class SubscriptionResponse(BaseModel):
    id: int
    active: bool
    area_lat: Optional[float]
    area_lon: Optional[float]
    radius_m: float


class TestPushRequest(BaseModel):
    title: str = "GeoFlux Test"
    body: str = "Push alerts are working!"
    cluster_id: Optional[int] = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/subscriptions/vapid-public", summary="Get VAPID public key for push subscription")
async def vapid_public_key():
    return {"public_key": get_vapid_public_key()}


@router.post(
    "/subscriptions/subscribe",
    response_model=SubscriptionResponse,
    summary="Subscribe to push alerts for an area",
)
async def subscribe(
    session: SessionDep,
    user: UserDep,
    payload: SubscriptionRequest,
):
    """Register or update a Web Push subscription tied to the current user."""
    raw_id = user.get("user_id")
    if not raw_id or not str(raw_id).isdigit():
        raise HTTPException(status_code=401, detail="Authentication required")
    user_id = int(raw_id)

    existing = await session.execute(
        select(PushSubscription).where(
            PushSubscription.user_id == user_id,
            PushSubscription.endpoint == payload.endpoint,
        )
    )
    sub = existing.scalar_one_or_none()
    if sub:
        sub.active = True
        sub.p256dh = payload.p256dh
        sub.auth = payload.auth
        sub.area_lat = payload.area_lat
        sub.area_lon = payload.area_lon
        sub.radius_m = payload.radius_m
    else:
        sub = PushSubscription(
            user_id=user_id,
            endpoint=payload.endpoint,
            p256dh=payload.p256dh,
            auth=payload.auth,
            area_lat=payload.area_lat,
            area_lon=payload.area_lon,
            radius_m=payload.radius_m,
            active=True,
        )
        session.add(sub)
    await session.commit()
    await session.refresh(sub)
    return SubscriptionResponse(
        id=sub.id,
        active=sub.active,
        area_lat=sub.area_lat,
        area_lon=sub.area_lon,
        radius_m=sub.radius_m,
    )


@router.post("/subscriptions/unsubscribe", summary="Deactivate a push subscription")
async def unsubscribe(
    session: SessionDep,
    user: UserDep,
    endpoint: str = Query(..., description="Push subscription endpoint to deactivate"),
):
    raw_id = user.get("user_id")
    if not raw_id or not str(raw_id).isdigit():
        raise HTTPException(status_code=401, detail="Authentication required")
    user_id = int(raw_id)

    result = await session.execute(
        select(PushSubscription).where(
            PushSubscription.user_id == user_id,
            PushSubscription.endpoint == endpoint,
        )
    )
    sub = result.scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found")
    sub.active = False
    await session.commit()
    return {"ok": True, "id": sub.id}


@router.get("/subscriptions/me", summary="List my active push subscriptions")
async def list_my_subscriptions(
    session: SessionDep,
    user: UserDep,
):
    raw_id = user.get("user_id")
    if not raw_id or not str(raw_id).isdigit():
        raise HTTPException(status_code=401, detail="Authentication required")
    user_id = int(raw_id)

    result = await session.execute(
        select(PushSubscription).where(
            PushSubscription.user_id == user_id,
            PushSubscription.active == True,  # noqa: E712
        )
    )
    subs = result.scalars().all()
    return [
        SubscriptionResponse(
            id=s.id,
            active=s.active,
            area_lat=s.area_lat,
            area_lon=s.area_lon,
            radius_m=s.radius_m,
        )
        for s in subs
    ]


@router.post("/subscriptions/test", summary="Send a test push to my subscriptions (dev)")
async def send_test_push(
    session: SessionDep,
    user: UserDep,
    payload: TestPushRequest,
):
    raw_id = user.get("user_id")
    if not raw_id or not str(raw_id).isdigit():
        raise HTTPException(status_code=401, detail="Authentication required")
    user_id = int(raw_id)

    result = await session.execute(
        select(PushSubscription).where(
            PushSubscription.user_id == user_id,
            PushSubscription.active == True,  # noqa: E712
        )
    )
    subs = result.scalars().all()
    if not subs:
        raise HTTPException(status_code=404, detail="No active subscriptions")

    push_payload = {
        "title": payload.title,
        "body": payload.body,
        "cluster_id": payload.cluster_id,
        "ts": datetime.now(timezone.utc).isoformat(),
        "type": "test",
    }

    import httpx

    from app.services.subscriptions import _send_push

    sent = 0
    for sub in subs:
        if await _send_push(sub, push_payload):
            sent += 1
    return {"sent": sent, "total": len(subs)}


# ---------------------------------------------------------------------------
# Internal helper (used by reports/hazards/demo when a hazard is promoted)
# ---------------------------------------------------------------------------


async def deliver_push_for_cluster(
    session: SessionDep,
    cluster,
    lat: float,
    lon: float,
    status: str,
) -> int:
    return await deliver_hazard_push(session, cluster, lat, lon, status)
