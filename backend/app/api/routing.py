"""Dynamic flood- & obstacle-aware routing (Stage 6)."""

from fastapi import APIRouter, Query, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.api.deps import SessionDep
from app.models.schemas import RoadEdge, HazardCluster
from app.services.routing import (
    compute_routes,
    _edge_cost,
    _severity_weight,
    _freshness,
    VEHICLE_PROFILES,
)
from app.services.forecast import forecast_rainfall_mm

router = APIRouter()


@router.post("/route", summary="Fastest vs safest route (vehicle- & time-aware)")
async def route(
    session: SessionDep,
    origin_lat: float = Query(...),
    origin_lon: float = Query(...),
    dest_lat: float = Query(...),
    dest_lon: float = Query(...),
    penalty_multiplier: float = Query(5.0, ge=0, le=50),
    proactive: bool = Query(False, description="Factor future flood risk into edge weights"),
    rainfall_mm: float | None = Query(None, ge=0.0, le=200.0, description="Expected rainfall over the forecast horizon"),
    vehicle_type: str = Query("car", description="car | bike | bus | ambulance"),
    departure_time: str | None = Query(None, description="ISO 8601 departure time; defaults to now"),
):
    rainfall_source = "provided"
    if rainfall_mm is None:
        rainfall_mm, rainfall_source = await forecast_rainfall_mm(origin_lat, origin_lon, 3, 16.0)

    # Resolve departure hour for time-aware risk forecasting
    departure_hour = None
    if departure_time:
        try:
            from datetime import datetime, timezone

            dt = datetime.fromisoformat(departure_time.replace("Z", "+00:00"))
            departure_hour = dt.hour
        except ValueError:
            departure_hour = None

    fastest, safest = await compute_routes(
        session,
        origin_lon,
        origin_lat,
        dest_lon,
        dest_lat,
        A=penalty_multiplier,
        proactive=proactive,
        rainfall_mm=rainfall_mm,
        vehicle_type=vehicle_type,
        departure_hour=departure_hour,
    )
    profile = VEHICLE_PROFILES.get(vehicle_type, VEHICLE_PROFILES["car"])
    return {
        "fastest": fastest,
        "safest": safest,
        "penalty_multiplier": penalty_multiplier,
        "proactive": proactive,
        "proactive_applied": bool(safest.get("proactive_applied", proactive and safest.get("proactive", False))),
        "rainfall_mm": rainfall_mm,
        "rainfall_source": rainfall_source,
        "vehicle_type": vehicle_type,
        "vehicle_profile": profile,
        "departure_hour": departure_hour,
    }


@router.get("/route/cost-preview", summary="Preview edge cost for a road segment")
async def cost_preview(
    session: SessionDep,
    edge_id: int = Query(...),
    penalty_multiplier: float = Query(5.0),
):
    edge = await session.get(RoadEdge, edge_id)
    if not edge:
        return {"error": "edge not found"}
    result = await session.execute(
        select(HazardCluster).where(
            HazardCluster.edge_id == edge_id,
            HazardCluster.status.in_(["PROVISIONAL", "TRUSTED"]),
        )
    )
    clusters = result.scalars().all()
    base = edge.length_m * edge.base_cost
    weighted = _edge_cost(edge, clusters, penalty_multiplier)
    return {
        "edge_id": edge_id,
        "base_cost_m": round(base, 2),
        "weighted_cost_m": round(weighted, 2),
        "penalty_multiplier": penalty_multiplier,
        "active_clusters": [
            {
                "id": c.id,
                "status": c.status,
                "severity": c.severity,
                "trust": round(c.trust, 3),
                "severity_weight": _severity_weight(c.severity),
                "freshness": round(_freshness(c.updated_at), 3),
            }
            for c in clusters
        ],
    }
