# GeoFlux — System Documentation

**GeoFlux** is a monsoon-resilience platform for crowdsourced waterlogging and obstacle reporting with flood-aware navigation. Built for urban flood management, it follows a six-stage pipeline: **Capture → Ingest → Verify → Cluster → Score → Route**, plus live WebSocket alerts and DPDP Act 2023-compliant privacy.

---

## 1. Project Overview

GeoFlux enables citizens to report road hazards (waterlogging, fallen trees, potholes, roadblocks) with photo evidence. Reports are verified by computer vision, clustered by location and time, scored by a trust engine, and surfaced on a 3D map so drivers can choose the **safest** route around active hazards instead of just the fastest one.

**Target users:** Citizens (report + navigate), City operators / moderators (review queue), Emergency planners (forecast heatmaps).

---

## 2. Architecture

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│  Capture    │────▶│   Ingest     │────▶│    Verify       │
│  (PWA)      │     │  (FastAPI)   │     │  (CV + ONNX)    │
└─────────────┘     └──────────────┘     └─────────────────┘
        ▲                                       │
        │                                       ▼
┌─────────────┘     ┌──────────────┐     ┌─────────────────┐
│ Route & Alert     │   Cluster    │────▶│     Score       │
│  (3D Map + WS)    │ (PostGIS)    │     │  (Trust Engine) │
└───────────────────┴──────────────┘     └─────────────────┘
```

### Infrastructure (Docker Compose — `docker-compose.yml`)

| Service | Image | Port | Role |
|---------|-------|------|------|
| `postgis` | `postgis/postgis:15-3.3` | 5432 | Spatial database (PostgreSQL + PostGIS + pgRouting) |
| `redis` | `redis:7-alpine` | 6379 | Cache, rate-limit token buckets, JWT revocation |
| `backend` | FastAPI (Python 3.11-slim) | 8000 | API, ML vision, trust engine, routing |
| `frontend` | React + Vite + nginx | 80 | 3D MapLibre GL JS UI |

**Data flow:**
1. User submits a report via the React frontend.
2. FastAPI ingests the report, blurs private regions, strips EXIF, runs ONNX vision.
3. The report is clustered with nearby reports of the same type within 30 minutes.
4. A trust score is computed (image + geo/time + duplicates + peer votes).
5. Hazard clusters appear on the 3D map color-coded by trust/status.
6. Dijkstra routing returns **Fastest** vs **Safest** paths; safest avoids high-trust hazards.
7. WebSocket pushes live hazard alerts to connected clients.

### Production Stack (`docker-compose.prod.yml`)

Adds **nginx** (SSL termination, port 80→443 redirect, security headers), **Prometheus** (metrics scraping), and **Grafana** (dashboards), each with resource limits and restart policies.

---

## 3. Technology Stack

| Layer | Technology |
|-------|-----------|
| Frontend | React + TypeScript + Vite + Tailwind CSS + PWA (service worker) |
| 3D Maps | MapLibre GL JS (3D buildings, DEM terrain hillshade, route polylines) |
| Backend | FastAPI + WebSockets + SQLAlchemy (async) + GeoAlchemy2 |
| Database | PostgreSQL + PostGIS + pgRouting |
| Cache | Redis (rate limiting, sessions, JWT revocation) |
| ML Vision | PyTorch → ONNX (MobileNetV2 / EfficientNet-B0) with heuristic fallback |
| Image Processing | OpenCV, Pillow, ImageHash (pHash), cv2 Haar cascades |
| Authentication | python-jose, passlib (bcrypt) — JWT access + refresh tokens |
| Container | Docker + Docker Compose |
| Monitoring | Prometheus + Grafana + structured JSON logging |

---

## 4. Data Model (PostGIS / SQLAlchemy)

Six core tables defined in `backend/app/models/schemas.py`:

### `users`
Pseudonymous accounts. Columns: `id`, `pseudonym` (unique), `email` (unique), `password_hash` (bcrypt), `role` (`user`\|`moderator`), `is_active`, `consent` (DPDP), `consent_at`, `google_sub`, `auth_provider`, `reputation`, `report_count`, `created_at`.

### `road_edges`
OSM road segments. Columns: `id`, `osm_way_id` (unique), `name`, `geom` (`LINESTRING` SRID 4326), `length_m`, `base_cost`, `elevation_m`, `hazard_factor`.

### `reports`
Individual crowdsourced submissions. Columns: `id`, `user_id` (FK), `edge_id` (FK), `geom` (`POINT` 4326), `image_url`, `image_phash`, `obstacle_type`, `reported_severity`, `taken_at`, `cnn_prob`, `predicted_depth`, `meta_flags` (JSONB — privacy flags), `geo_time_score`, `created_at`.

### `hazard_clusters`
Merged hazard entities. Columns: `id`, `edge_id` (FK), `geom` (`POINT` 4326), `obstacle_type`, `support` (merged report count), `trust` (0–1), `severity`, `status` (`SUBMITTED`\|`UNVERIFIED`\|`PROVISIONAL`\|`TRUSTED`\|`RESOLVED`), `confirmations`, `clear_votes`, `updated_at`, `expires_at`.

### `hazard_audit_logs`
Immutable audit trail. Columns: `id`, `cluster_id` (FK), `stage` (ingest/verify/cluster/score/route/moderator), `details` (JSONB), `created_at`.

### `refresh_tokens`
JWT refresh-token store. Columns: `id`, `user_id` (FK), `jti` (unique), `revoked`, `expires_at`, `created_at`.

---

## 5. The Six-Stage Pipeline

### Stage 1 — Capture (PWA + camera/upload)

**Frontend:** `frontend/src/components/ReportModal.tsx`, `frontend/src/lib/offlineQueue.ts`, `frontend/src/sw.ts`

- User taps **"+ Report Obstacle"** or picks a point on the 3D map.
- Modal pre-fills GPS (browser geolocation or map click).
- User selects **category** (Waterlogging / Road Obstacle), **severity** (wet / ankle-deep / knee-deep / impassable, or obstacle class), optionally attaches a photo (gallery or camera), and must check a **DPDP consent** checkbox.
- **Offline-first:** If offline, the report (including the image Blob) is persisted to **IndexedDB** via `offlineQueue.ts`. A banner shows the queued count. On reconnect (`window.online` + service-worker `FLUSH_OFFLINE_REPORTS`), reports auto-sync to the backend.

### Stage 2 — Ingest (FastAPI + privacy blur + EXIF strip)

**Backend:** `backend/app/api/reports.py`, `backend/app/services/privacy.py`

1. **Validation:** Lat/lon bounds checked; image MIME must be jpeg/png/webp; max 8 MB.
2. **Rate limiting:** Two Redis token buckets — per device (0.1 req/s, burst 10) and per geographic cell (round lat/lon to 2 decimals; 0.5 req/s, burst 30).
3. **Privacy pipeline (DPDP Act 2023):**
   - **EXIF extraction:** GPS coordinates and `DateTimeOriginal` are read *before* modification.
   - **Face & license-plate blurring:** OpenCV Haar cascades detect regions; Gaussian blur (51×51) applied **before** persistence.
   - **EXIF stripping:** A clean copy is saved with all EXIF removed; only extracted GPS/timestamp metadata is retained in `meta_flags`.
   - **Retention:** `cleanup_expired_images()` deletes uploads older than 30 days.
4. **Anonymous fallback:** If no auth token and `ALLOW_ANONYMOUS_REPORTS=true`, a pseudonymous `User` row is auto-created so reports still flow.

### Stage 3 — Verify (ONNX vision + pHash + blur check)

**Backend:** `backend/app/services/vision.py`

For every report with an image:

| Check | Logic | Rejects if |
|-------|-------|------------|
| Tiny/screenshot | Size < 256 px or aspect ratio > 3:1 | `tiny_or_screenshot` |
| Blur | Laplacian variance focus measure < 35.0 | `blurry` |
| Duplicate | pHash vs last 24 h of reports (Hamming ≤ 5) | `duplicate_image` |

**ONNX classification:** If `model.onnx` exists, inference via ONNX Runtime (224×224, ImageNet-normalized). Classes: `flooded`, `wet`, `dry_road`, `fallen_tree`, `roadblock`, `pothole`. Hazard probability = 1 − P(`dry_road`); depth estimated from class.  
**Fallback:** If no ONNX model, a color-based HSV saturation heuristic estimates flood probability.

**Outputs:** `cnn_prob`, `predicted_depth`, `phash`, `label`, and rejection flags.

### Stage 4 — Cluster (PostGIS + temporal window)

**Backend:** `backend/app/services/clustering.py`

A report is merged into a `HazardCluster`, not stored as a standalone pin:

- **Spatial:** Search clusters of the same `obstacle_type` within **50 meters** (haversine).
- **Temporal:** Cluster `updated_at` within **30 minutes** of report `taken_at`.
- **Merge:** `support += 1`; severity upgraded to the worst reported; trust recomputed (duplicate-support saturates at 5 reports); `expires_at` bumped to +2 hours.
- **New cluster:** If no match, a fresh `HazardCluster` is created.
- **PostGIS alternative:** `run_postgis_dbscan()` runs native `ST_ClusterDBSCAN` over the last 24 h of reports.

### Stage 5 — Score (Trust Engine + time decay + lifecycle)

**Backend:** `backend/app/services/trust_engine.py`

Trust formula (from BUILD_PROMPT.md Section 3):

```
T = 0.35·I + 0.25·G + 0.20·D + 0.20·P
```

| Weight | Signal | Source |
|--------|--------|--------|
| 35% | Image confidence (`I`) | ONNX `cnn_prob` |
| 25% | Geo-time (`G`) | Recency (≤10 min bonus), EXIF vs device GPS consistency (≤150 m), proximity to OSM edge |
| 20% | Duplicate support (`D`) | Merged report count (saturates at 5) |
| 20% | Peer confirmation (`P`) | Confirm vs clear votes |

**Lifecycle states:**
- `UNVERIFIED` — T < 0.40
- `PROVISIONAL` — 0.40 ≤ T < 0.70
- `TRUSTED` — T ≥ 0.70
- `RESOLVED` — manual vote or auto-expired

**Time decay:** `T(t) = T₀ · e^(−0.15·dt)` — trust drops ~37% every ~6.7 hours without fresh evidence. Clusters auto-resolve after ~2 hours if trust < 0.70.

**Peer voting:** "Confirm Hazard" boosts trust and extends expiry by 2 h; "Road is Clear" reduces trust. ≥3 clear votes or low trust → `RESOLVED`, and coordinates are coarsened to ~110 m (3 decimals) for DPDP privacy.

### Stage 6 — Route (Dijkstra fastest vs safest)

**Backend:** `backend/app/services/routing.py`

Loads all `road_edges`, builds an undirected vertex graph (nodes = snapped segment endpoints), runs Dijkstra twice:

1. **Fastest:** Cost = `length_m × base_cost` (ignores hazards).
2. **Safest:** Cost = `length_m × (1 + A × severity × trust × freshness)`
   - `A` = penalty multiplier (user slider, default 5).
   - `severity` = hazard severity weight (wet 0.3 … impassable 1.0).
   - `trust` = cluster trust (0–1).
   - `freshness` = `e^(−0.2 × age_hours)` — newer hazards weigh more.
   - Optional **proactive** mode adds penalty for low-lying segments (elevation < 45 m) and high `hazard_factor` edges.

**Frontend:** Draws fastest (grey dashed) vs safest (cyan solid) polylines; shows detour overhead %, avoided hazards, turn-by-turn steps. **3D Drive mode** animates a puck along the safest route with bearing-based map orientation.

---

## 6. Alert — WebSocket Live Hazard Alerts

**Backend:** `backend/app/api/alerts.py`, `backend/app/main.py` (`ConnectionManager`)

- Frontend opens WebSocket to `/api/v1/alerts?client_id=...&bbox=...`.
- When a report creates/updates a cluster to `PROVISIONAL`/`TRUSTED`, or a vote changes status, the backend broadcasts a `hazard_alert` JSON to matching clients.
- Frontend updates the hazard list in real time, shows a red alert banner, and **automatically recalculates the safest route** if a new trusted hazard appears on the active route.

---

## 7. Auth — Pseudonymous JWT + OAuth

**Backend:** `backend/app/api/auth.py`, `backend/app/api/deps.py`, `backend/app/services/auth.py`

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/auth/register` | POST | email + pseudonym + password (bcrypt) + DPDP consent → token pair |
| `/auth/login` | POST | email/password verify → token pair |
| `/auth/google` | POST | Google ID token → create/find user → token pair |
| `/auth/refresh` | POST | Rotate refresh token (revoke old, issue new pair) |
| `/auth/logout` | POST | Revoke access + refresh tokens |
| `/auth/me` | GET | Current user profile |

- JWTs carry `sub` (user id), `pseudonym`, `role`, and unique `jti`.
- Revoked JTIs tracked in Redis with TTL.
- Roles: `user` | `moderator`. Moderator endpoints enforce role check.
- By default authentication is required; set `ALLOW_ANONYMOUS_REPORTS=true` to restore anonymous fallback for reports.

---

## 8. Predictions — Future Flood Risk

**Backend:** `backend/app/api/predictions.py`

- `GET /api/v1/predictions/future` — risk probability for a location given horizon hours, radius, and rainfall. Uses a `joblib` forecast model if available, otherwise a deterministic spatiotemporal formula: cluster frequency, elevation (low-lying = higher risk), rainfall, and diurnal factor.
- `GET /api/v1/predictions/heatmap` — spatial GeoJSON risk grid (green → amber → red) over road segments or a synthetic grid around the requested coordinates.

---

## 9. Moderation

**Backend:** `backend/app/api/moderator.py`

- `GET /api/v1/moderator/queue` — borderline clusters (`UNVERIFIED`/`PROVISIONAL` with trust in a range) needing review.
- `POST /api/v1/moderator/{cluster_id}/decide` — approve (→ `TRUSTED`, trust ≥ 0.80) or reject (→ `RESOLVED`, trust 0). Requires moderator role. Writes an audit log entry.

---

## 10. API Reference

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| GET | `/health` | No | Service health |
| GET | `/docs` | No | Swagger UI |
| POST | `/auth/register` | No | Register user |
| POST | `/auth/login` | No | Login |
| POST | `/auth/google` | No | Google OAuth |
| POST | `/auth/refresh` | Yes | Refresh token |
| POST | `/auth/logout` | Yes | Logout |
| GET | `/auth/me` | Yes | Current user |
| POST | `/api/v1/reports` | Yes* | Submit report |
| GET | `/api/v1/hazards/nearby` | No | Nearby hazards (PostGIS ST_DWithin) |
| GET | `/api/v1/hazards/{id}` | No | Hazard detail + evidence + audit log |
| POST | `/api/v1/hazards/{id}/vote` | No | Confirm / clear hazard |
| POST | `/api/v1/route` | No | Fastest vs safest route |
| GET | `/api/v1/predictions/future` | No | Future risk forecast |
| GET | `/api/v1/predictions/heatmap` | No | Spatial risk heatmap |
| WS | `/api/v1/alerts` | No | Live hazard alerts |
| GET | `/api/v1/moderator/queue` | Moderator | Borderline clusters |
| POST | `/api/v1/moderator/{id}/decide` | Moderator | Approve / reject |

*Anonymous allowed if `ALLOW_ANONYMOUS_REPORTS=true`.

---

## 11. Frontend Components

| Component | Purpose |
|-----------|---------|
| `App.tsx` | App shell: WebSocket alerts, offline sync, hazard list, route state, live banner, auto-route recalculation |
| `Map3D.tsx` | MapLibre GL JS 3D map: OSM tiles, DEM hillshade, 3D buildings, hazard circles by status, route polylines, heatmap, drive puck, pick mode |
| `SearchPanel.tsx` | Route planner: origin/dest inputs, geocoding (Nominatim + GPS), penalty slider, fastest/safest comparison, 3D drive toggle, turn steps |
| `ReportModal.tsx` | Report submission: category/severity, photo attach (camera/gallery), coordinates, DPDP consent, offline queue status |
| `NearbyPanel.tsx` | Live hazard list: radius filter, status badges, confirm/clear voting |
| `ForecastToggle.tsx` | Future-risk forecast toggle and heatmap controls |

**Key libraries:** `maplibre-gl`, `lucide-react`, `tailwindcss`, `zustand`-like state via React hooks, IndexedDB (offline queue), service worker (PWA).

---

## 12. Security & Compliance (DPDP Act 2023)

- **Face & license-plate blurring** before image storage (OpenCV).
- **EXIF stripping** after GPS/timestamp extraction.
- **Pseudonymous `user_id`** only — no phone/real name.
- **Raw images deleted after 30 days** (`cleanup_expired_images`).
- **Coordinates coarsened** (~110 m grid) once a hazard is RESOLVED.
- **DPDP consent checkbox** required to submit a report.
- **Rate limiting:** slowapi per-IP + Redis token buckets per device and per geographic cell.
- **Security headers:** CSP, HSTS, X-Content-Type-Options, X-Frame-Options, X-XSS-Protection, Referrer-Policy, Permissions-Policy.
- **CORS** restricted to configured origins (empty by default in production).
- **Trusted hosts** enforced when `ALLOWED_HOSTS` is set.
- **Correlation IDs** (`X-Request-ID`) on every request for traceability.

---

## 13. Observability & Monitoring

**Metrics (`/metrics`):** `srp_http_requests_total`, `srp_http_request_duration_seconds`, `srp_http_requests_active` (Prometheus exposition format). Scraped every 15 s.

**Logging:** Structured JSON with correlation IDs, timestamp, level, logger, message.

**Production stack:** nginx reverse proxy + SSL termination, Prometheus (port 9090), Grafana (port 3000).

---

## 14. Deployment

### Development

```bash
# From project root
cd C:\Users\abhij\OneDrive\CODE_PLAYGROUND\SRP

# Start all services
docker compose up --build -d

# Check status
docker compose ps

# Follow backend logs
docker compose logs -f backend

# Stop and remove volumes
docker compose down -v
```

**URLs:**
- Frontend: `http://localhost`
- Backend API: `http://localhost:8000`
- Swagger docs: `http://localhost:8000/docs`
- PostGIS: `localhost:5432`
- Redis: `localhost:6379`

### Production

```bash
cp .env.production.example .env.production
# Edit .env.production with your values
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
```

### Makefile shortcuts

| Target | Command |
|--------|---------|
| `make up` | `docker compose up --build -d` |
| `make down` | `docker compose down` |
| `make build` | `docker compose build` |
| `make seed` | Seed OSM road network (synthetic grid, 800 m) |
| `make logs` | Follow backend logs |
| `make prod-up` | Production stack (`docker-compose.prod.yml`) |
| `make prod-down` | Stop production stack |
| `make prod-logs` | Follow production backend logs |
| `make prod-status` | Production service status |
| `make prod-seed` | Seed production OSM network |
| `make security` | Run `safety` + `npm audit` scans |

---

## 15. Troubleshooting

| Symptom | Likely Cause | Fix |
|---------|--------------|-----|
| `DuplicateTable: ix_users_email` / `ix_refresh_tokens_user_id` | Alembic migration bug: column `index=True` plus explicit `create_index` with same name | Remove redundant `index=True` from `0002_auth_fields.py`, then `docker compose down -v && docker compose up --build -d` |
| Container name conflict | Leftover containers from prior run | `docker compose down -v` then restart |
| Backend health 404 on `/health/live` | App exposes `/health` only (not `/live`/`/ready`) | Use `GET /health` |
| Frontend blank | Backend CORS not allowing frontend origin | Set `CORS_ORIGINS` in `.env` |
| No hazards on map | DB not seeded | Run `make seed` or `docker compose exec backend python seed_osm.py --synthetic --dist-m 800` |

---

## 16. Directory Structure

```
SRP/
├── docker-compose.yml              # Dev stack (postgis, redis, backend, frontend)
├── docker-compose.prod.yml         # Prod stack (+nginx, prometheus, grafana)
├── .env                            # Dev environment defaults
├── .env.production                 # Production environment
├── Makefile                        # Dev/prod shortcuts
├── README.md
├── PRODUCTION.md
├── SECURITY.md
├── AUTH_PROMPT.md
├── BUILD_PROMPT.md
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI app, lifespan, WebSocket manager, health
│   │   ├── api/                    # auth, reports, hazards, routing, predictions, moderator, alerts, demo
│   │   ├── services/               # trust_engine, clustering, privacy, vision, routing, auth, redis_client
│   │   ├── models/schemas.py       # SQLAlchemy + GeoAlchemy2 models
│   │   ├── middleware/             # security, metrics, logging
│   │   └── api/deps.py             # DB session, auth, moderator deps
│   ├── alembic/versions/           # DB migrations (0001, 0002_auth_fields, 0002_auth_tokens)
│   ├── entrypoint.sh               # Wait for PostGIS → alembic upgrade → seed → uvicorn
│   ├── seed_osm.py                 # OSM/synthetic road network seeder
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── src/
│   │   ├── App.tsx
│   │   ├── components/             # Map3D, SearchPanel, ReportModal, NearbyPanel, ForecastToggle
│   │   ├── lib/                    # api, useWebSocket, offlineQueue
│   │   └── sw.ts                   # Service worker
│   ├── Dockerfile
│   └── nginx.conf
├── ml/
│   ├── vision/                     # ONNX train/export/inference, pHash, blur, calibration
│   └── forecast/                   # Forecast train/predict
├── nginx/
│   └── prod.conf                   # SSL termination, route proxying, security headers
├── prometheus/
│   └── prometheus.yml              # Metrics scrape config
└── monitoring/
    ├── prometheus.yml
    └── alerts.yml
```

---

## 17. Example Monsoon Flow

1. **Citizen** opens `http://localhost`, sees Kollam 3D map with red TRUSTED waterlogging clusters.
2. Taps a flooded spot → opens report modal → selects "knee-deep" → attaches photo → checks DPDP consent → submits.
3. **Backend** validates, rate-limits, blurs faces/plates, strips EXIF, saves image, runs ONNX vision → `cnn_prob=0.86`, `predicted_depth=0.7`.
4. Report **clusters** with a nearby report (50 m / 30 min). Trust recomputed → cluster becomes `TRUSTED`.
5. **WebSocket alert** broadcasts; frontend shows red alert banner and recalculates the safest route.
6. **Route planner** returns Fastest vs Safest — safest detours around the flooded segment (+12% distance) with turn-by-turn steps.
7. **Moderator** logs in, reviews the borderline queue, approves/rejects clusters.
8. After 2 hours with no fresh reports, the cluster **auto-resolves**; coordinates coarsen to ~110 m; raw image deleted after 30 days.

---

*Documentation generated for GeoFlux v1.0.0. See `README.md`, `PRODUCTION.md`, and `SECURITY.md` for additional operational details.*
