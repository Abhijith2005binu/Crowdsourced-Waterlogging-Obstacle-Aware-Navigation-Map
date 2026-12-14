"""Nearby hazards query, detail breakdown, and peer confirm/clear voting."""

from datetime import datetime, timezone, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from geoalchemy2 import Geography
from pydantic import BaseModel
from sqlalchemy import cast, func, select

from app.api.deps import SessionDep
from app.models.schemas import HazardAuditLog, HazardCluster, Report, User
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
):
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
    lat = float(row.lat)
    lon = float(row.lon)

    if payload.vote == "confirm":
        previous_net_confirms = min(3, max(0, c.confirmations - c.clear_votes))
        c.confirmations += 1
        c.updated_at = datetime.now(timezone.utc)
        c.expires_at = c.updated_at + timedelta(hours=2)
        current_net_confirms = min(3, max(0, c.confirmations - c.clear_votes))
        # Add only the newly earned peer-confirmation weight. Reusing the stored
        # total trust as an image score can otherwise lower the recomputed value
        # and discard a valid confirmation.
        peer_gain = W_PEER * (current_net_confirms - previous_net_confirms) / 3.0
        c.trust = min(1.0, c.trust + peer_gain)
        c.status = lifecycle_status(c.trust)
    else:
        c.clear_votes += 1
        c.updated_at = datetime.now(timezone.utc)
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
    await session.commit()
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
