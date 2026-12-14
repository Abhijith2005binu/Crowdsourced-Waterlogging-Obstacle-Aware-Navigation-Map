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
@router.get("/predictions/future", summary="Future risk forecast for a location")
async def future_predictions(
    session: SessionDep,
    lat: float = Query(...),
    lon: float = Query(...),
    horizon_hours: int = Query(3, ge=1, le=24),
    radius_m: float = Query(1500.0, ge=100, le=10000),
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
        "basis": "forecast_joblib" if load_forecast_model() else "spatiotemporal_risk_model",
    }


@router.get("/predictions/heatmap", summary="Spatial grid / road-segment future risk GeoJSON")
async def future_heatmap(
    session: SessionDep,
    lat: float = Query(...),
    lon: float = Query(...),
    horizon_hours: int = Query(3, ge=1, le=24),
    radius_m: float = Query(2000.0, ge=200, le=15000),
    rainfall_mm: float | None = Query(None, ge=0.0, le=200.0),
):
    rainfall_source = "provided"
    if rainfall_mm is None:
        rainfall_mm, rainfall_source = await forecast_rainfall_mm(lat, lon, horizon_hours, 16.0)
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
        .limit(120)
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

    hour = (datetime.now(timezone.utc).hour + horizon_hours) % 24
    features = []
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
        # Synthetic grid around requested coordinates when outside seeded edges
        points = [
            (dx, dy,
             1 if (abs(dx) < 0.003 and abs(dy) < 0.003) else 0,
             38.0 if abs(dx) < 0.003 and abs(dy) < 0.003 else 52.0)
            for dy in (-0.004, -0.002, 0.0, 0.002, 0.004)
            for dx in (-0.004, -0.002, 0.0, 0.002, 0.004)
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
        "properties": {"rainfall_mm": rainfall_mm, "rainfall_source": rainfall_source},
    }
