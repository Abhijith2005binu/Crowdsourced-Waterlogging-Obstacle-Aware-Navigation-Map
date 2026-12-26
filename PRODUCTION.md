# SRP - Production Deployment Guide

SRP (GeoFlux — 3-D Crowdsourced Waterlogging & Obstacle-Aware Navigation Map) is a production-ready scaffold for citizen reporting and safe navigation during monsoon seasons.

This guide covers deploying SRP in production using Docker Compose with nginx reverse proxy, SSL termination, monitoring, security hardening, backups, and DPDP Act 2023 compliance.

## Table of Contents

1. [Overview](#overview)
2. [Prerequisites](#prerequisites)
3. [Quick Start](#quick-start)
4. [Architecture](#architecture)
5. [Configuration](#configuration)
6. [SSL / TLS Certificates](#ssl--tls-certificates)
7. [Google OAuth (Optional)](#google-oauth-optional)
8. [Web Push Notifications (Optional)](#web-push-notifications-optional)
9. [ML Model Deployment](#ml-model-deployment)
10. [Scaling](#scaling)
11. [Monitoring](#monitoring)
12. [Data Privacy (DPDP Act, 2023)](#data-privacy-dpdp-act-2023)
13. [Backup & Restore](#backup--restore)
14. [Health Checks](#health-checks)
15. [Troubleshooting](#troubleshooting)
16. [Maintenance](#maintenance)
17. [Production Checklist](#production-checklist)
18. [Support](#support)

## Overview

SRP enables citizens to report road hazards (waterlogging, fallen trees, potholes, roadblocks) with photo evidence. Reports are verified by computer vision, clustered by location and time, scored by a trust engine, and surfaced on a 3D map so drivers can choose the **safest** route around active hazards.

The production stack includes:

| Service | Role | Port (host) | Bind |
|---------|------|-------------|------|
| `postgis` | PostgreSQL + PostGIS + pgRouting | `127.0.0.1:5432` | Loopback only |
| `redis` | Cache, rate limiting, JWT revocation | `127.0.0.1:6379` | Loopback only |
| `backend` | FastAPI API + WebSockets + ML inference | `127.0.0.1:8000` | Loopback only |
| `frontend` | React SPA served by nginx | `80` (via edge nginx) | Public via edge |
| `prometheus` | Metrics collection & storage | `127.0.0.1:9090` | Loopback only |
| `grafana` | Dashboards | `127.0.0.1:3000` | Loopback only |
| `nginx` | SSL termination, reverse proxy, WAF headers | `80` / `443` | Public |

Public traffic enters through nginx on ports 80/443. Database, Redis, backend, and monitoring ports bind to loopback for host-side administration only — do not expose internal service ports through a cloud firewall.

## Prerequisites

- Docker Engine 24.0+ and Docker Compose V2
- 4+ GB RAM, 2+ CPU cores
- Domain name with DNS pointing to your server
- SSL certificates (or use Let's Encrypt via certbot)
- `openssl` for self-signed certificate generation (testing only)

## Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/Abhijith2005binu/Crowdsourced-Waterlogging-Obstacle-Aware-Navigation-Map.git
cd Crowdsourced-Waterlogging-Obstacle-Aware-Navigation-Map
```

### 2. Configure the production environment

```bash
cp .env.production.example .env.production
# Edit .env.production with your production values
# IMPORTANT: Change all default passwords and secrets
```

Never commit `.env.production` to version control (it is already in `.gitignore`).

### 3. Set up SSL certificates

Place your TLS certificate and private key in `./nginx/certs/`:

```bash
mkdir -p nginx/certs
# Copy your certificate and key:
cp your-domain.crt nginx/certs/srp.crt
cp your-domain.key nginx/certs/srp.key
chmod 600 nginx/certs/srp.key
```

These are mounted read-only at `/etc/nginx/certs` inside the nginx container and referenced by `nginx/prod.conf`.

For testing with self-signed certificates:

```bash
openssl req -x509 -newkey rsa:2048 \
  -keyout nginx/certs/srp.key \
  -out    nginx/certs/srp.crt \
  -days 365 -nodes \
  -subj "/CN=your-domain.com/O=SRP"
chmod 600 nginx/certs/srp.key
```

For production, obtain a certificate from a CA (e.g. Let's Encrypt via certbot). The nginx config includes a commented-out `/.well-known/acme-challenge/` location for HTTP-01 validation.

### 4. Deploy

```bash
# Using the production compose file
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build

# Check service status
docker compose -f docker-compose.prod.yml ps

# View logs
docker compose -f docker-compose.prod.yml logs -f
```

Or use the Makefile shortcut:

```bash
make prod-up
```

### 5. Access the application

- **Frontend**: `https://your-domain.com`
- **Backend API**: `https://api.your-domain.com` (proxied through nginx at `https://your-domain.com/api/`)
- **API Docs (Swagger)**: `https://your-domain.com/docs`
- **Grafana**: `http://127.0.0.1:3000` (use an SSH tunnel for remote administration)
- **Prometheus**: `http://127.0.0.1:9090` (use an SSH tunnel for remote administration)

Database, Redis, backend, and monitoring ports bind to loopback. Public traffic enters through nginx on ports 80/443.

### 6. Seed road data (production)

```bash
# Real OSM import (repeatable, preserves users/reports)
docker compose -f docker-compose.prod.yml exec backend \
  python seed_osm.py --place "Kollam, Kerala, India" --place "Kottayam, Kerala, India" --dist-m 1200

# Synthetic demo grid
docker compose -f docker-compose.prod.yml exec backend \
  python seed_osm.py --synthetic --dist-m 800
```

Or via Makefile: `make prod-seed` (seeds a synthetic grid).

### 7. Train / deploy the ML model (optional but recommended)

The backend loads `ml_models/model.onnx` (vision) and `ml_models/forecast_model.joblib` (future risk). These are mounted read-only into the backend container.

```bash
# Train + export both models (smoke test)
python ml/train_all.py --bootstrap --epochs 3

# Train on real data
python ml/train_all.py --vision-data ./ml/vision/data --forecast-csv ./data/observed.csv --epochs 10

# Restart backend to pick up new model artifacts
docker compose -f docker-compose.prod.yml restart backend
```

See [ml/forecast/README.md](./ml/forecast/README.md) for the labeled CSV format and training guidance.

## Architecture

```
Internet
    |
[SSL Termination] nginx (ports 80 -> 443 redirect, security headers)
    |
+---+---+---+
|   |   |   |
[Frontend] [Backend API] [WebSocket + Web Push Alerts]
    |         |
[React SPA] [FastAPI + PostGIS + Redis]
```

### Networks

| Network | Purpose | Services |
|---------|---------|----------|
| `srp_frontend_net` | Public-facing | nginx, backend, frontend |
| `srp_backend_net` | Internal only | postgis, redis, backend |
| `srp_monitoring_net` | Monitoring | prometheus, grafana |

### Volumes

| Volume | Purpose |
|--------|---------|
| `postgres_data` | PostgreSQL data directory |
| `redis_data` | Redis append-only file |
| `prometheus_data` | Prometheus TSDB |
| `grafana_data` | Grafana dashboards and config |

## Configuration

### Environment Variables (`.env.production`)

Copy from `.env.production.example` and set all values. Key variables:

| Variable | Description | Default | Required in Prod |
|----------|-------------|---------|-------------------|
| `APP_ENV` | Application environment | `production` | Yes |
| `APP_DEBUG` | Debug mode | `false` | Yes |
| `APP_SECRET_KEY` | Flask/app secret key (32+ chars) | `change-me-in-production` | Yes |
| `PORT` | Backend port | `8000` | No |
| `WORKERS` | uvicorn worker count | `4` | No |
| `BACKEND_PORT` | Host-mapped backend port | `8000` | No |
| `FRONTEND_PORT` | Host-mapped frontend port | `80` | No |
| `POSTGRES_USER` | Database username | `srp` | No |
| `POSTGRES_PASSWORD` | Database password | `change-me-in-production` | **Yes** |
| `POSTGRES_DB` | Database name | `srp` | No |
| `POSTGRES_PORT` | Host-mapped PostGIS port | `5432` | No |
| `DATABASE_URL` | SQLAlchemy async DB URL | `postgresql+psycopg2://srp:...@postgis:5432/srp` | **Yes** |
| `REDIS_URL` | Redis connection URL | `redis://redis:6379/0` | No |
| `REDIS_PASSWORD` | Redis password | `change-me-in-production` | **Yes** |
| `REDIS_PORT` | Host-mapped Redis port | `6379` | No |
| `JWT_SECRET` | JWT signing secret (32+ random chars) | — | **Yes** |
| `JWT_ALGORITHM` | JWT algorithm | `HS256` | No |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Access token TTL | `60` | No |
| `REFRESH_TOKEN_EXPIRE_DAYS` | Refresh token TTL | `30` | No |
| `CORS_ORIGINS` | Allowed CORS origins (comma-separated) | — | **Yes** |
| `ALLOWED_HOSTS` | Allowed host headers (comma-separated) | — | **Yes** |
| `ALLOW_ANONYMOUS_REPORTS` | Allow unauthenticated reports | `false` | No |
| `VITE_API_BASE_URL` | Frontend API base URL | `https://api.yourdomain.com` | **Yes** |
| `VITE_WS_URL` | WebSocket URL | `wss://api.yourdomain.com` | **Yes** |
| `VITE_GOOGLE_CLIENT_ID` | Google OAuth client ID (frontend) | — | No (if using Google OAuth) |
| `GOOGLE_CLIENT_ID` | Google OAuth client ID (backend) | — | No (if using Google OAuth) |
| `GOOGLE_MAPS_API_KEY` | Google Routes API key | — | No |
| `ML_MODEL_PATH` | Path to ONNX vision model | `./ml_models/model.onnx` | No |
| `FORECAST_MODEL_PATH` | Path to forecast joblib | `/app/ml_models/forecast_model.joblib` | No |
| `UPLOAD_DIR` | Upload storage directory | `/app/uploads` | No |
| `MAX_IMAGE_MB` | Max image upload size | `8` | No |
| `GRAFANA_ADMIN_USER` | Grafana admin username | `admin` | No |
| `GRAFANA_ADMIN_PASSWORD` | Grafana admin password | `change-me-in-production` | **Yes** |
| `GRAFANA_PORT` | Host-mapped Grafana port | `3000` | No |
| `PROMETHEUS_PORT` | Host-mapped Prometheus port | `9090` | No |
| `RATE_LIMIT_DEFAULT` | Default rate limit (req/min) | `100` | No |
| `RATE_LIMIT_REPORTS` | Reports rate limit | `10` | No |
| `RATE_LOGIN` | Login rate limit | `5` | No |
| `RAW_IMAGE_RETENTION_DAYS` | Raw image retention (DPDP) | `30` | No |
| `HAZARD_RESOLVED_COARSEN_DECIMALS` | Coordinate coarsening decimals | `3` | No |

### Applying changes

After editing `.env.production`, restart the stack:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d
```

## SSL / TLS Certificates

Certificates are expected at `nginx/certs/srp.crt` and `nginx/certs/srp.key` (relative to the compose project root) and are mounted read-only at `/etc/nginx/certs` inside the nginx container.

- **Self-signed (testing only):** See the OpenSSL command in [Quick Start](#quick-start).
- **Production (CA-signed):** Use certbot or your internal CA. Place the full chain in `srp.crt` and the unencrypted private key in `srp.key`.
- **Rotation:** Replace the files and run `docker compose -f docker-compose.prod.yml restart nginx`.

The nginx config (`nginx/prod.conf`) enforces TLS 1.2/1.3, HSTS, and security headers, and redirects HTTP (port 80) to HTTPS (port 443).

## Google OAuth (Optional)

To enable "Sign in with Google":

1. Create an OAuth 2.0 Web Client ID in [Google Cloud Console](https://console.cloud.google.com/).
2. Add your production domain to **Authorized JavaScript Origins** and **Authorized Redirect URIs**.
3. Set in `.env.production`:

   ```env
   GOOGLE_CLIENT_ID=your-google-client-id.apps.googleusercontent.com
   VITE_GOOGLE_CLIENT_ID=your-google-client-id.apps.googleusercontent.com
   ```

4. Restart the backend and frontend.

If `VITE_GOOGLE_CLIENT_ID` is not set, the Google sign-in button is gracefully disabled in the frontend.

## Web Push Notifications (Optional)

SRP supports Web Push (VAPID) for area-based hazard alerts via the `/api/v1/subscriptions/*` endpoints. VAPID keys are generated automatically at runtime. No additional configuration is required unless you want to customize the VAPID subject (`mailto:`). Subscriptions store only the push endpoint and area — no personal identifiers.

## ML Model Deployment

Two model artifacts are consumed by the backend:

| Artifact | Path (host) | Path (container) | Purpose |
|----------|-------------|------------------|---------|
| Vision model | `ml_models/model.onnx` | `/app/ml_models/model.onnx` | Image classification + depth estimate |
| Forecast model | `ml_models/forecast_model.joblib` | `/app/ml_models/forecast_model.joblib` | Future flood/obstacle risk |

Both are mounted read-only (`./ml_models:/app/ml_models:ro`). Train and export them with `python ml/train_all.py` (see README.md), then restart the backend so it picks up the new artifacts.

## Scaling

### Vertical Scaling

Adjust resource limits in `docker-compose.prod.yml`:

```yaml
deploy:
  resources:
    limits:
      memory: 4G
      cpus: '2.0'
```

### Horizontal Scaling

For multiple backend replicas, use Docker Swarm or Kubernetes:

```bash
docker swarm init
docker stack deploy -c docker-compose.prod.yml srp
```

Note: WebSocket alert state is held in-memory per backend instance. With multiple replicas, clients must connect via sticky sessions or use Redis pub/sub to share alert state across instances.

## Monitoring

### Prometheus Metrics

The backend exposes Prometheus metrics at `/metrics` (scraped every 15 s):

- `srp_http_requests_total` — HTTP request count by method / path / status
- `srp_http_request_duration_seconds` — Request duration histogram
- `srp_http_requests_active` — Active in-flight requests

### Grafana Dashboards

Pre-configured dashboards live under `monitoring/grafana/dashboards/`. Grafana is provisioned via `monitoring/grafana/datasources/`. Access via SSH tunnel at `http://127.0.0.1:3000`.

### Alerts

Prometheus alert rules are defined in `monitoring/alerts.yml`:

| Alert | Severity | Trigger |
|-------|----------|---------|
| SRPBackendDown | critical | Backend `up` == 0 for 1m |
| SRPHighErrorRate | warning | 5xx error rate > 10% over 5m |
| SRPDatabaseDown | critical | Postgres `up` == 0 for 1m |
| SRPRedisDown | critical | Redis `up` == 0 for 1m |
| SRPHighMemoryUsage | warning | Container memory > 90% for 5m |
| SRPDiskSpaceLow | warning | Root filesystem < 10% free for 5m |

Alertmanager is referenced in `monitoring/prometheus.yml` but is **not** included in the production compose file. To receive alert notifications, deploy Alertmanager separately and update the `alerting.targets` in `monitoring/prometheus.yml`.

### Logs

The backend emits structured JSON logs with correlation IDs (`X-Request-ID`). View logs:

```bash
docker compose -f docker-compose.prod.yml logs -f backend
docker compose -f docker-compose.prod.yml logs -f nginx
```

## Data Privacy (DPDP Act, 2023 Compliance)

- Faces and license plates are blurred before storing images (OpenCV)
- EXIF identifying fields are stripped after GPS/timestamp extraction
- Pseudonymous user IDs only (no phone/real name)
- Raw images deleted after 30 days (`RAW_IMAGE_RETENTION_DAYS`, default 30)
- Exact coordinates coarsened (~110 m grid) once a hazard is RESOLVED (`HAZARD_RESOLVED_COARSEN_DECIMALS=3`)
- DPDP consent checkbox required to submit a report
- Web Push subscriptions store endpoint + area only, no personal identifiers

## Backup & Restore

### Database Backup

```bash
docker compose -f docker-compose.prod.yml exec postgis \
  pg_dumpall -U "${POSTGRES_USER:-srp}" > backup_$(date +%F).sql
```

### Database Restore

```bash
docker compose -f docker-compose.prod.yml exec -T postgis \
  psql -U "${POSTGRES_USER:-srp}" < backup_2024-01-01.sql
```

### Volume Backup (PostgreSQL data)

```bash
docker run --rm \
  -v srp_postgres_data:/data:ro \
  -v $(pwd):/backup \
  alpine tar czf /backup/postgres_data.tar.gz -C /data .
```

### Uploads Backup (report images)

```bash
docker run --rm \
  -v $(pwd)/uploads:/data:ro \
  -v $(pwd):/backup \
  alpine tar czf /backup/uploads_$(date +%F).tar.gz -C /data .
```

### Restore Volume from Backup

```bash
docker run --rm \
  -v srp_postgres_data:/data \
  -v $(pwd):/backup \
  alpine tar xzf /backup/postgres_data.tar.gz -C /data
```

Schedule automated backups via cron or your orchestration platform, and store backups off-site.

## Health Checks

| Endpoint | Description |
|----------|-------------|
| `/health` | Overall service status |
| `/health/live` | Liveness probe (process is up) |
| `/health/ready` | Readiness probe (DB + Redis connectivity) |
| `/metrics` | Prometheus metrics (internal network only) |

Container healthchecks are defined in `docker-compose.prod.yml` for postgis, redis, backend, frontend, and nginx.

## Troubleshooting

### Backend won't start

```bash
docker compose -f docker-compose.prod.yml logs backend
# Check DATABASE_URL format: postgresql+psycopg2://user:pass@postgis:5432/db
# Container name: srp_backend_prod
```

### Frontend can't reach API

```bash
# Verify VITE_API_BASE_URL in .env.production
# Check CORS_ORIGINS includes your domain
# Verify nginx proxy config (nginx/prod.conf)
```

### Database connection refused

```bash
docker compose -f docker-compose.prod.yml exec postgis pg_isready -U srp
# Verify postgis is healthy: docker compose -f docker-compose.prod.yml ps postgis
# Container name: srp_postgis_prod
```

### Redis connection refused

```bash
docker compose -f docker-compose.prod.yml exec redis redis-cli -a "${REDIS_PASSWORD}" ping
# Container name: srp_redis_prod
```

### Nginx / SSL issues

```bash
# Verify certificates exist:
ls -la nginx/certs/srp.crt nginx/certs/srp.key
# Check nginx config:
docker compose -f docker-compose.prod.yml logs nginx
# Container name: srp_nginx
```

### Grafana login

Default admin credentials come from `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` in `.env.production`. Change them on first login.

## Maintenance

### Rotate SSL Certificates

```bash
# Replace certificates in nginx/certs/
docker compose -f docker-compose.prod.yml restart nginx
```

### Rotate JWT Secret

```bash
# Change JWT_SECRET in .env.production
# All existing tokens will be invalidated
docker compose -f docker-compose.prod.yml restart backend
```

### Rotate Grafana Admin Password

```bash
# Change GRAFANA_ADMIN_PASSWORD in .env.production
docker compose -f docker-compose.prod.yml restart grafana
```

### Update Application

```bash
git pull
docker compose -f docker-compose.prod.yml up -d --build
```

### Retrain ML Models

```bash
python ml/train_all.py --vision-data ./ml/vision/data --forecast-csv ./data/observed.csv --epochs 10
docker compose -f docker-compose.prod.yml restart backend
```

### Log Rotation

Docker json-file logging is configured with max-size 10 m and max-file 3 (or 5 for backend). For longer-term retention, ship logs to a central logging system.

### Cleanup Expired Images

The backend runs `cleanup_expired_images()` to delete raw images older than `RAW_IMAGE_RETENTION_DAYS` (default 30). This runs on schedule within the backend process.

## Production Checklist

- [ ] Change all default passwords in `.env.production` (POSTGRES_PASSWORD, REDIS_PASSWORD, JWT_SECRET, APP_SECRET_KEY, GRAFANA_ADMIN_PASSWORD)
- [ ] Generate strong `JWT_SECRET` (32+ random characters)
- [ ] Configure `CORS_ORIGINS` with your actual domain(s)
- [ ] Set `ALLOWED_HOSTS` with your actual domain(s)
- [ ] Set `ALLOW_ANONYMOUS_REPORTS=false` if authentication is required
- [ ] Obtain valid SSL certificates (replace self-signed in `./nginx/certs/`)
- [ ] Configure `GRAFANA_ADMIN_PASSWORD`
- [ ] Set up automated backups for PostgreSQL, Redis, and uploads
- [ ] Configure monitoring alerts (Prometheus + Alertmanager)
- [ ] Review and test DPDP compliance (data retention, consent, erasure)
- [ ] Verify health endpoints respond: `/health`, `/health/live`, `/health/ready`
- [ ] Test SSL termination (HTTPS redirect from port 80)
- [ ] Seed road network (`seed_osm.py`) before going live
- [ ] Deploy ML model artifacts (`model.onnx`, `forecast_model.joblib`) to `ml_models/`
- [ ] Run `make security` (safety + npm audit) before release

## Support

For production support, contact: ops@srp.example.com

See also:
- [README.md](./README.md) — Quick start, features, API reference
- [DOCUMENTATION.md](./DOCUMENTATION.md) — Full system documentation (architecture, data model, pipeline, frontend components)
- [SECURITY.md](./SECURITY.md) — Security policy and vulnerability reporting