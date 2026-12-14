"""Shared batched future-risk inference for forecasts and route selection."""

import math
import os
from datetime import datetime, timezone

import httpx

FORECAST_MODEL_PATH = os.getenv("FORECAST_MODEL_PATH", "./ml_models/forecast_model.joblib")
_forecast_model = None
_forecast_model_mtime = None
_weather_cache: dict[tuple[float, float, int], tuple[float, datetime]] = {}


def load_forecast_model():
    global _forecast_model, _forecast_model_mtime
    if not os.path.exists(FORECAST_MODEL_PATH):
        _forecast_model = None
        _forecast_model_mtime = None
        return None
    model_mtime = os.path.getmtime(FORECAST_MODEL_PATH)
    if _forecast_model is not None and model_mtime == _forecast_model_mtime:
        return _forecast_model
    try:
        import joblib
        _forecast_model = joblib.load(FORECAST_MODEL_PATH)
        _forecast_model_mtime = model_mtime
    except Exception:
        return None
    return _forecast_model


def _fallback_risk_score(cluster_freq: float, elevation_m: float, hour: int, rainfall_mm: float) -> float:
    base = 1.0 - math.exp(-0.28 * cluster_freq)
    elev_factor = max(0.0, min(0.35, (60.0 - elevation_m) / 100.0))
    rain_factor = min(0.45, rainfall_mm / 35.0)
    diurnal = 0.1 if (6 <= hour <= 10 or 16 <= hour <= 21) else 0.0
    return max(0.05, min(0.98, round(0.12 + base * 0.45 + elev_factor + rain_factor + diurnal, 3)))


def predict_risk_scores(rows: list[tuple[float, float, int, float]]) -> list[float]:
    """Rows are (cluster frequency, elevation m, forecast hour, rainfall mm)."""
    if not rows:
        return []
    model = load_forecast_model()
    if model is not None:
        try:
            import numpy as np
            matrix = np.asarray([
                (freq, elev, math.sin(2 * math.pi * hour / 24),
                 math.cos(2 * math.pi * hour / 24), rain)
                for freq, elev, hour, rain in rows
            ], dtype=float)
            probabilities = model.predict_proba(matrix)
            return [max(0.0, min(1.0, float(row[1]))) for row in probabilities]
        except Exception:
            pass
    return [_fallback_risk_score(*row) for row in rows]


def predict_risk_score(cluster_freq: float, elevation_m: float, hour: int, rainfall_mm: float) -> float:
    return predict_risk_scores([(cluster_freq, elevation_m, hour, rainfall_mm)])[0]


async def forecast_rainfall_mm(
    lat: float, lon: float, horizon_hours: int, fallback_mm: float
) -> tuple[float, str]:
    """Get cached hourly forecast precipitation; return a labeled fallback on errors."""
    key = (round(lat, 2), round(lon, 2), horizon_hours)
    now = datetime.now(timezone.utc)
    cached = _weather_cache.get(key)
    if cached and (now - cached[1]).total_seconds() < 900:
        return cached[0], "open_meteo_cached"
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            response = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "hourly": "precipitation",
                    "forecast_days": 2,
                    "timezone": "UTC",
                },
            )
            response.raise_for_status()
            hourly = response.json()["hourly"]
        times = hourly["time"]
        values = hourly["precipitation"]
        current_hour = now.replace(minute=0, second=0, microsecond=0)
        target = [current_hour.timestamp() + 3600 * offset for offset in range(1, horizon_hours + 1)]
        total = 0.0
        for stamp, amount in zip(times, values):
            try:
                stamp_epoch = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).timestamp()
            except (TypeError, ValueError):
                continue
            if stamp_epoch in target and amount is not None:
                total += max(0.0, float(amount))
        _weather_cache[key] = (total, now)
        return round(total, 1), "open_meteo"
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return fallback_mm, "fallback_default"
