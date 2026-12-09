# Security Policy

## Supported Versions

| Version | Supported |
|---------|-----------|
| 1.0.x   | ✅        |

## Reporting a Vulnerability

Please report security vulnerabilities to: security@srp.example.com

Include:
- Description of the vulnerability
- Steps to reproduce
- Impact assessment
- Suggested fix (if any)

We will acknowledge receipt within 48 hours and provide a timeline for remediation.

## Security Features

- **Authentication**: Pseudonymous JWT with access + refresh tokens, optional Google OAuth
- **Authorization**: Role-based access control (user, moderator)
- **Rate Limiting**: Per-IP and per-endpoint rate limiting via slowapi + Redis
- **Input Validation**: Pydantic models, file type/size validation
- **CORS**: Configurable allowed origins
- **Security Headers**: CSP, HSTS, X-Content-Type-Options, X-Frame-Options, Referrer-Policy
- **Data Privacy**: Face/license plate blurring, EXIF stripping, coordinate coarsening, 30-day image retention
- **TLS**: HTTPS termination at nginx with TLS 1.2/1.3

## Dependency Scanning

Run regularly:
```bash
pip install safety && safety check
npm audit --production
```

## Production Checklist

- [ ] Change all default passwords in `.env.production`
- [ ] Generate strong `JWT_SECRET` (32+ random characters)
- [ ] Configure `CORS_ORIGINS` with your actual domain(s)
- [ ] Set `ALLOW_ANONYMOUS_REPORTS=false` if authentication is required
- [ ] Obtain valid SSL certificates (replace self-signed in `./ssl/`)
- [ ] Configure `GRAFANA_ADMIN_PASSWORD`
- [ ] Set up automated backups for PostgreSQL and Redis
- [ ] Configure monitoring alerts (Prometheus + Alertmanager)
- [ ] Review and test DPDP compliance (data retention, consent, erasure)
