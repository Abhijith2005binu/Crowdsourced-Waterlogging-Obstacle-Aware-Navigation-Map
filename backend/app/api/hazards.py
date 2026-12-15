"""Nearby hazards query, detail breakdown, and peer confirm/clear voting."""

from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import os
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from geoalchemy2 import Geography
from pydantic import BaseModel
from sqlalchemy import cast, func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import SessionDep, UserDep
from app.models.schemas import HazardAuditLog, HazardCluster, HazardVote, Report, User
from app.services.privacy import coarsen_coordinates
from app.services.trust_engine import W_PEER, decay_trust, lifecycle_status, should_resolve

router = APIRouter()


class VotePayload(BaseModel):
    vote: Literal["confirm", "clear"]


@router.get("/hazards/nearby", summary="Nearby hazards (meters via PostGIS Geography)")
async def nearby_hazards(
    session: SessionDep,
    lat: float = Query(..., description="Latitude"),
    lon: float = Query(..., description="Longitude"),
    radius_m: float = Query(3000.0, ge=10, le=50000),
    status: str | None = Query(None, description="Filter by status"),
    include_unverified: bool = Query(True, description="Include UNVERIFIED reports in grey"),
):
    point = cast(func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326), Geography)
    geom_geog = cast(HazardCluster.geom, Geography)

    stmt = select(
        HazardCluster,
        func.ST_Y(HazardCluster.geom).label("lat"),
        func.ST_X(HazardCluster.geom).label("lon"),
        func.ST_Distance(geom_geog, point).label("distance_m"),
    ).where(func.ST_DWithin(geom_geog, point, radius_m))

    if status:
        stmt = stmt.where(HazardCluster.status == status)
    elif include_unverified:
        stmt = stmt.where(HazardCluster.status.in_(["UNVERIFIED", "PROVISIONAL", "TRUSTED"]))
    else:
        stmt = stmt.where(HazardCluster.status.in_(["PROVISIONAL", "TRUSTED"]))

    stmt = stmt.order_by(HazardCluster.trust.desc(), func.ST_Distance(geom_geog, point).asc())

    result = await session.execute(stmt)
    rows = result.all()

    now = datetime.now(timezone.utc)
    out = []
    for r in rows:
        c = r.HazardCluster
        updated_at = c.updated_at
        if updated_at and updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        age_hours = (now - updated_at).total_seconds() / 3600.0 if updated_at else 0.0
        decayed = decay_trust(c.trust, age_hours) if age_hours > 0 else c.trust
        if should_resolve(c.status, c.trust, updated_at, c.clear_votes, c.confirmations):
            continue
        out.append(
            {
                "id": c.id,
                "edge_id": c.edge_id,
                "lat": float(r.lat),
                "lon": float(r.lon),
                "distance_m": round(float(r.distance_m), 1),
                "obstacle_type": c.obstacle_type,
                "severity": c.severity,
                "status": c.status,
                "trust": round(c.trust, 3),
                "fresh_trust": round(decayed, 3),
                "support": c.support,
                "confirmations": c.confirmations,
                "clear_votes": c.clear_votes,
                "updated_at": updated_at.isoformat() if updated_at else None,
            }
        )
    return out


@router.get("/hazards/{cluster_id}", summary="Get hazard details, evidence photos, and audit trail")
async def hazard_detail(cluster_id: int, session: SessionDep):
    res = await session.execute(
        select(
            HazardCluster,
            func.ST_Y(HazardCluster.geom).label("lat"),
            func.ST_X(HazardCluster.geom).label("lon"),
        ).where(HazardCluster.id == cluster_id)
    )
    row = res.first()
    if not row:
        raise HTTPException(404, "Hazard cluster not found")

    c = row.HazardCluster
    updated_at = c.updated_at
    if updated_at and updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    age_hours = (
        max(0.0, (datetime.now(timezone.utc) - updated_at).total_seconds() / 3600.0)
        if updated_at else 0.0
    )
    fresh_trust = decay_trust(c.trust, age_hours) if age_hours > 0 else c.trust
    # Recent reports near this cluster (same obstacle_type & edge_id or within 60m)
    pt = cast(func.ST_SetSRID(func.ST_MakePoint(float(row.lon), float(row.lat)), 4326), Geography)
    rep_res = await session.execute(
        select(Report)
        .where(
            Report.obstacle_type == c.obstacle_type,
            func.ST_DWithin(cast(Report.geom, Geography), pt, 60.0),
        )
        .order_by(Report.created_at.desc())
        .limit(5)
    )
    reports = rep_res.scalars().all()

    audit_res = await session.execute(
        select(HazardAuditLog)
        .where(HazardAuditLog.cluster_id == cluster_id)
        .order_by(HazardAuditLog.created_at.desc())
        .limit(10)
    )
    audits = audit_res.scalars().all()

    return {
        "id": c.id,
        "edge_id": c.edge_id,
        "lat": float(row.lat),
        "lon": float(row.lon),
        "obstacle_type": c.obstacle_type,
        "severity": c.severity,
        "status": c.status,
        "trust": round(c.trust, 3),
        "fresh_trust": round(fresh_trust, 3),
        "support": c.support,
        "confirmations": c.confirmations,
        "clear_votes": c.clear_votes,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        "evidence": [
            {
                "report_id": r.id,
                "image_url": r.image_url,
                "cnn_prob": round(r.cnn_prob, 3),
                "geo_time_score": round(r.geo_time_score, 3),
                "reported_severity": r.reported_severity,
                "taken_at": r.taken_at.isoformat() if r.taken_at else None,
            }
            for r in reports
        ],
        "audit_logs": [
            {
                "stage": a.stage,
                "details": a.details,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in audits
        ],
    }


@router.post("/hazards/{cluster_id}/vote", summary="Confirm hazard or mark road as clear")
async def vote_hazard(
    cluster_id: int,
    payload: VotePayload,
    session: SessionDep,
    request: Request,
    user: UserDep,
):
    # A vote is counted once per signed-in account. Anonymous users are keyed by
    # a one-way hash of their client address so repeated clicks cannot inflate trust.
    if user.get("authenticated") and user.get("user_id"):
        identity = f"user:{user['user_id']}"
    else:
        # The deployed nginx proxy overwrites X-Real-IP with the socket peer.
        client_ip = request.headers.get("x-real-ip") or (request.client.host if request.client else None)
        if not client_ip:
            raise HTTPException(400, "Could not establish a voter identity")
        identity = f"network:{client_ip}"
    secret = os.getenv("JWT_SECRET", "local-development-voter-key").encode()
    voter_key = hmac.new(secret, identity.encode(), hashlib.sha256).hexdigest()

    existing_vote = await session.execute(
        select(HazardVote).where(
            HazardVote.cluster_id == cluster_id,
            HazardVote.voter_key == voter_key,
        )
    )
    previous_vote = existing_vote.scalar_one_or_none()
    if previous_vote is not None and previous_vote.vote == payload.vote:
        raise HTTPException(409, "You have already cast this vote")

    res = await session.execute(
        select(
            HazardCluster,
            func.ST_Y(HazardCluster.geom).label("lat"),
            func.ST_X(HazardCluster.geom).label("lon"),
        ).where(HazardCluster.id == cluster_id).with_for_update()
    )
    row = res.first()
    if not row:
        raise HTTPException(404, "Hazard cluster not found")

    c = row.HazardCluster
    if c.status == "RESOLVED":
        raise HTTPException(409, "This hazard has already been resolved")
    lat = float(row.lat)
    lon = float(row.lon)

    previous_net_confirms = min(3, max(0, c.confirmations - c.clear_votes))
    if previous_vote is None:
        session.add(HazardVote(cluster_id=cluster_id, voter_key=voter_key, vote=payload.vote))
    else:
        if previous_vote.vote == "confirm":
            c.confirmations = max(0, c.confirmations - 1)
        else:
            c.clear_votes = max(0, c.clear_votes - 1)
        previous_vote.vote = payload.vote

    if payload.vote == "confirm":
        c.confirmations += 1
        c.updated_at = datetime.now(timezone.utc)
        c.expires_at = c.updated_at + timedelta(hours=2)
        current_net_confirms = min(3, max(0, c.confirmations - c.clear_votes))
    else:
        c.clear_votes += 1
        c.updated_at = datetime.now(timezone.utc)
        current_net_confirms = min(3, max(0, c.confirmations - c.clear_votes))

    # Apply only the change in peer evidence so stored report/image evidence is
    # preserved when votes are added or corrected.
    peer_delta = W_PEER * (current_net_confirms - previous_net_confirms) / 3.0
    c.trust = max(0.0, min(1.0, c.trust + peer_delta))
    if payload.vote == "confirm":
        c.status = lifecycle_status(c.trust)
    else:
        if should_resolve(c.status, c.trust, c.updated_at, c.clear_votes, c.confirmations):
            c.status = "RESOLVED"
            c.trust = max(0.0, round(c.trust * 0.25, 3))
            clat, clon = coarsen_coordinates(lat, lon)
            c.geom = f"SRID=4326;POINT({clon} {clat})"
            lat, lon = clat, clon
        else:
            c.trust = max(0.1, round(c.trust - 0.12, 3))
            c.status = lifecycle_status(c.trust)

    session.add(
        HazardAuditLog(
            cluster_id=c.id,
            stage="peer_vote",
            details={
                "vote": payload.vote,
                "confirmations": c.confirmations,
                "clear_votes": c.clear_votes,
                "trust": round(c.trust, 3),
                "status": c.status,
            },
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        # The unique key also protects against two simultaneous requests.
        await session.rollback()
        raise HTTPException(409, "You have already voted on this hazard")
    await session.refresh(c)

    from app.main import manager
    await manager.broadcast(
        {
            "type": "hazard_alert",
            "cluster_id": c.id,
            "edge_id": c.edge_id,
            "status": c.status,
            "trust": round(c.trust, 3),
            "severity": c.severity,
            "obstacle_type": c.obstacle_type,
            "support": c.support,
            "confirmations": c.confirmations,
            "clear_votes": c.clear_votes,
            "lat": lat,
            "lon": lon,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    return {
        "id": c.id,
        "status": c.status,
        "trust": round(c.trust, 3),
        "confirmations": c.confirmations,
        "clear_votes": c.clear_votes,
        "lat": lat,
        "lon": lon,
    }
