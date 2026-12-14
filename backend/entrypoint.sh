#!/usr/bin/env bash
set -euo pipefail

echo "[entrypoint] Waiting for PostGIS..."
for i in $(seq 1 60); do
  if pg_isready -h "${POSTGRES_HOST:-postgis}" -p "${POSTGRES_PORT:-5432}" -U "${POSTGRES_USER:-srp}" >/dev/null 2>&1; then
    echo "[entrypoint] PostGIS ready."
    break
  fi
  echo "[entrypoint] PostGIS not ready, retrying ($i/60)..."
  sleep 2
done

echo "[entrypoint] Running Alembic migrations..."
alembic upgrade head

if [ "${SEED_OSM:-false}" = "true" ]; then
  if [ -n "${OSM_PLACE:-}" ]; then
    echo "[entrypoint] Importing OpenStreetMap roads..."
    python seed_osm.py --place "${OSM_PLACE}" --dist-m "${SEED_DIST_M:-1200}"
  elif [ "${SEED_SYNTHETIC:-false}" = "true" ]; then
    echo "[entrypoint] Seeding demo-only synthetic road network..."
    python seed_osm.py --synthetic --dist-m "${SEED_DIST_M:-800}"
  else
    echo "[entrypoint] Road seeding disabled: set OSM_PLACE or SEED_SYNTHETIC=true to seed explicitly."
  fi
fi

echo "[entrypoint] Starting FastAPI..."
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers "${WORKERS:-4}"
