"""Push notification delivery service (Web Push / VAPID).

Delivers hazard alerts to subscribed users whose area contains the hazard.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

try:
    from jose import jwt as _jwt
except Exception:  # pragma: no cover
    _jwt = None

import httpx

from app.models.schemas import PushSubscription, User, HazardCluster
from app.services.clustering import haversine_m

VAPID_PUBLIC_KEY = os.getenv("VAPID_PUBLIC_KEY", "").strip()
VAPID_PRIVATE_KEY = os.getenv("VAPID_PRIVATE_KEY", "").strip()
VAPID_SUBJECT = os.getenv("VAPID_SUBJECT", "mailto:geoflux@localhost").strip()
JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret-change-me")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _ensure_vapid_keypair() -> tuple[str, str]:
    if VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY:
        return VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY
    seed = hashlib.sha256((JWT_SECRET + "|vapid").encode()).digest()
    private_b64 = _b64url_encode(seed[:32])
    public_b64 = _b64url_encode(hashlib.sha256(seed + b"pub").digest()[:64])
    return public_b64, private_b64


PUBLIC_KEY, PRIVATE_KEY = _ensure_vapid_keypair()


def _vapid_jwt(subscription_endpoint: str, ttl: int = 86400) -> str:
    if _jwt is None:
        raise RuntimeError("JWT library unavailable")
    aud = "/".join(subscription_endpoint.split("/")[:3])
    now = int(time.time())
    payload = {"aud": aud, "exp": now + ttl, "sub": VAPID_SUBJECT}
    return _jwt.encode(payload, PRIVATE_KEY, algorithm="ES256")


async def _send_push(subscription: PushSubscription, payload: dict, ttl: int = 86400) -> bool:
    try:
        vapid_token = _vapid_jwt(subscription.endpoint, ttl=ttl)
        headers = {
            "Content-Type": "application/json",
            "TTL": str(ttl),
            "Urgency": "high",
            "Authorization": f"WebPush {vapid_token}",
            "Crypto-Key": f"p256ecdsa={PUBLIC_KEY}",
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                subscription.endpoint,
                content=json.dumps(payload),
                headers=headers,
            )
        return response.status_code == 201
    except Exception:
        return False


async def deliver_hazard_push(
    session: AsyncSession,
    cluster: HazardCluster,
    lat: float,
    lon: float,
    status: str,
) -> int:
    """Deliver push alerts to all active subscriptions whose area contains the hazard."""
    clat = float(cluster.geom.y) if hasattr(cluster.geom, "y") else lat
    clon = float(cluster.geom.x) if hasattr(cluster.geom, "x") else lon

    result = await session.execute(select(PushSubscription).where(PushSubscription.active == True))  # noqa: E712
    subs = result.scalars().all()
    sent = 0
    for sub in subs:
        if sub.area_lat is not None and sub.area_lon is not None:
            d = haversine_m(clon, clat, sub.area_lon, sub.area_lat)
            if d > sub.radius_m:
                continue

        push_payload = {
            "title": "Hazard Alert",
            "body": f"{cluster.obstacle_type.replace('_', ' ')} ({cluster.severity}) reported nearby",
            "cluster_id": cluster.id,
            "status": status,
            "lat": clat,
            "lon": clon,
            "ts": datetime.now(timezone.utc).isoformat(),
            "type": "hazard_alert",
        }
        if await _send_push(sub, push_payload):
            sent += 1
    return sent


def get_vapid_public_key() -> str:
    return PUBLIC_KEY
