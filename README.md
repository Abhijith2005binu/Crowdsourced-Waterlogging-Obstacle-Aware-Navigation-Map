# GeoFlux — 3-D Crowdsourced Waterlogging & Obstacle-Aware Navigation Map

Production-ready scaffold for crowdsourced waterlogging and obstacle reporting with safe navigation routes. Built for monsoon resilience and urban flood management.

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

**Services:**
| Service | URL |
|---------|-----|
| Frontend | http://localhost |
| Backend API | http://localhost:8000 |
| API Docs (Swagger) | http://localhost:8000/docs |
| PostGIS | localhost:5432 |
| Redis | localhost:6379 |

### Production

```bash
# Copy production environment example
cp .env.production.example .env.production
# Edit .env.production with your production values

# Deploy with production compose
docker compose -f docker-compose.prod.yml up -d --build
```

See [PRODUCTION.md](./PRODUCTION.md) for detailed deployment instructions.

### Load road data and train future risk

After the stack starts, load real OSM road geometry for the supported areas:

```bash
docker exec srp_backend python seed_osm.py --place "New Delhi, India" --place "Kollam, Kerala, India" --dist-m 1200
```

This import is repeatable, preserves users and reports, replaces synthetic road
rows, and keeps one-way street direction. Google Routes continues to provide
route geometry; the local OSM graph supplies segment-level hazard and forecast
costs. OSM imports are explicit so normal backend restarts do not make network
requests or alter road data.

The future-risk model needs observed outcomes; synthetic demo data is not
appropriate for production training. See
[ml/forecast/README.md](./ml/forecast/README.md) for the labeled CSV format,
training command, and holdout evaluation guidance. The backend automatically
loads a model saved as `ml_models/forecast_model.joblib`.

## 📋 Features

| Stage | Feature | Status |
|-------|---------|--------|
| 1 | Capture (PWA + camera/upload) | ✅ |
| 2 | Ingest (FastAPI + privacy blur + EXIF strip) | ✅ |
| 3 | Verify (ONNX vision + pHash + blur check) | ✅ |
| 4 | Cluster (PostGIS DBSCAN + temporal window) | ✅ |
| 5 | Score (Trust engine + time decay + lifecycle) | ✅ |
| 6 | Route (Dijkstra fastest vs safest) | ✅ |
| Alert | WebSocket live hazard alerts | ✅ |
| Auth | Pseudonymous JWT + OAuth ready | ✅ |
| Privacy | DPDP Act 2023 compliant | ✅ |

## 🏗️ Architecture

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

## 🛠️ Tech Stack

| Layer | Technology |
|-------|-----------|
| Frontend | React + TypeScript + Vite + Tailwind + PWA |
| 3D Maps | MapLibre GL JS (3D buildings, DEM terrain) |
| Backend | FastAPI + WebSockets + SQLAlchemy + GeoAlchemy2 |
| Database | PostgreSQL + PostGIS + pgRouting |
| Cache | Redis (rate limiting, sessions) |
| ML Vision | PyTorch → ONNX (MobileNetV2 / EfficientNet-B0) |
| Image Processing | OpenCV, Pillow, ImageHash (pHash, blur detection) |
| Authentication | python-jose, passlib (bcrypt) |
| Container | Docker + Docker Compose |
| Monitoring | Prometheus + Grafana |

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
| POST | `/auth/refresh` | Refresh access token | Yes |
| POST | `/auth/logout` | Revoke refresh token | Yes |
| GET | `/auth/me` | Get current user profile | Yes |
| POST | `/api/v1/reports` | Submit crowdsourced report | Yes* |
| GET | `/api/v1/hazards/nearby` | Nearby hazards (PostGIS) | No |
| POST | `/api/v1/route` | Fastest vs safest routing | No |
| GET | `/api/v1/predictions/future` | Future risk forecast | No |
| GET | `/api/v1/moderator/queue` | Moderator review queue | Moderator |
| WS | `/api/v1/alerts` | Live hazard alerts | No |

*Anonymous reports allowed if `ALLOW_ANONYMOUS_REPORTS=true`

## 🔒 Security

- Pseudonymous authentication with JWT (access + refresh tokens)
- Role-based access control (user, moderator)
- Rate limiting per IP and per endpoint
- CORS restricted to configured origins
- Security headers (CSP, HSTS, X-Content-Type-Options, etc.)
- Rate limiting via slowapi + Redis
- Input validation and file upload restrictions

See [SECURITY.md](./SECURITY.md) for details.

## 🔐 Data Privacy (DPDP Act, 2023)

- OpenCV face & license-plate detection + Gaussian blur before storing images
- EXIF identifying fields stripped after GPS/timestamp extraction
- Pseudonymous `user_id` only (no phone/real name)
- Raw images deleted after 30 days (configurable)
- Exact coordinates coarsened once hazard is RESOLVED
- DPDP consent checkbox required for report submission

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
- **Prometheus** - metrics collection (port 9090)
- **Grafana** - dashboards (port 3000)
- **Alertmanager** - alerting rules
- Structured JSON logging with correlation IDs

See [PRODUCTION.md](./PRODUCTION.md) for monitoring configuration.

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
- Security: [SECURITY.md](./SECURITY.md)
- Issues: GitHub Issues
- Email: ops@srp.example.com
