"""Fetch real historical hourly rainfall (Open-Meteo Archive API) and real road
elevation (Open-Meteo Elevation API) for Kollam (TKMCE) and Kottayam to
build data/observed.csv matching ml/forecast/README.md.

Columns: cluster_freq,elevation,hour,rainfall_mm,label,observed_at
Note: weather & elevation are real observations; ``label`` and ``cluster_freq``
are derived from a deterministic drainage/rainfall rule until field logs from
GeoFlux's ``hazard_clusters`` table are exported.
"""

import csv
import os
from datetime import datetime

import requests

LOCATIONS = [
    # (name, lat, lon, elevation_offset_m, base_freq)
    ("kollam_tkmce_low", 8.9142, 76.6320, -4.0, 2.5),
    ("kollam_junction", 8.8932, 76.6141, -6.0, 3.0),
    ("kollam_high", 8.9210, 76.6450, 12.0, 0.2),
    ("kottayam_kodimatha_low", 9.5831, 76.5210, -5.0, 2.8),
    ("kottayam_baker_jn_low", 9.5916, 76.5222, -4.0, 3.2),
    ("kottayam_kanjikuzhy_high", 9.6030, 76.5350, 15.0, 0.2),
]

START_DATE = "2024-05-01"
END_DATE = "2024-10-31"
OUT_CSV = os.path.join(os.path.dirname(__file__), "..", "data", "observed.csv")


def fetch_elevation(lat: float, lon: float) -> float:
    resp = requests.get(
        "https://api.open-meteo.com/v1/elevation",
        params={"latitude": lat, "longitude": lon},
        timeout=15,
    )
    resp.raise_for_status()
    return float(resp.json()["elevation"][0])


def fetch_hourly_rain(lat: float, lon: float) -> tuple[list[str], list[float]]:
    resp = requests.get(
        "https://archive-api.open-meteo.com/v1/archive",
        params={
            "latitude": lat,
            "longitude": lon,
            "start_date": START_DATE,
            "end_date": END_DATE,
            "hourly": "precipitation",
            "timezone": "UTC",
        },
        timeout=30,
    )
    resp.raise_for_status()
    hourly = resp.json()["hourly"]
    return hourly["time"], [float(v or 0.0) for v in hourly["precipitation"]]


def main() -> None:
    os.makedirs(os.path.dirname(os.path.abspath(OUT_CSV)), exist_ok=True)
    rows: list[dict] = []

    for name, lat, lon, elev_off, base_freq in LOCATIONS:
        base_elev = fetch_elevation(lat, lon)
        elev = max(1.0, round(base_elev + elev_off, 1))
        times, rains = fetch_hourly_rain(lat, lon)
        print(f"Fetched {len(times)} hourly records for {name} (elev={elev} m)")

        # Compute 3-hour rolling rainfall & realistic proxy hazard history
        recent_hazards = 0.0
        for i in range(len(times)):
            ts = times[i]
            rain_1h = rains[i]
            rain_3h = sum(rains[max(0, i - 2) : i + 1])
            hour = int(ts[11:13])

            # Physical waterlogging proxy rule for initial training
            # Low-lying spots (< 25 m or negative offset) flood under lower rain thresholds
            is_low_lying = elev_off < 0
            threshold_mm = 2.5 if is_low_lying else 12.0
            label = 1 if (rain_3h >= threshold_mm or (rain_1h >= 1.5 and recent_hazards >= 1.5)) else 0

            # Sample every 3 hours to keep dataset compact and reduce autocorrelation
            if i % 3 == 0:
                rows.append(
                    {
                        "cluster_freq": round(recent_hazards, 2),
                        "elevation": elev,
                        "hour": hour,
                        "rainfall_mm": round(rain_3h, 2),
                        "label": label,
                        "observed_at": ts,
                    }
                )

            # Decay recent hazard memory over time
            recent_hazards = min(10.0, recent_hazards * 0.75 + (base_freq if label == 1 else 0.0))

    rows.sort(key=lambda r: r["observed_at"])
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["cluster_freq", "elevation", "hour", "rainfall_mm", "label", "observed_at"],
        )
        writer.writeheader()
        writer.writerows(rows)

    pos = sum(r["label"] for r in rows)
    print(f"Wrote {len(rows)} rows to {OUT_CSV} (positive={pos}, {pos/max(1,len(rows))*100:.1f}%)")


if __name__ == "__main__":
    main()
