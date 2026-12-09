"""Moderator queue & decision endpoints for borderline / flagged reports."""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import SessionDep, ModeratorDep
from app.models.schemas import HazardAuditLog, HazardCluster

router = APIRouter()


class ModeratorDecision(BaseModel):
    action: Literal["approve", "reject"]


@router.get("/moderator/queue", summary="Borderline clusters needing review")
async def moderator_queue(
    session: SessionDep,
    min_trust: float = Query(0.25, ge=0, le=1),
    max_trust: float = Query(0.75, ge=0, le=1),
    limit: int = Query(50, ge=1, le=200),
):
    stmt = (
        select(
            HazardCluster,
            func.ST_Y(HazardCluster.geom).label("lat"),
            func.ST_X(HazardCluster.geom).label("lon"),
        )
        .where(HazardCluster.status.in_(["UNVERIFIED", "PROVISIONAL"]))
        .where(HazardCluster.trust.between(min_trust, max_trust))
        .order_by(HazardCluster.updated_at.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    rows = result.all()
    return [
        {
            "id": r.HazardCluster.id,
            "status": r.HazardCluster.status,
            "trust": round(r.HazardCluster.trust, 3),
            "severity": r.HazardCluster.severity,
            "obstacle_type": r.HazardCluster.obstacle_type,
            "support": r.HazardCluster.support,
            "confirmations": r.HazardCluster.confirmations,
            "clear_votes": r.HazardCluster.clear_votes,
            "lat": float(r.lat),
            "lon": float(r.lon),
            "updated_at": (
                r.HazardCluster.updated_at.isoformat()
                if r.HazardCluster.updated_at
                else None
            ),
        }
        for r in rows
    ]


@router.post("/moderator/{cluster_id}/decide", summary="Approve or reject a borderline cluster")
async def moderator_decide(
    cluster_id: int,
    payload: ModeratorDecision,
    session: SessionDep,
    moderator: ModeratorDep,
):
    cluster = await session.get(HazardCluster, cluster_id)
    if not cluster:
        raise HTTPException(404, "Cluster not found")

    if payload.action == "approve":
        cluster.status = "TRUSTED"
        cluster.trust = max(cluster.trust, 0.80)
    else:
        cluster.status = "RESOLVED"
        cluster.trust = 0.0

    cluster.updated_at = datetime.now(timezone.utc)
    session.add(
        HazardAuditLog(
            cluster_id=cluster.id,
            stage="moderator",
            details={"action": payload.action, "status": cluster.status, "trust": cluster.trust},
        )
    )
    await session.commit()
    await session.refresh(cluster)
    return {"id": cluster.id, "status": cluster.status, "trust": round(cluster.trust, 3)}
