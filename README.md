# GeoFlux — 3-D Crowdsourced Waterlogging & Obstacle-Aware Navigation Map

Production-ready scaffold for crowdsourced waterlogging and obstacle reporting with safe navigation routes. Built for monsoon resilience and urban flood management.

> **Project:** SRP / GeoFlux · **Version:** 1.0.0 · **Stack:** React + TypeScript + Vite · FastAPI + PostGIS + PostGIS · Docker · ONNX ML · Prometheus/Grafana

## 🚀 Quick Start (Docker)

### Development

```bash
# Clone the repository
git clone https://github.com/Abhijith2005binu/Crowdsourced-Waterlogging-Obstacle-Aware-Navigation-Map.git
cd Crowdsourced-Waterlogging-Obstacle-Aware-Navigation-Map

# Copy environment defaults
cp .env.example .env

# Build and start all services
docker compose up --build
```

**Services (dev stack):**

| Service | URL | Notes |
|---------|-----|-------|
| Frontend | http://localhost | React SPA served by nginx |
| Backend API | http://localhost:8000 | FastAPI + WebSockets |
| API Docs (Swagger) | http://localhost:8000/docs | Interactive API reference |
| PostGIS | localhost:5432 | PostgreSQL + PostGIS + pgRouting |
| Redis | localhost:6379 | Cache, rate limiting, JWT revocation |

### Production

```bash
# Copy production environment example
cp .env.production.example .env.production
# Edit .env.production with your production values (see PRODUCTION.md)

# Deploy with production compose (nginx + SSL + Prometheus + Grafana)
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
```

See [PRODUCTION.md](./PRODUCTION.md) for detailed deployment, SSL, monitoring, backup, and hardening instructions.

### Load road data and train future risk

After the stack starts, load real OSM road geometry for the supported areas:

```bash
# Development stack
docker exec srp_backend python seed_osm.py --place "Kollam, Kerala, India" --place "Kottayam, Kerala, India" --dist-m 1200

# Production stack
docker compose -f docker-compose.prod.yml exec backend python seed_osm.py --place "Kollam, Kerala, India" --place "Kottayam, Kerala, India" --dist-m 1200
```

Or seed a synthetic demo grid:

```bash
docker compose exec backend python seed_osm.py --synthetic --dist-m 800
```

This import is repeatable, preserves users and reports, replaces synthetic road rows, and keeps one-way street direction. Google Routes continues to provide route geometry; the local OSM graph supplies segment-level hazard and forecast costs. OSM imports are explicit so normal backend restarts do not make network requests or alter road data.

The future-risk model needs observed outcomes; synthetic demo data is not appropriate for production training. See [ml/forecast/README.md](./ml/forecast/README.md) for the labeled CSV format, training command, and holdout evaluation guidance. The backend automatically loads a model saved as `ml_models/forecast_model.joblib`.

Train + export both vision and forecast models:

```bash
# From repository root
python ml/train_all.py --bootstrap --epochs 3          # smoke test with synthetic data
python ml/train_all.py --vision-data ./ml/vision/data --forecast-csv ./data/observed.csv --epochs 10  # real data
```

Artifacts are written to `./ml_models/` (`model.onnx`, `forecast_model.joblib`) and mounted into the backend container.

## 📋 Features

| Stage | Feature | Status |
|-------|---------|--------|
| 1 | Capture (PWA + camera/upload, offline queue via IndexedDB) | ✅ |
| 2 | Ingest (FastAPI + privacy blur + EXIF strip + rate limiting) | ✅ |
| 3 | Verify (ONNX vision + pHash + blur check) | ✅ |
| 4 | Cluster (PostGIS DBSCAN + temporal window) | ✅ |
| 5 | Score (Trust engine + time decay + lifecycle) | ✅ |
| 6 | Route (Dijkstra fastest vs safest) | ✅ |
| Alert | WebSocket live hazard alerts + Web Push (VAPID) | ✅ |
| Auth | Pseudonymous JWT + OAuth (Google) + guest mode | ✅ |
| Moderation | Moderator review queue + approve/reject | ✅ |
| Authority | Municipal dashboard + hazard dispatch + assignments | ✅ |
| Demo | Simulate monsoon drill (inject drill hazard + WS alert) | ✅ |
| Privacy | DPDP Act 2023 compliant | ✅ |

## 🏗️ Architecture

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│  Capture    │────▶│   Ingest     │────▶│    Verify       │
│  (PWA)      │     │  (FastAPI)   │     │  (CV + ONNX)    │
└─────────────┘     └──────────────┘     └─────────────────┘
       ▲                                       │
       │                                       ▼
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│ Route & Alert│   Cluster    │────▶│     Score       │
│  (3D Map + WS│ (PostGIS)    │     │  (Trust Engine) │
│  + Web Push) │               │     │                 │
└─────────────┘     └──────────────┘     └─────────────────┘
```

**Production edge:** Internet → nginx (SSL termination, 80/443) → backend/frontend + Prometheus + Grafana.

## 🛠️ Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | React + TypeScript + Vite + Tailwind + PWA (service worker, offline queue) |
| 3D Maps | MapLibre GL JS (3D buildings, DEM terrain, route polylines, drive mode) |
| Backend | FastAPI + WebSockets + SQLAlchemy (async) + GeoAlchemy2 |
| Database | PostgreSQL + PostGIS + pgRouting |
| Cache | Redis (rate limiting, sessions, JWT revocation) |
| ML Vision | PyTorch → ONNX (MobileNetV2 / EfficientNet-B0) + ONNX Runtime |
| Image Processing | OpenCV, Pillow, ImageHash (pHash, blur detection, face/plate blur) |
| Notifications | WebSocket alerts + Web Push (VAPID) |
| Authentication | python-jose, passlib (bcrypt) — JWT access + refresh tokens, Google OAuth |
| Container | Docker + Docker Compose (dev + prod stacks) |
| Monitoring | Prometheus + Grafana + structured JSON logging with correlation IDs |
| CI/Lint | `make security` (safety + npm audit) |

## 📊 API Endpoints

| Method | Endpoint | Description | Auth |
|--------|----------|-------------|------|
| GET | `/health` | Health check | No |
| GET | `/health/live` | Liveness probe | No |
| GET | `/health/ready` | Readiness probe (DB + Redis) | No |
| GET | `/metrics` | Prometheus metrics | Internal |
| POST | `/auth/register` | User registration | No |
| POST | `/auth/login` | User login | No |
| POST | `/auth/google` | Google OAuth login | No |
| POST | `/auth/token` | Pseudonymous guest token | No* |
| POST | `/auth/refresh` | Refresh access token | Yes |
| POST | `/auth/logout` | Revoke refresh token | Yes |
| GET | `/auth/me` | Get current user profile | Yes |
| PATCH | `/auth/me` | Update pseudonym | Yes |
| POST | `/api/v1/reports` | Submit crowdsourced report | Yes* |
| GET | `/api/v1/hazards/nearby` | Nearby hazards (PostGIS ST_DWithin) | No |
| GET | `/api/v1/hazards/{id}` | Hazard detail + evidence + audit log | No |
| POST | `/api/v1/hazards/{id}/vote` | Confirm / clear hazard vote | No* |
| POST | `/api/v1/route` | Fastest vs safest routing | No |
| GET | `/api/v1/predictions/future` | Future risk forecast | No |
| GET | `/api/v1/predictions/heatmap` | Spatial risk heatmap (GeoJSON) | No |
| WS | `/api/v1/alerts` | Live hazard alerts (WebSocket) | No |
| POST | `/api/v1/demo/simulate-drill` | Inject simulated drill hazard | No |
| GET | `/api/v1/moderator/queue` | Moderator review queue | Moderator |
| POST | `/api/v1/moderator/{id}/decide` | Approve / reject cluster | Moderator |
| POST | `/api/v1/subscriptions/subscribe` | Web Push subscription for an area | Yes |
| POST | `/api/v1/subscriptions/unsubscribe` | Deactivate push subscription | Yes |
| GET | `/api/v1/subscriptions/me` | List my active subscriptions | Yes |
| GET | `/api/v1/subscriptions/vapid-public` | VAPID public key | No |
| GET | `/api/v1/authority/dashboard` | Municipal dashboard stats | Authority |
| GET | `/api/v1/authority/hazards` | List all hazards with filters | Authority |
| POST | `/api/v1/authority/hazards/{id}/assign` | Assign hazard to field worker | Authority |
| POST | `/api/v1/authority/hazards/{id}/status` | Update dispatch status | Authority |
| GET | `/api/v1/authority/assignments` | My assignments | Authority |
| POST | `/api/v1/authority/zones` | Create coverage zone | Authority |
| GET | `/api/v1/authority/zones` | List coverage zones | Authority |

\*Anonymous reports / votes allowed if `ALLOW_ANONYMOUS_REPORTS=true` (default `false` in production).

## 🔒 Security

- Pseudonymous authentication with JWT (access + refresh tokens)
- Role-based access control (user, moderator, authority)
- Rate limiting per IP and per endpoint (slowapi + Redis token buckets)
- CORS restricted to configured origins (empty by default in production)
- Trusted host enforcement when `ALLOWED_HOSTS` is set
- Security headers (CSP, HSTS, X-Content-Type-Options, X-Frame-Options, Referrer-Policy, Permissions-Policy)
- Correlation IDs (`X-Request-ID`) on every request
- Input validation and file upload restrictions (max 8 MB, jpeg/png/webp)
- Non-root user in production backend container
- TLS 1.2/1.3 termination at nginx

See [SECURITY.md](./SECURITY.md) for details and the production security checklist.

## 🔐 Data Privacy (DPDP Act, 2023)

- OpenCV face & license-plate detection + Gaussian blur before storing images
- EXIF identifying fields stripped after GPS/timestamp extraction
- Pseudonymous `user_id` only (no phone/real name)
- Raw images deleted after 30 days (configurable via `RAW_IMAGE_RETENTION_DAYS`)
- Exact coordinates coarsened (~110 m) once a hazard is RESOLVED (`HAZARD_RESOLVED_COARSEN_DECIMALS=3`)
- DPDP consent checkbox required for report submission
- Web Push subscriptions store only endpoint + area, no personal identifiers

## 🛠️ Makefile Shortcuts

| Target | Command |
|--------|---------|
| `make up` | `docker compose up --build -d` (dev) |
| `make down` | `docker compose down` (dev) |
| `make build` | `docker compose build` (dev) |
| `make seed` | Seed OSM road network (synthetic grid, 800 m) |
| `make logs` | Follow backend logs (dev) |
| `make test-backend` | Run backend pytest suite |
| `make lint` | Backend compile check + frontend type check |
| `make security` | Run `safety` + `npm audit` scans |
| `make prod-up` | `docker compose -f docker-compose.prod.yml up -d --build` |
| `make prod-down` | Stop production stack |
| `make prod-logs` | Follow production backend logs |
| `make prod-status` | Production service status |
| `make prod-seed` | Seed production OSM network (synthetic) |
| `make help` | Show all targets |

## 🧪 Testing

```bash
# Backend tests
cd backend
pip install -r requirements.txt
pytest tests/ -v

# Frontend type check
cd frontend
npm ci
npx tsc --noEmit
```

## 📈 Monitoring

Production deploy includes:

- **Prometheus** - metrics collection (port 9090, loopback only)
- **Grafana** - dashboards (port 3000, loopback only)
- **Structured JSON logging** with correlation IDs
- **Backend metrics** at `/metrics`: `srp_http_requests_total`, `srp_http_request_duration_seconds`, `srp_http_requests_active`

Access Prometheus/Grafana via SSH tunnel (`http://127.0.0.1:9090` / `:3000`) — they bind to loopback and are not exposed publicly.

See [PRODUCTION.md](./PRODUCTION.md) for monitoring configuration and alert rules.

## 📁 Project Structure

```
SRP/
├── docker-compose.yml              # Dev stack: postgis, redis, backend, frontend
├── docker-compose.prod.yml         # Prod stack: +nginx, prometheus, grafana
├── .env.example                    # Dev environment defaults
├── .env.production.example         # Production environment template
├── Makefile                        # Dev/prod shortcuts
├── README.md                       # This file
├── PRODUCTION.md                   # Production deployment guide
├── SECURITY.md                     # Security policy & checklist
├── AUTH_PROMPT.md                  # Auth implementation prompt
├── BUILD_PROMPT.md                 # Master build prompt
├── DOCUMENTATION.md                # Full system documentation
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI app, lifespan, WebSocket manager, health
│   │   ├── api/                    # auth, reports, hazards, routing, predictions, moderator, alerts, demo, subscriptions, authority, health
│   │   ├── services/               # trust_engine, clustering, privacy, vision, routing, auth, forecast, subscriptions
│   │   ├── models/schemas.py       # SQLAlchemy + GeoAlchemy2 models
│   │   ├── middleware/             # security, metrics, logging
│   │   └── api/deps.py             # DB session, auth, moderator deps
│   ├── alembic/versions/           # DB migrations
│   ├── entrypoint.sh               # Wait for PostGIS → alembic → seed → uvicorn
│   ├── seed_osm.py                 # OSM / synthetic road network seeder
│   ├── requirements.txt
│   ├── Dockerfile                  # Dev backend image
│   └── Dockerfile.prod             # Prod backend image (non-root user, healthcheck)
├── frontend/
│   ├── src/
│   │   ├── App.tsx
│   │   ├── components/             # Map3D, SearchPanel, ReportModal, NearbyPanel, ForecastToggle
│   │   ├── lib/                    # api, useWebSocket, offlineQueue
│   │   └── sw.ts                   # PWA service worker & offline report queue
│   ├── Dockerfile                  # Dev frontend image
│   ├── Dockerfile.prod             # Prod frontend image
│   └── nginx.conf                  # Frontend nginx config (dev)
├── ml/
│   ├── vision/                     # ONNX train/export/inference, pHash, blur, calibration
│   └── forecast/                   # Forecast train/predict (+README.md)
├── ml_models/                      # model.onnx, forecast_model.joblib (gitignored)
├── nginx/
│   └── prod.conf                   # SSL termination, route proxying, security headers
├── prometheus/
│   └── prometheus.yml              # Metrics scrape config
├── monitoring/
│   ├── prometheus.yml
│   └── alerts.yml                  # Prometheus alert rules
└── uploads/                        # User report images (gitignored, 30-day retention)
```

## 📄 License

MIT — build on it, extend it, deploy it for your city's monsoon resilience.

## 🤝 Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

## 📞 Support

- Documentation: [PRODUCTION.md](./PRODUCTION.md)
- System reference: [DOCUMENTATION.md](./DOCUMENTATION.md)
- Security: [SECURITY.md](./SECURITY.md)
- Issues: GitHub Issues
- Email: ops@srp.example.com