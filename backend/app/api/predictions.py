"""Future waterlogging / obstacle risk prediction (Stage 5B)."""

from datetime import datetime, timezone

from fastapi import APIRouter, Query
from geoalchemy2 import Geography
from sqlalchemy import cast, func, select

from app.api.deps import SessionDep
from app.models.schemas import HazardCluster, RoadEdge
from app.services.forecast import (
    forecast_rainfall_mm, load_forecast_model, predict_risk_score, predict_risk_scores,
)

router = APIRouter()

# Approximate Kerala bounding box (covers the full state).
KERALA_BOUNDS = {
    "min_lat": 8.18,
    "max_lat": 12.79,
    "min_lon": 74.86,
    "max_lon": 77.42,
}


def _kerala_grid_points(step_deg: float = 0.045) -> list[tuple[float, float]]:
    """Generate a point grid spanning Kerala (coarse enough for heatmap rendering)."""
    points: list[tuple[float, float]] = []
    lat = KERALA_BOUNDS["min_lat"]
    # small epsilon to include upper bound
    while lat <= KERALA_BOUNDS["max_lat"] + 1e-9:
        lon = KERALA_BOUNDS["min_lon"]
        while lon <= KERALA_BOUNDS["max_lon"] + 1e-9:
            points.append((round(lat, 5), round(lon, 5)))
            lon += step_deg
        lat += step_deg
    return points
@router.get("/predictions/future", summary="Future risk forecast for a location")
async def future_predictions(
    session: SessionDep,
    lat: float = Query(...),
    lon: float = Query(...),
    horizon_hours: int = Query(3, ge=1, le=24),
    radius_m: float = Query(1500.0, ge=100, le=50000),
    rainfall_mm: float | None = Query(None, ge=0.0, le=200.0),
):
    rainfall_source = "provided"
    if rainfall_mm is None:
        rainfall_mm, rainfall_source = await forecast_rainfall_mm(lat, lon, horizon_hours, 14.0)
    point = cast(func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326), Geography)
    stmt = select(func.count(HazardCluster.id)).where(
        func.ST_DWithin(cast(HazardCluster.geom, Geography), point, radius_m),
        HazardCluster.status.in_(["PROVISIONAL", "TRUSTED"]),
    )
    count = (await session.execute(stmt)).scalar() or 0

    edge_res = await session.execute(
        select(func.avg(RoadEdge.elevation_m)).where(
            func.ST_DWithin(cast(RoadEdge.geom, Geography), point, radius_m)
        )
    )
    avg_elev = float(edge_res.scalar() or 45.0)
    hour = (datetime.now(timezone.utc).hour + horizon_hours) % 24
    risk = predict_risk_score(count, avg_elev, hour, rainfall_mm)

    return {
        "lat": lat,
        "lon": lon,
        "horizon_hours": horizon_hours,
        "radius_m": radius_m,
        "rainfall_mm": rainfall_mm,
        "rainfall_source": rainfall_source,
        "avg_elevation_m": round(avg_elev, 1),
        "future_risk_probability": round(risk, 3),
        "cluster_count": count,
        "basis": "trained_model" if load_forecast_model() else "fallback_formula",
    }


@router.get("/predictions/heatmap", summary="Spatial grid / road-segment future risk GeoJSON")
async def future_heatmap(
    session: SessionDep,
    lat: float = Query(...),
    lon: float = Query(...),
    horizon_hours: int = Query(3, ge=1, le=24),
    radius_m: float = Query(2000.0, ge=200, le=50000),
    rainfall_mm: float | None = Query(None, ge=0.0, le=200.0),
    scope: str = Query("local", pattern="^(local|kerala)$"),
    step_deg: float = Query(0.05, ge=0.01, le=0.2),
    max_points: int = Query(1200, ge=25, le=5000),
):
    rainfall_source = "provided"
    if rainfall_mm is None:
        rainfall_mm, rainfall_source = await forecast_rainfall_mm(lat, lon, horizon_hours, 16.0)

    hour = (datetime.now(timezone.utc).hour + horizon_hours) % 24
    features: list[dict] = []

    if scope == "kerala":
        # State-wide grid covering all of Kerala.
        grid = _kerala_grid_points(step_deg=step_deg)
        if len(grid) > max_points:
            # Downsample uniformly to cap payload size.
            stride = max(1, (len(grid) + max_points - 1) // max_points)
            grid = grid[::stride][:max_points]

        # Use active hazard clusters within Kerala bbox as influence points.
        cluster_rows = (await session.execute(
            select(
                func.ST_Y(HazardCluster.geom).label("clat"),
                func.ST_X(HazardCluster.geom).label("clon"),
                HazardCluster.support,
            ).where(
                HazardCluster.status.in_(["PROVISIONAL", "TRUSTED"]),
                func.ST_Y(HazardCluster.geom).between(KERALA_BOUNDS["min_lat"], KERALA_BOUNDS["max_lat"]),
                func.ST_X(HazardCluster.geom).between(KERALA_BOUNDS["min_lon"], KERALA_BOUNDS["max_lon"]),
            )
        )).all()
        clusters = [(float(r.clat), float(r.clon), max(1, int(r.support or 1))) for r in cluster_rows]

        # Simple spatial influence: nearby clusters raise local risk frequency.
        # Elevation heuristic: coastal/low-lying west/southwest areas slightly lower.
        model_inputs = []
        for glat, glon in grid:
            freq = 0.0
            for clat, clon, support in clusters:
                dlat = glat - clat
                dlon = glon - clon
                # ~0.05 deg radius influence (~5.5km)
                dist2 = dlat * dlat + dlon * dlon
                if dist2 <= (step_deg * 1.6) ** 2:
                    freq += support * max(0.2, 1.0 - (dist2 ** 0.5) / (step_deg * 1.6))
            # Rough Kerala elevation proxy: low near coast (smaller lon) and backwaters
            coastal_factor = max(0.0, min(1.0, (76.4 - glon) / 1.2))
            base_elev = 18.0 + (1.0 - coastal_factor) * 70.0
            # Slightly lower elevation in known lowland belts
            if 8.4 <= glat <= 10.2 and glon <= 76.6:
                base_elev -= 8.0
            model_inputs.append((min(freq, 8.0), max(5.0, base_elev), hour, rainfall_mm))

        risks = predict_risk_scores(model_inputs)
        for (glat, glon), risk in zip(grid, risks):
            features.append(
                {
                    "type": "Feature",
                    "properties": {"risk": round(risk, 3)},
                    "geometry": {"type": "Point", "coordinates": [glon, glat]},
                }
            )

        return {
            "type": "FeatureCollection",
            "features": features,
            "properties": {
                "rainfall_mm": rainfall_mm,
                "rainfall_source": rainfall_source,
                "scope": "kerala",
                "step_deg": step_deg,
                "points": len(features),
                "bounds": KERALA_BOUNDS,
            },
        }

    # Local mode (existing behavior): road-segment points near requested location.
    point = cast(func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326), Geography)
    edge_stmt = (
        select(
            RoadEdge.id,
            RoadEdge.name,
            RoadEdge.elevation_m,
            func.ST_Y(func.ST_Centroid(RoadEdge.geom)).label("elat"),
            func.ST_X(func.ST_Centroid(RoadEdge.geom)).label("elon"),
        )
        .where(func.ST_DWithin(cast(RoadEdge.geom, Geography), point, radius_m))
        .limit(max_points)
    )
    edge_rows = (await session.execute(edge_stmt)).all()

    cluster_stmt = select(
        HazardCluster.edge_id,
        func.count(HazardCluster.id).label("cnt"),
    ).where(
        HazardCluster.status.in_(["PROVISIONAL", "TRUSTED"]),
        func.ST_DWithin(cast(HazardCluster.geom, Geography), point, radius_m),
    ).group_by(HazardCluster.edge_id)
    cluster_counts = {r.edge_id: r.cnt for r in (await session.execute(cluster_stmt)).all()}

    if edge_rows:
        model_inputs = []
        for r in edge_rows:
            freq = cluster_counts.get(r.id, 0)
            elev = float(r.elevation_m or 45.0)
            model_inputs.append((freq, elev, hour, rainfall_mm))
        risks = predict_risk_scores(model_inputs)
        for r, risk in zip(edge_rows, risks):
            elev = float(r.elevation_m or 45.0)
            features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "edge_id": r.id,
                        "name": r.name,
                        "risk": round(risk, 3),
                        "elevation_m": elev,
                    },
                    "geometry": {"type": "Point", "coordinates": [float(r.elon), float(r.elat)]},
                }
            )
    else:
        # Synthetic grid around requested coordinates when outside seeded edges.
        # Scale grid extent with radius so larger radii actually cover more area.
        span_deg = max(0.01, min(0.45, (radius_m / 111000.0) * 0.9))
        steps = 9
        offsets = [(-span_deg + (2 * span_deg) * i / (steps - 1)) for i in range(steps)]
        points = [
            (dx, dy,
             1 if (abs(dx) < span_deg * 0.25 and abs(dy) < span_deg * 0.25) else 0,
             38.0 if abs(dx) < span_deg * 0.25 and abs(dy) < span_deg * 0.25 else 52.0)
            for dy in offsets
            for dx in offsets
        ]
        risks = predict_risk_scores([
            (freq, elev, hour, rainfall_mm) for _, _, freq, elev in points
        ])
        for (dx, dy, _, _), risk in zip(points, risks):
            features.append(
                {
                    "type": "Feature",
                    "properties": {"risk": round(risk, 3)},
                    "geometry": {"type": "Point", "coordinates": [lon + dx, lat + dy]},
                }
            )

    return {
        "type": "FeatureCollection",
        "features": features,
        "properties": {
            "rainfall_mm": rainfall_mm,
            "rainfall_source": rainfall_source,
            "scope": "local",
            "radius_m": radius_m,
            "points": len(features),
        },
    }
