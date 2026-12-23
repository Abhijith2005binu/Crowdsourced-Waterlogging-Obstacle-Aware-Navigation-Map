"""Municipal authority dashboard & hazard dispatch workflow.

Roles: authority (municipal field team / city operator)

Endpoints:
  GET    /api/v1/authority/dashboard          - overview stats + recent hazards
  GET    /api/v1/authority/hazards            - all hazards with filters
  POST   /api/v1/authority/hazards/{id}/assign - assign a hazard to a field worker
  POST   /api/v1/authority/hazards/{id}/status - update dispatch status
  GET    /api/v1/authority/assignments        - my assignments (assigned_to me)
  POST   /api/v1/authority/zones              - create a coverage zone
  GET    /api/v1/authority/zones              - list coverage zones
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, HTTPException, Query, status, Depends
from pydantic import BaseModel
from sqlalchemy import cast, func, select
from geoalchemy2 import Geography
from geoalchemy2.shape import from_shape, to_shape
from shapely.geometry import mapping, shape
from shapely.wkb import loads as wkb_loads

from app.api.deps import SessionDep, UserDep
from app.models.schemas import (
    AuthorityZone,
    DispatchAssignment,
    HazardCluster,
    HazardAuditLog,
    PushSubscription,
    User,
)

router = APIRouter()


def require_authority(user: UserDep) -> dict:
    if user.get("role") not in ("authority", "moderator", "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authority access required",
        )
    return user


AuthorityDep = Annotated[dict, Depends(require_authority)]


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class HazardListItem(BaseModel):
    id: int
    status: str
    trust: float
    severity: str
    obstacle_type: str
    support: int
    confirmations: int
    clear_votes: int
    lat: float
    lon: float
    updated_at: Optional[str]
    dispatch_status: Optional[str] = None
    assigned_to: Optional[str] = None


class DashboardStats(BaseModel):
    total_hazards: int
    trusted_hazards: int
    unresolved_hazards: int
    active_assignments: int
    resolved_today: int


class AssignRequest(BaseModel):
    assigned_to_user_id: Optional[int] = None
    notes: Optional[str] = None


class StatusUpdateRequest(BaseModel):
    status: str  # assigned | in_progress | resolved | rejected
    notes: Optional[str] = None


class ZoneCreateRequest(BaseModel):
    name: str
    description: Optional[str] = None
    # GeoJSON geometry (Polygon)
    geometry: dict


class ZoneResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    geometry: dict
    created_at: str


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/authority/dashboard",
    response_model=DashboardStats,
    summary="Authority dashboard overview",
)
async def authority_dashboard(
    session: SessionDep,
    user: AuthorityDep = None,
):
    _ = require_authority(user)

    total = (await session.execute(select(func.count(HazardCluster.id)))).scalar() or 0
    trusted = (
        await session.execute(
            select(func.count(HazardCluster.id)).where(HazardCluster.status == "TRUSTED")
        )
    ).scalar() or 0
    unresolved = (
        await session.execute(
            select(func.count(HazardCluster.id)).where(
                HazardCluster.status.in_(["UNVERIFIED", "PROVISIONAL", "TRUSTED"])
            )
        )
    ).scalar() or 0
    active_assignments = (
        await session.execute(
            select(func.count(DispatchAssignment.id)).where(
                DispatchAssignment.status.in_(["assigned", "in_progress"])
            )
        )
    ).scalar() or 0
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    resolved_today = (
        await session.execute(
            select(func.count(DispatchAssignment.id)).where(
                DispatchAssignment.status == "resolved",
                DispatchAssignment.resolved_at >= today_start,
            )
        )
    ).scalar() or 0

    return DashboardStats(
        total_hazards=total,
        trusted_hazards=trusted,
        unresolved_hazards=unresolved,
        active_assignments=active_assignments,
        resolved_today=resolved_today,
    )


@router.get(
    "/authority/hazards",
    summary="List all hazards for authority review",
)
async def authority_hazards(
    session: SessionDep,
    user: AuthorityDep = None,
    status_filter: Optional[str] = Query(None, description="Filter by cluster status"),
    dispatch_filter: Optional[str] = Query(None, description="Filter by dispatch status"),
    limit: int = Query(100, ge=1, le=500),
):
    _ = require_authority(user)

    stmt = (
        select(
            HazardCluster,
            func.ST_Y(HazardCluster.geom).label("lat"),
            func.ST_X(HazardCluster.geom).label("lon"),
        )
        .outerjoin(
            DispatchAssignment,
            DispatchAssignment.cluster_id == HazardCluster.id,
        )
    )
    if status_filter:
        stmt = stmt.where(HazardCluster.status == status_filter)
    if dispatch_filter:
        stmt = stmt.where(DispatchAssignment.status == dispatch_filter)
    stmt = stmt.order_by(HazardCluster.updated_at.desc()).limit(limit)

    result = await session.execute(stmt)
    rows = result.all()
    out = []
    for r in rows:
        c = r.HazardCluster
        # Get latest assignment for this cluster
        assign_result = await session.execute(
            select(DispatchAssignment, User.pseudonym)
            .outerjoin(User, DispatchAssignment.assigned_to_user_id == User.id)
            .where(DispatchAssignment.cluster_id == c.id)
            .order_by(DispatchAssignment.assigned_at.desc())
            .limit(1)
        )
        assign_row = assign_result.first()
        out.append(
            {
                "id": c.id,
                "status": c.status,
                "trust": round(c.trust, 3),
                "severity": c.severity,
                "obstacle_type": c.obstacle_type,
                "support": c.support,
                "confirmations": c.confirmations,
                "clear_votes": c.clear_votes,
                "lat": float(r.lat),
                "lon": float(r.lon),
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
                "dispatch_status": assign_row[0].status if assign_row else None,
                "assigned_to": assign_row[1] if assign_row else None,
            }
        )
    return out


@router.post(
    "/authority/hazards/{cluster_id}/assign",
    summary="Assign a hazard to a field worker",
)
async def assign_hazard(
    cluster_id: int,
    payload: AssignRequest,
    session: SessionDep,
    user: AuthorityDep = None,
):
    _ = require_authority(user)
    raw_id = user.get("user_id")
    if not raw_id or not str(raw_id).isdigit():
        raise HTTPException(status_code=401, detail="Authentication required")
    assigned_by = int(raw_id)

    cluster = await session.get(HazardCluster, cluster_id)
    if not cluster:
        raise HTTPException(status_code=404, detail="Hazard cluster not found")

    # Resolve any open assignment for this cluster
    open_assign = (
        await session.execute(
            select(DispatchAssignment).where(
                DispatchAssignment.cluster_id == cluster_id,
                DispatchAssignment.status.in_(["assigned", "in_progress"]),
            )
        )
    ).scalars().all()
    for a in open_assign:
        a.status = "rejected"
        a.updated_at = datetime.now(timezone.utc)

    assignment = DispatchAssignment(
        cluster_id=cluster_id,
        assigned_to_user_id=payload.assigned_to_user_id,
        assigned_by_user_id=assigned_by,
        status="assigned",
        notes=payload.notes,
        assigned_at=datetime.now(timezone.utc),
    )
    session.add(assignment)

    session.add(
        HazardAuditLog(
            cluster_id=cluster_id,
            stage="authority_assign",
            details={
                "assigned_to": payload.assigned_to_user_id,
                "assigned_by": assigned_by,
                "notes": payload.notes,
            },
        )
    )
    await session.commit()
    await session.refresh(assignment)
    return {
        "id": assignment.id,
        "cluster_id": cluster_id,
        "assigned_to": payload.assigned_to_user_id,
        "status": assignment.status,
    }


@router.post(
    "/authority/hazards/{cluster_id}/status",
    summary="Update dispatch status for a hazard",
)
async def update_dispatch_status(
    cluster_id: int,
    payload: StatusUpdateRequest,
    session: SessionDep,
    user: AuthorityDep = None,
):
    _ = require_authority(user)
    raw_id = user.get("user_id")
    if not raw_id or not str(raw_id).isdigit():
        raise HTTPException(status_code=401, detail="Authentication required")

    assignment = (
        await session.execute(
            select(DispatchAssignment).where(
                DispatchAssignment.cluster_id == cluster_id,
                DispatchAssignment.status.in_(["assigned", "in_progress"]),
            )
        )
    ).scalar_one_or_none()
    if not assignment:
        raise HTTPException(status_code=404, detail="No active assignment for this hazard")

    assignment.status = payload.status
    assignment.updated_at = datetime.now(timezone.utc)
    if payload.status == "resolved":
        assignment.resolved_at = datetime.now(timezone.utc)
    if payload.notes:
        assignment.notes = payload.notes

    session.add(
        HazardAuditLog(
            cluster_id=cluster_id,
            stage="authority_dispatch",
            details={
                "status": payload.status,
                "updated_by": int(raw_id),
                "notes": payload.notes,
            },
        )
    )
    await session.commit()
    await session.refresh(assignment)
    return {
        "id": assignment.id,
        "cluster_id": cluster_id,
        "status": assignment.status,
        "resolved_at": assignment.resolved_at.isoformat() if assignment.resolved_at else None,
    }


@router.get(
    "/authority/assignments",
    summary="List assignments for the current authority user",
)
async def my_assignments(
    session: SessionDep,
    user: AuthorityDep = None,
):
    _ = require_authority(user)
    raw_id = user.get("user_id")
    if not raw_id or not str(raw_id).isdigit():
        raise HTTPException(status_code=401, detail="Authentication required")
    user_id = int(raw_id)

    result = await session.execute(
        select(
            DispatchAssignment,
            HazardCluster,
            func.ST_Y(HazardCluster.geom).label("lat"),
            func.ST_X(HazardCluster.geom).label("lon"),
        )
        .join(HazardCluster, DispatchAssignment.cluster_id == HazardCluster.id)
        .where(DispatchAssignment.assigned_to_user_id == user_id)
        .order_by(DispatchAssignment.assigned_at.desc())
    )
    rows = result.all()
    return [
        {
            "id": r.DispatchAssignment.id,
            "cluster_id": r.HazardCluster.id,
            "status": r.DispatchAssignment.status,
            "notes": r.DispatchAssignment.notes,
            "assigned_at": r.DispatchAssignment.assigned_at.isoformat()
            if r.DispatchAssignment.assigned_at
            else None,
            "resolved_at": r.DispatchAssignment.resolved_at.isoformat()
            if r.DispatchAssignment.resolved_at
            else None,
            "hazard_status": r.HazardCluster.status,
            "severity": r.HazardCluster.severity,
            "obstacle_type": r.HazardCluster.obstacle_type,
            "lat": float(r.lat),
            "lon": float(r.lon),
        }
        for r in rows
    ]


@router.post(
    "/authority/zones",
    response_model=ZoneResponse,
    summary="Create a municipal coverage zone (Polygon)",
)
async def create_zone(
    payload: ZoneCreateRequest,
    session: SessionDep,
    user: AuthorityDep = None,
):
    _ = require_authority(user)
    raw_id = user.get("user_id")
    if not raw_id or not str(raw_id).isdigit():
        raise HTTPException(status_code=401, detail="Authentication required")

    try:
        geom_shape = shape(payload.geometry)
        if geom_shape.geom_type != "Polygon":
            raise ValueError("Geometry must be a Polygon")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid geometry: {exc}")

    srid_geom = from_shape(geom_shape, srid=4326)
    zone = AuthorityZone(
        name=payload.name,
        description=payload.description,
        geom=srid_geom,
        created_by_user_id=int(raw_id),
    )
    session.add(zone)
    await session.commit()
    await session.refresh(zone)
    # Return the input geometry (validated) for the response
    return ZoneResponse(
        id=zone.id,
        name=zone.name,
        description=zone.description,
        geometry=payload.geometry,
        created_at=zone.created_at.isoformat() if zone.created_at else "",
    )


@router.get(
    "/authority/zones",
    summary="List municipal coverage zones",
)
async def list_zones(session: SessionDep, user: AuthorityDep = None):
    _ = require_authority(user)
    result = await session.execute(select(AuthorityZone).order_by(AuthorityZone.created_at.desc()))
    zones = result.scalars().all()
    out = []
    for z in zones:
        try:
            geom_shape = wkb_loads(bytes(z.geom.data)) if hasattr(z.geom, "data") else None
            gj = mapping(geom_shape) if geom_shape else {"type": "Polygon", "coordinates": []}
        except Exception:
            gj = {"type": "Polygon", "coordinates": []}
        out.append(
            ZoneResponse(
                id=z.id,
                name=z.name,
                description=z.description,
                geometry=gj,
                created_at=z.created_at.isoformat() if z.created_at else "",
            )
        )
    return out
