# SRP - Production Deployment Guide

## Overview

SRP (3-D Crowdsourced Waterlogging & Obstacle-Aware Navigation Map) is a production-ready scaffold for citizen reporting and safe navigation during monsoon seasons.

This guide covers deploying SRP in production using Docker Compose with nginx reverse proxy, SSL termination, monitoring, and security hardening.

## Prerequisites

- Docker Engine 24.0+ and Docker Compose V2
- 4+ GB RAM, 2+ CPU cores
- Domain name with DNS pointing to your server
- SSL certificates (or use Let's Encrypt via certbot)

## Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/Abhijith2005binu/Crowdsourced-Waterlogging-Obstacle-Aware-Navigation-Map.git
cd Crowdsourced-Waterlogging-Obstacle-Aware-Navigation-Map
```

### 2. Configure environment

```bash
cp .env.production.example .env.production
# Edit .env.production with your production values
# IMPORTANT: Change all default passwords and secrets
```

### 3. Set up SSL certificates

Place your SSL certificates in `./ssl/`:

```bash
mkdir -p ssl/certs ssl/private
# Copy your certificate and key:
cp your-domain.crt ssl/certs/srp.crt
cp your-domain.key ssl/private/srp.key
chmod 600 ssl/private/srp.key
```

For testing with self-signed certificates:

```bash
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout ssl/private/srp.key \
  -out ssl/certs/srp.crt \
  -subj "/C=US/ST=State/L=City/O=SRP/CN=your-domain.com"
```

### 4. Deploy

```bash
# Using production compose file
docker compose -f docker-compose.prod.yml up -d --build

# Check status
docker compose -f docker-compose.prod.yml ps

# View logs
docker compose -f docker-compose.prod.yml logs -f
```

### 5. Access the application

- **Frontend**: https://your-domain.com
- **Backend API**: https://api.your-domain.com
- **API Docs**: https://api.your-domain.com/docs
- **Grafana**: available on the server at `http://127.0.0.1:3000` (use an SSH tunnel for remote administration)
- **Prometheus**: available on the server at `http://127.0.0.1:9090` (use an SSH tunnel for remote administration)

Database, Redis, backend, and monitoring ports bind to loopback for host-side administration. Public traffic enters through nginx on ports 80/443; do not expose internal service ports through a cloud firewall.

## Architecture

```
Internet
    |
[SSL Termination] nginx (ports 80/443)
    |
+---+---+---+
|   |   |   |
[Frontend] [Backend API] [WebSocket Alerts]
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

| Variable | Description | Default |
|----------|-------------|---------|
| `POSTGRES_USER` | Database username | `srp` |
| `POSTGRES_PASSWORD` | Database password | `changeme` |
| `POSTGRES_DB` | Database name | `srp` |
| `JWT_SECRET` | JWT signing secret | **REQUIRED** |
| `CORS_ORIGINS` | Allowed CORS origins | Required in prod |
| `ALLOWED_HOSTS` | Allowed host headers | Required in prod |
| `VITE_API_BASE_URL` | Frontend API base URL | Required |
| `VITE_WS_URL` | WebSocket URL | Required |
| `WORKERS` | uvicorn worker count | `4` |
| `ALLOW_ANONYMOUS_REPORTS` | Allow unauthenticated reports | `false` |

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
# Docker Swarm example
docker swarm init
docker stack deploy -c docker-compose.prod.yml srp
```

## Monitoring

### Prometheus Metrics

The backend exposes Prometheus metrics at `/metrics`:
- `http_requests_total` - HTTP request count by status/method
- `http_request_duration_seconds` - Request duration histogram
- `http_requests_in_progress` - Active requests

### Grafana Dashboards

Pre-configured dashboard at `monitoring/grafana/dashboards/srp-dashboard.json` includes:
- Backend status
- Request duration (p95)
- Error rate
- Database connections
- Memory usage

### Alerts

Prometheus alerts configured in `monitoring/alerts.yml`:
- Backend down
- High error rate
- Database down
- Redis down
- High memory usage
- Low disk space

## Data Privacy (DPDP Act, 2023 Compliance)

- Faces and license plates are blurred before storing images
- EXIF identifying fields are stripped after GPS/timestamp extraction
- Pseudonymous user IDs only (no phone/real name)
- Raw images deleted after 30 days
- Exact coordinates coarsened once hazard is RESOLVED
- Configurable retention: `RAW_IMAGE_RETENTION_DAYS` (default 30)

## Backup & Restore

### Database Backup

```bash
docker compose -f docker-compose.prod.yml exec postgis \
  pg_dumpall -U srp > backup_$(date +%F).sql
```

### Database Restore

```bash
docker compose -f docker-compose.prod.yml exec -T postgis \
  psql -U srp < backup_2024-01-01.sql
```

### Volume Backup

```bash
docker run --rm \
  -v srp_postgres_data:/data:ro \
  -v $(pwd):/backup \
  alpine tar czf /backup/postgres_data.tar.gz -C /data .
```

## Health Checks

| Endpoint | Description |
|----------|-------------|
| `/health` | Overall service status |
| `/health/live` | Liveness probe (Kubernetes) |
| `/health/ready` | Readiness probe (DB + Redis connectivity) |
| `/metrics` | Prometheus metrics (internal network only) |

## Troubleshooting

### Backend won't start

```bash
docker compose -f docker-compose.prod.yml logs backend
# Check DATABASE_URL format: postgresql+psycopg2://user:pass@host:5432/db
```

### Frontend can't reach API

```bash
# Verify VITE_API_BASE_URL in .env.production
# Check CORS_ORIGINS includes your domain
# Verify nginx proxy config
```

### Database connection refused

```bash
docker compose -f docker-compose.prod.yml exec postgis pg_isready -U srp
# Verify postgis is healthy: docker compose -f docker-compose.prod.yml ps postgis
```

## Maintenance

### Rotate SSL Certificates

```bash
# Replace certificates in ssl/certs/ and ssl/private/
docker compose -f docker-compose.prod.yml restart nginx
```

### Rotate JWT Secret

```bash
# Change JWT_SECRET in .env.production
# All existing tokens will be invalidated
docker compose -f docker-compose.prod.yml restart backend
```

### Update Application

```bash
git pull
docker compose -f docker-compose.prod.yml up -d --build
```

## Support

For production support, contact: ops@srp.example.com
