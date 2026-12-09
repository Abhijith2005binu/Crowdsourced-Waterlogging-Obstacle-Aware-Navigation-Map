# SRP — 3-D Crowdsourced Waterlogging & Obstacle-Aware Navigation Map

Production-ready scaffold built from [`BUILD_PROMPT.md`](BUILD_PROMPT.md): a six-stage closed-loop system
(capture → ingest → verify → cluster → score → route/alert) that turns citizen reports and photos into
verified, road-level live status and safe navigation routes.

## Architecture

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│   Capture   │────▶│   Ingest     │────▶│    Verify       │
│  (PWA)      │     │  (FastAPI)   │     │  (CV + ONNX)    │
└─────────────┘     └──────────────┘     └─────────────────┘
       ▲                                       │
       │                                       ▼
┌─────────────┘     ┌──────────────┐     ┌─────────────────┐
│ Route & Alert     │   Cluster    │────▶│     Score       │
│  (3D Map + WS)    │ (PostGIS)    │     │  (Trust Engine) │
└───────────────────┴──────────────┘     └─────────────────┘
```

## Tech Stack

| Layer | Tech |
|-------|------|
| Frontend | React + TypeScript + Vite + Tailwind + PWA |
| 3D Maps | MapLibre GL JS (3D buildings, DEM terrain, hazard layers) |
| Backend | FastAPI + WebSockets |
| Database | PostgreSQL + PostGIS + pgRouting |
| Cache / Rate limit | Redis |
| ML (Vision) | PyTorch (MobileNetV2 / EfficientNet-B0) → ONNX |
| ML (Forecast) | XGBoost / LogisticRegression (scikit-learn) |
| Image | OpenCV, Pillow, ImageHash (pHash, blur, face/plate blur) |

## Quick Start (Docker)

```bash
# 1. Clone / enter the project
cd C:\Users\abhij\OneDrive\CODE_PLAYGROUND\SRP

# 2. Copy environment defaults
cp .env.example .env   # (optional; defaults are set in docker-compose)

# 3. Bring up the full stack
docker compose up --build

# Services:
#   Frontend  : http://localhost:5173
#   Backend API: http://localhost:8000
#   API docs  : http://localhost:8000/docs
#   PostGIS   : localhost:5432
#   Redis     : localhost:6379
```

One-command startup: `docker compose up --build`

## Project Structure

```
├── docker-compose.yml          # PostGIS + pgRouting, Redis, FastAPI, React
├── BUILD_PROMPT.md             # Full system specification
├── README.md                   # this file
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py             # FastAPI app + WebSocket alert manager
│   │   ├── api/                # route modules
│   │   ├── services/
│   │   │   ├── privacy.py      # face/plate blurring, EXIF extract & strip
│   │   │   ├── clustering.py   # ST_ClusterDBSCAN-style merging (50 m / 30 min)
│   │   │   ├── trust_engine.py # T = 0.35I + 0.25G + 0.20D + 0.20P + decay
│   │   │   ├── routing.py      # Dijkstra weighted graph (fastest vs safest)
│   │   │   └── vision.py       # ONNX inference + pHash + blur check
│   │   └── models/             # SQLAlchemy + GeoAlchemy2 schemas
│   └── tests/                  # Pytest unit & integration tests
├── ml/
│   ├── vision/
│   │   ├── dataset.py          # augmentations (rain, glare, blur, crop) & loaders
│   │   ├── train.py            # MobileNetV2 / EfficientNet-B0 training
│   │   ├── calibrate.py        # temperature scaling
│   │   ├── evaluate.py         # metrics + confusion matrix
│   │   ├── export_onnx.py      # PyTorch → ONNX
│   │   └── retrain_pipeline.py # incremental retraining from trusted reports
│   └── forecast/
│       ├── forecast_train.py   # future risk model training
│       └── forecast_predict.py # future-risk inference
└── frontend/
    ├── Dockerfile
    ├── package.json
    ├── src/
    │   ├── components/
    │   │   ├── Map3D.tsx       # MapLibre GL 3D map + hazards + routes
    │   │   ├── SearchPanel.tsx # origin/destination + fastest vs safest
    │   │   ├── ReportModal.tsx # camera/upload, depth picker, privacy consent
    │   │   ├── NearbyPanel.tsx # nearby hazards HUD + confirm/clear votes
    │   │   └── ForecastToggle.tsx # future-risk overlay & proactive routing
    │   ├── sw.ts               # PWA service worker + offline queue
    │   └── App.tsx
    └── public/manifest.json
```

## Database Schema

Implemented via SQLAlchemy + GeoAlchemy2 (`backend/app/models/schemas.py`):

- `users` — id, pseudonym, reputation, report_count, created_at
- `road_edges` — id, osm_way_id, name, geom (LineString 4326), length_m, base_cost, elevation_m, hazard_factor
- `reports` — id, user_id, edge_id, geom (Point 4326), image_url, image_phash, obstacle_type, reported_severity, taken_at, cnn_prob, predicted_depth, meta_flags, geo_time_score, created_at
- `hazard_clusters` — id, edge_id, geom, obstacle_type, support, trust, severity, status, confirmations, clear_votes, updated_at, expires_at
- `hazard_audit_logs` — id, cluster_id, stage, details (JSONB), created_at

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Health check |
| POST | `/api/v1/reports` | Submit a crowdsourced report (ingest + verify) |
| GET | `/api/v1/hazards/nearby?lat&lon&radius_m` | Nearby hazards (PostGIS ST_DWithin) |
| POST | `/api/v1/route?origin_lat&origin_lon&dest_lat&dest_lon&penalty_multiplier` | Fastest vs safest routing |
| GET | `/api/v1/predictions/future?lat&lon&horizon_hours` | Future risk forecast |
| GET | `/api/v1/moderator/queue` | Borderline/flagged reports for moderation |
| WS | `/api/v1/alerts?client_id=&bbox=` | Live nearby hazard alerts |

Interactive docs: `http://localhost:8000/docs` (Swagger UI)

## Trust Model (Stage 5)

```
T = 0.35·I + 0.25·G + 0.20·D + 0.20·P
T(t) = T₀ · e^(−k·Δt)     (exponential time decay)
```

- `I` = calibrated CNN image confidence
- `G` = geo-time consistency (EXIF GPS vs device GPS, road-edge proximity, freshness)
- `D` = duplicate-cluster support (ST_ClusterDBSCAN)
- `P` = peer confirmations weighted by reporter reputation

Lifecycle: `SUBMITTED → UNVERIFIED (T<0.40) → PROVISIONAL (0.40≤T<0.70) → TRUSTED (T≥0.70) → RESOLVED`

## Routing (Stage 6)

```
edge_cost = length_m × (1 + A × severity × trust × freshness)   (A = 5 default)
```

Returns **two routes** per query: Fastest (baseline) and Safest (hazard-weighted),
with % detour overhead and avoided-hazards listed. Never deletes road edges — if
every path is obstructed, returns the least-hazardous route with a warning banner.

## ML Training Pipeline

Run from the `ml/` directory:

```bash
# Vision: bootstrap sample data, train, calibrate, evaluate, export ONNX
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cd vision
python train.py --data-root ./data --bootstrap --epochs 5 --save-path model.pth
python calibrate.py --model-path model.pth --data-root ./data --out-path calibrated_model.pth
python evaluate.py --model-path calibrated_model.pth --data-root ./data --calibrated --out-dir ./eval_output
python export_onnx.py --model-path calibrated_model.pth --calibrated --out-path model.onnx

# Forecast: train future-risk model
cd ../forecast
python forecast_train.py --out-path forecast_model.joblib
python forecast_predict.py --cluster-freq 2 --elevation 45 --hour 14 --rainfall-mm 12
```

Dataset folder format (structured `train/`, `val/`, `test/`):

```
data/
  train/flooded/*.jpg
  train/wet/*.jpg
  train/dry_road/*.jpg
  train/fallen_tree/*.jpg
  train/roadblock/*.jpg
  train/pothole/*.jpg
  val/...   test/...
```

Severity can be encoded in filename suffix (`_ankle`, `_knee`, `_vehicle_deep`) for the optional multi-task head.

## Testing

```bash
cd backend
pip install -r requirements.txt
pytest tests/ -v
```

Tests cover: trust formula, lifecycle thresholds, exponential decay, severity mapping, edge-cost formula.

## Privacy (DPDP Act, 2023)

- OpenCV Haar/DNN face & license-plate detection + Gaussian blur **before** persisting images
- EXIF identifying fields stripped after GPS/timestamp extraction
- Pseudonymous `user_id` only (no phone/real name)
- Raw images deleted after 30 days; exact coordinates coarsened once `RESOLVED`

## Simulation / Drill Mode

A "Simulate Drill" control injects sample reports and drives a cluster through
`UNVERIFIED → PROVISIONAL → TRUSTED`, broadcasts a WebSocket alert, and
redirects an active 3D route in real time (frontend control wired to `/api/v1/reports` + WS alerts).

## License

MIT — build on it, extend it, deploy it for your city's monsoon resilience.
