# Master Build Prompt: 3-D Crowdsourced Waterlogging & Obstacle-Aware Navigation Map

> Copy and use this prompt document with an AI coding agent or engineering team to build the complete system end-to-end.

---

## Role & Objective

Act as a Principal Full-Stack Geospatial & Machine Learning Engineer. Build a production-ready **3-D interactive Google Maps clone** featuring **crowdsourced road obstacle & waterlogging reporting, real-time nearby hazard alerts, evidence-verified trust scoring, dynamic flood/obstacle-aware shortest-path rerouting, and an end-to-end computer vision + predictive ML training pipeline**.

The system converts scattered citizen reports and photos into verified, road-level live status and safe navigation routes—specifically designed to handle fast-moving hazards like monsoon waterlogging (e.g., ankle-deep, knee-deep, impassable roads) as well as general road obstacles (fallen trees, landslides, roadblocks).

---

## Core Architecture (6-Stage Closed Loop)

Design and implement the system around a six-stage verifiable pipeline where every stage logs auditable evidence to the database:

1. **Capture (Mobile-First 3D Web PWA):** One-tap camera capture, GPS coordinates, and device timestamp; supports weak networks and offline report queuing (IndexedDB + Background Sync).
2. **Ingest (API & Privacy Layer):** Pseudonymous authentication, per-device/per-area rate limiting, image upload, automated face & license-plate blurring before storage, and raw report persistence.
3. **Verify (Computer Vision + Metadata Checks):** Pre-checks (blur/tiny/screenshot rejection + perceptual hash `pHash` duplicate-image blocking), trained CNN obstacle/flood classifier inference, and EXIF GPS/timestamp consistency checks.
4. **Cluster (Spatial-Temporal Deduplication):** PostGIS `ST_ClusterDBSCAN` merges reports within **~50 meters** and **30 minutes** into a unified `hazard_clusters` entity with growing support count.
5. **Score (Trust Engine + Time Decay):** Combines image confidence, geo-time consistency, cluster support, and peer confirmations with exponential time decay to classify hazards as `UNVERIFIED`, `PROVISIONAL`, `TRUSTED`, or `RESOLVED`.
6. **Route & Alert (3D Map + Dynamic Graph Engine):** Updates OpenStreetMap road edge weights near active hazards, pushes real-time WebSocket alerts to nearby commuters, and dynamically recalculates and redirects routes around trusted hazards.

---

## Tech Stack Requirements

- **Frontend (3D Interactive Maps Clone + PWA):**
  - React + TypeScript + Vite + Tailwind CSS + PWA manifest/service worker.
  - **MapLibre GL JS** configured for full 3D interaction:
    - 3D perspective (`pitch`, `bearing`, smooth `flyTo` / `easeTo` camera controls, tilt/rotate gestures, compass & 2D/3D toggle).
    - 3D extruded buildings (`fill-extrusion` layer) and 3D terrain elevation (DEM hillshade/terrain source).
    - OpenStreetMap vector/raster basemap tiles with day/night/monsoon-dark theme support.
    - Nominatim / Photon geocoding search bar (search places, click map to drop pins, reverse geocode road names).
    - Custom 3D-styled interactive markers & pulsing radial hazard zones color-coded by status (`grey` = Unverified, `amber` = Provisional, `red` = Trusted, `purple/dashed` = Predicted Future Risk).
- **Backend API & Real-Time Engine:**
  - Python **FastAPI** (REST + WebSockets for live nearby obstacle alerts and active-route hazard push notifications).
- **Database & Spatial Routing:**
  - **PostgreSQL + PostGIS** (spatial indexing, `ST_Snap` / nearest road edge matching, `ST_DWithin` nearby hazard queries, `ST_ClusterDBSCAN` clustering).
  - **pgRouting** (or NetworkX/OSMnx/OSRM custom weighted graph engine) loaded with an OpenStreetMap road network extract supporting `Dijkstra` / `A*` dynamic edge-cost queries.
- **Machine Learning & Model Training:**
  - **PyTorch** (transfer learning with `MobileNetV2` or `EfficientNet-B0`) exported to **ONNX** (`onnxruntime`) for fast production inference.
  - **OpenCV / Pillow / ImageHash** for pre-checks, blur detection, perceptual hashing, and privacy-preserving face/plate blurring.
  - **Scikit-learn / XGBoost** for trust-weight calibration (logistic regression) and spatiotemporal future flood-risk prediction.

---

## Detailed Feature Specifications

### 1. 3-D Interactive Google Maps Clone UI
- **Search & Place Discovery:** Top floating search bar with autocomplete for origin and destination, "Use My GPS" button, and click-on-map pin selection.
- **3D Navigation Viewport:**
  - Interactive pan, zoom, rotate, and 3D pitch (up to 60–75°).
  - Animated 3D route polylines comparing **Fastest Route** vs. **Safest Route** (with distance, ETA, and cumulative hazard risk badge).
  - Turn-by-turn instruction drawer + simulated GPS "Drive / Navigate Mode" that follows the user along the route in 3D chase-camera view and demonstrates live automatic rerouting when a hazard appears ahead.
- **Obstacles Nearby HUD:**
  - Floating "Nearby Hazards" panel & radius filter (e.g., 1 km / 3 km / 5 km) powered by PostGIS `ST_DWithin`.
  - Clicking any nearby obstacle smoothly flies the 3D camera to that road segment, opens a hazard card showing photo evidence (blurred for privacy), reported depth/type, trust score breakdown, freshness timer, and **"Confirm Hazard"** / **"Road is Clear"** peer verification buttons.

### 2. Crowdsourced Reporting & Real-Time Alerting
- **Report Flow:**
  - User taps "Report Obstacle" -> clicks the affected road on the 3D map (or uses current GPS), which snaps to the nearest OSM `road_edge`.
  - Selects category: `Waterlogging` (with depth selector: `Wet` [0.3], `Ankle-deep` [0.5], `Knee-deep` [0.8], `Impassable` [1.0]) or `Road Obstacle` (`Fallen Tree`, `Landslide`, `Roadblock`, `Severe Pothole`).
  - Captures live camera photo or attaches an image; shows explicit DPDP-compliant privacy consent notice before first submission.
  - Supports offline queueing in the PWA when connectivity drops, auto-syncing when online.
- **Real-Time Alerts & Auto-Rerouting:**
  - Whenever a cluster reaches `PROVISIONAL` or `TRUSTED` status, the backend broadcasts a WebSocket event to subscribed clients within the bounding box / radius.
  - If an active navigator's current route passes through or near the newly reported edge, display a high-priority alert banner (*"Knee-deep waterlogging reported 450m ahead on your route — Redirecting to safest path"*) and automatically recalculate and animate the updated shortest safe path.

### 3. Evidence Verification, Trust Engine & Lifecycle
Implement the exact multi-signal trust model so the vision classifier acts as a confidence signal rather than a single point of failure:

- **Trust Score Formula:**
  $$T = 0.35\,I + 0.25\,G + 0.20\,D + 0.20\,P$$
  Where:
  - $I \in [0, 1]$: Calibrated CNN image confidence probability (for waterlogging/obstacle presence).
  - $G \in [0, 1]$: Geo-time consistency (EXIF photo GPS vs. device GPS distance, proximity to a valid road edge, and photo captured within the last 10 minutes).
  - $D \in [0, 1]$: Duplicate-cluster support (monotonically increases as distinct nearby reports merge via `ST_ClusterDBSCAN`).
  - $P \in [0, 1]$: Peer confirmations ("Confirm" vs. "Road is Clear"), weighted by reporter reputation score.
- **Freshness / Exponential Time Decay:**
  $$T(t) = T_0 \times e^{-k \cdot \Delta t}$$
  Water recedes and obstacles get cleared—trust decays over time unless renewed by fresh reports or confirmations.
- **Hazard Lifecycle States:**
  - `SUBMITTED`: Report received; vision, EXIF, and perceptual hash checks run within seconds.
  - `UNVERIFIED` ($T < 0.40$): Shown in **grey** on the map; **0 effect on routing**.
  - `PROVISIONAL` ($0.40 \le T < 0.69$): Shown in **amber**; applies a **moderate route cost penalty**.
  - `TRUSTED` ($T \ge 0.70$): Shown in **red**; applies a **strong route cost penalty** so routing avoids it.
  - `RESOLVED`: Automatically transitions after ~2 hours with no fresh evidence, or when sufficient `"Road is Clear"` confirmations accumulate. Borderline/flagged reports route to a Moderator Queue endpoint.

### 4. Dynamic Flood- & Obstacle-Aware Shortest-Path Routing
- **Dynamic Edge Cost Formula:**
  $$\text{edge\_cost} = \text{length\_m} \times (1 + A \times \text{severity} \times \text{trust} \times \text{freshness})$$
  - Severity mapping: `wet = 0.3`, `ankle = 0.5`, `knee = 0.8`, `impassable = 1.0` (similarly mapped for non-flood obstacles).
  - $A$ is a tunable penalty multiplier (default $A = 5$, optionally adjustable via UI slider or route preference).
- **Routing Guarantees:**
  - Run `Dijkstra` or `A*` on the OSM road graph; only edges intersecting or within buffer distance of active hazards have elevated costs.
  - **Never delete road edges outright:** if every path to the destination is obstructed, still return the least-hazardous route accompanied by an explicit hazard warning banner.
  - Return **two routes** per query:
    1. **Fastest (Baseline):** Shortest distance/time ignoring hazards (for comparison).
    2. **Safest (Obstacle-Aware):** Minimum hazard-weighted cost path with % detour overhead and avoided hazards listed.

### 5. Machine Learning & Model Training Pipeline
Implement a dedicated `ml/` directory with reproducible training, evaluation, calibration, and future-prediction scripts—not just a stubbed mock:

#### Part A: Vision Classifier & Depth/Obstacle Training (`ml/vision/`)
- **Dataset & Preprocessing (`dataset.py`):**
  - Support structured training folders (`train/`, `val/`, `test/`) for classes: `flooded`, `wet`, `dry_road`, plus obstacle classes (`fallen_tree`, `roadblock`, `pothole`) and an optional multi-task/secondary severity head (`ankle`, `knee`, `vehicle_deep`).
  - Include a synthetic/sample dataset bootstrap script or instructions for combining public flood-image datasets with local monsoon street images (brown water, rain streaks, night, glare).
  - Apply domain-specific augmentations: random brightness/contrast, motion blur, random crop, and synthetic rain-noise streaks.
- **Model Architecture & Training (`train.py`):**
  - Fine-tune `MobileNetV2` or `EfficientNet-B0` (PyTorch) with transfer learning (freeze early backbone layers, unfreeze top blocks with cosine annealing LR and weighted cross-entropy loss favoring **high recall** so missed floods are minimized).
- **Calibration (`calibrate.py`):**
  - Apply **Temperature Scaling** on the validation set so predicted softmax probabilities are calibrated (e.g., a 0.80 confidence score means ~80% empirical accuracy).
- **Evaluation & Export (`evaluate.py`, `export_onnx.py`):**
  - Output accuracy, precision, recall, F1-score, ECE (Expected Calibration Error), and confusion matrix JSON/plots.
  - Export calibrated model to `model.onnx` (and optional `.tflite`) for low-latency FastAPI inference.
- **Continuous Feedback / Active Retraining (`retrain_pipeline.py`):**
  - Export verified, high-trust crowd-submitted images (where human peer confirmations & trust score $\ge 0.85$ confirm the label, excluding expired/blurred raw images past TTL) into a curated incremental training dataset so the model continuously learns from real local road conditions and improves future predictions.

#### Part B: Future Hazard & Waterlogging Prediction (`ml/forecast/`)
- **Spatiotemporal Risk Predictor (`forecast_train.py`, `forecast_predict.py`):**
  - Train a tabular/time-series classifier (`XGBoost` or `LogisticRegression` via `scikit-learn`) on historical `hazard_clusters` frequency per `road_edge`, road elevation/slope proxies, time-of-day, and rainfall intensity (integrating live/mocked Open-Meteo or IMD/KSDMA rainfall forecast API).
  - Predict **future waterlogging / obstacle probability** ($P_{\text{future}} \in [0, 1]$) for road segments over the next 1–6 hours.
  - Expose a `/api/v1/predictions/future` endpoint and a toggleable **"Future Risk Forecast (+3h)"** heatmap/overlay layer on the 3D map, plus an optional **"Proactive Routing"** toggle that factors predicted future hazards into route planning.

### 6. Abuse Resistance & Privacy by Design
- **Abuse Resistance:**
  - Per-device and per-geographic-cell rate limiting (Redis or in-memory token bucket).
  - Perceptual hash (`pHash`) storage in `reports` to reject re-uploaded identical/cropped images.
  - Live-capture / fresh EXIF validation (flag stale photos or missing/mismatched GPS).
  - Dynamic `users.reputation` score: rises when reports reach `TRUSTED` and drops when rejected by peers/moderators.
- **Privacy by Design (DPDP Act, 2023):**
  - Run OpenCV Haar/DNN face & license-plate detection and Gaussian blur **before** persisting any uploaded image to disk/object storage.
  - Strip identifying EXIF fields after extracting GPS/timestamp checks; store pseudonymous `user_id` only (no phone number/real name required).
  - Scheduled cleanup job: delete raw images after **30 days** (retaining only anonymized hazard records) and coarsen exact coordinates once a hazard is `RESOLVED`.

---

## Database Schema (PostgreSQL + PostGIS)

Implement migrations / SQLAlchemy + GeoAlchemy2 models matching at minimum:
- `users`: `id`, `pseudonym`, `reputation`, `report_count`, `created_at`
- `road_edges`: `id`, `osm_way_id`, `name`, `geom (LineString, 4326)`, `length_m`, `base_cost`, `elevation_m`, `hazard_factor`
- `reports`: `id`, `user_id`, `edge_id`, `geom (Point, 4326)`, `image_url`, `image_phash`, `obstacle_type`, `reported_severity`, `taken_at`, `cnn_prob`, `predicted_depth`, `meta_flags (JSONB)`, `geo_time_score`, `created_at`
- `hazard_clusters`: `id`, `edge_id`, `geom (Point, 4326)`, `obstacle_type`, `support`, `trust`, `severity`, `status`, `confirmations`, `clear_votes`, `updated_at`, `expires_at`
- `hazard_audit_logs`: `id`, `cluster_id`, `stage`, `details (JSONB)`, `created_at` (full auditability from report to route weight)

---

## Project Structure & Deliverables

Organize the repository cleanly:
```text
├── docker-compose.yml          # PostGIS + pgRouting, Redis, FastAPI backend, React frontend
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI app + WebSocket manager
│   │   ├── api/                # /reports, /hazards/nearby, /route, /predictions, /moderator
│   │   ├── services/
│   │   │   ├── privacy.py      # Face/plate blurring, EXIF extraction & stripping
│   │   │   ├── clustering.py   # PostGIS ST_ClusterDBSCAN logic
│   │   │   ├── trust_engine.py # T = 0.35I + 0.25G + 0.20D + 0.20P + exp decay
│   │   │   ├── routing.py      # pgRouting / A* weighted graph + Fastest vs Safest
│   │   │   └── vision.py       # ONNX runtime inference + pHash + blur check
│   │   └── models/             # SQLAlchemy + GeoAlchemy2 schemas
│   └── tests/                  # Pytest unit & integration tests (trust, decay, routing, API)
├── ml/
│   ├── vision/
│   │   ├── dataset.py          # Augmentations (rain, glare, blur, crop) & loaders
│   │   ├── train.py            # MobileNetV2 / EfficientNet-B0 training loop
│   │   ├── calibrate.py        # Temperature scaling calibration
│   │   ├── evaluate.py         # Accuracy, precision, recall, confusion matrix
│   │   ├── export_onnx.py      # Export calibrated PyTorch -> ONNX
│   │   └── retrain_pipeline.py # Incremental retraining from trusted crowd reports
│   └── forecast/
│       ├── forecast_train.py   # Future flood/obstacle risk model training
│       └── forecast_predict.py # Inference using rainfall + historical cluster data
└── frontend/
    ├── src/
    │   ├── components/
    │   │   ├── Map3D.tsx       # MapLibre GL 3D map, 3D buildings, terrain, routes, hazards
    │   │   ├── SearchPanel.tsx # Origin/Destination + Fastest/Safest comparison
    │   │   ├── ReportModal.tsx # Camera/upload, depth picker, privacy consent, offline queue
    │   │   ├── NearbyPanel.tsx # Nearby obstacles HUD + Confirm / Road Clear actions
    │   │   └── ForecastToggle.tsx # Future risk prediction overlay & simulation controls
    │   └── sw.ts               # PWA service worker & offline report queue
    └── package.json
```

---

## Verification & Pilot Simulation Requirements

1. **Seed Script & OSM Loader:** Include a script to import a sample OpenStreetMap road network (e.g., a city/college district extract via Overpass/OSMnx) into `road_edges` and seed historical waterlogging hotspots.
2. **Interactive Demo / Drill Mode:** Include a built-in **"Simulate Monsoon Drill"** control in the UI/API that can inject sample reports with images, watch a cluster progress from `UNVERIFIED` -> `PROVISIONAL` -> `TRUSTED`, trigger a WebSocket alert, and visually redirect an active 3D route in real time.
3. **Automated Tests:**
   - Unit tests verifying the trust formula, exponential decay, `ST_ClusterDBSCAN` merging within 50 m / 30 min, and edge-cost routing (`length * (1 + A * severity * trust * freshness)`), including the fallback warning when no unobstructed detour exists.
   - End-to-end test of the ML training pipeline on a small sample dataset verifying ONNX export, temperature-scaled probability outputs, and future-risk predictions.
4. **Documentation:** Provide a `README.md` with one-command Docker startup, dataset format instructions for training custom local photos, and API docs.
