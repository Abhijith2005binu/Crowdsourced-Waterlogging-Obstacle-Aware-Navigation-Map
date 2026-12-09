"""Future waterlogging / obstacle risk prediction (Stage 5B)."""

import math
import os
from datetime import datetime, timezone

from fastapi import APIRouter, Query
from geoalchemy2 import Geography
from sqlalchemy import cast, func, select

from app.api.deps import SessionDep
from app.models.schemas import HazardCluster, RoadEdge

router = APIRouter()
FORECAST_MODEL_PATH = os.getenv("FORECAST_MODEL_PATH", "./ml_models/forecast_model.joblib")
_forecast_model = None


def _load_forecast_model():
    global _forecast_model
    if _forecast_model is not None:
        return _forecast_model
    if os.path.exists(FORECAST_MODEL_PATH):
        try:
            import joblib
            _forecast_model = joblib.load(FORECAST_MODEL_PATH)
            return _forecast_model
        except Exception:
            return None
    return None


def _predict_risk_score(cluster_freq: int, elevation_m: float, hour: int, rainfall_mm: float) -> float:
    model = _load_forecast_model()
    if model is not None:
        try:
            prob = float(model.predict_proba([[cluster_freq, elevation_m, hour, rainfall_mm]])[0][1])
            return max(0.0, min(1.0, prob))
        except Exception:
            pass
    # Deterministic spatiotemporal risk formula fallback
    base = 1.0 - math.exp(-0.28 * cluster_freq)
    elev_factor = max(0.0, min(0.35, (60.0 - elevation_m) / 100.0))
    rain_factor = min(0.45, rainfall_mm / 35.0)
    diurnal = 0.1 if (6 <= hour <= 10 or 16 <= hour <= 21) else 0.0
    return max(0.05, min(0.98, round(0.12 + base * 0.45 + elev_factor + rain_factor + diurnal, 3)))


@router.get("/predictions/future", summary="Future risk forecast for a location")
async def future_predictions(
    session: SessionDep,
    lat: float = Query(...),
    lon: float = Query(...),
    horizon_hours: int = Query(3, ge=1, le=24),
    radius_m: float = Query(1500.0, ge=100, le=10000),
    rainfall_mm: float = Query(14.0, ge=0.0, le=200.0),
):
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
    risk = _predict_risk_score(count, avg_elev, hour, rainfall_mm)

    return {
        "lat": lat,
        "lon": lon,
        "horizon_hours": horizon_hours,
        "radius_m": radius_m,
        "rainfall_mm": rainfall_mm,
        "avg_elevation_m": round(avg_elev, 1),
        "future_risk_probability": round(risk, 3),
        "cluster_count": count,
        "basis": "forecast_joblib" if _load_forecast_model() else "spatiotemporal_risk_model",
    }


@router.get("/predictions/heatmap", summary="Spatial grid / road-segment future risk GeoJSON")
async def future_heatmap(
    session: SessionDep,
    lat: float = Query(...),
    lon: float = Query(...),
    horizon_hours: int = Query(3, ge=1, le=24),
    radius_m: float = Query(2000.0, ge=200, le=15000),
    rainfall_mm: float = Query(16.0, ge=0.0, le=200.0),
):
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
    ).where(HazardCluster.status.in_(["PROVISIONAL", "TRUSTED"])).group_by(HazardCluster.edge_id)
    cluster_counts = {r.edge_id: r.cnt for r in (await session.execute(cluster_stmt)).all()}

    hour = (datetime.now(timezone.utc).hour + horizon_hours) % 24
    features = []
    if edge_rows:
        for r in edge_rows:
            freq = cluster_counts.get(r.id, 0)
            elev = float(r.elevation_m or 45.0)
            risk = _predict_risk_score(freq, elev, hour, rainfall_mm)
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
        for dy in (-0.004, -0.002, 0.0, 0.002, 0.004):
            for dx in (-0.004, -0.002, 0.0, 0.002, 0.004):
                dist_factor = 1 if (abs(dx) < 0.003 and abs(dy) < 0.003) else 0
                risk = _predict_risk_score(dist_factor, 38.0 if dist_factor else 52.0, hour, rainfall_mm)
                features.append(
                    {
                        "type": "Feature",
                        "properties": {"risk": round(risk, 3)},
                        "geometry": {"type": "Point", "coordinates": [lon + dx, lat + dy]},
                    }
                )

    return {"type": "FeatureCollection", "features": features}
