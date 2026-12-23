"""Report ingest + verify (Stages 2 & 3) with security hardening."""

import os
import uuid
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy import select, func
from geoalchemy2 import Geography
from sqlalchemy import cast

from app.api.deps import SessionDep, UserDep
from app.middleware.security import limiter
from app.models.schemas import Report, User, RoadEdge, HazardAuditLog
from app.services.trust_engine import compute_trust, lifecycle_status
from app.services.clustering import cluster_reports, haversine_m
from app.services.vision import run_vision_prechecks
from app.services.privacy import blur_private_regions, extract_exif, strip_identifying_exif
from app.services.redis_client import get_redis, TokenBucket

router = APIRouter()

UPLOAD_DIR = os.getenv("UPLOAD_DIR", "./uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
EXT_MAP = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
MAX_IMAGE_MB = 8

MIN_LAT, MAX_LAT = -90.0, 90.0
MIN_LON, MAX_LON = -180.0, 180.0


def _validate_coordinates(lat: float, lon: float) -> None:
    """Reject out-of-range latitude/longitude with a clear error message."""
    if not (MIN_LAT <= lat <= MAX_LAT):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Latitude must be between {MIN_LAT} and {MAX_LAT} degrees, got {lat}.",
        )
    if not (MIN_LON <= lon <= MAX_LON):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Longitude must be between {MIN_LON} and {MAX_LON} degrees, got {lon}.",
        )


async def _ensure_user_id(session: SessionDep, user: dict) -> int:
    """Resolve integer user.id; auto-provision a pseudonymous User for anonymous reports."""
    raw_id = user.get("user_id")
    if raw_id and str(raw_id).isdigit():
        existing = await session.get(User, int(raw_id))
        if existing:
            return existing.id

    pseudonym = user.get("pseudonym") or "anonymous"
    res = await session.execute(select(User).where(User.pseudonym == pseudonym).limit(1))
    u = res.scalar_one_or_none()
    if u is None:
        u = User(pseudonym=pseudonym, reputation=1.0, report_count=0)
        session.add(u)
        await session.flush()
    return u.id


async def _check_rate_limit(request: Request, user: dict, lat: float, lon: float) -> None:
    """Enforce per-device and per-cell rate limits via Redis TokenBucket (non-fatal if Redis down)."""
    try:
        redis = await get_redis()
        client_key = user.get("user_id") or (request.client.host if request.client else "anon")
        device_bucket = TokenBucket(redis, f"rl:dev:{client_key}", rate=0.1, capacity=10)
        if not await device_bucket.consume(1):
            raise HTTPException(status_code=429, detail="Rate limit exceeded for this device. Please wait.")
        cell_key = f"{round(lat, 2)}:{round(lon, 2)}"
        area_bucket = TokenBucket(redis, f"rl:area:{cell_key}", rate=0.5, capacity=30)
        if not await area_bucket.consume(1):
            raise HTTPException(status_code=429, detail="High report volume in this area. Try again shortly.")
    except HTTPException:
        raise
    except Exception:
        # Redis unavailable in local dev / tests; allow gracefully
        pass


def _compute_geo_time_score(
    lat: float,
    lon: float,
    taken_at: datetime,
    privacy_flags: dict,
    edge_dist_m: float | None,
) -> float:
    score = 0.65
    # Recency check: within last 10 minutes
    now = datetime.now(timezone.utc)
    if taken_at.tzinfo is None:
        taken_at = taken_at.replace(tzinfo=timezone.utc)
    age_min = abs((now - taken_at).total_seconds()) / 60.0
    if age_min <= 10.0:
        score += 0.15
    elif age_min > 120.0:
        score -= 0.25
        privacy_flags["stale_timestamp"] = round(age_min, 1)

    # EXIF GPS vs device GPS consistency
    if "gps_lat" in privacy_flags and "gps_lon" in privacy_flags:
        gps_diff_m = haversine_m(lat, lon, privacy_flags["gps_lat"], privacy_flags["gps_lon"])
        privacy_flags["exif_gps_diff_m"] = round(gps_diff_m, 1)
        if gps_diff_m <= 150.0:
            score += 0.15
        elif gps_diff_m > 1000.0:
            score -= 0.30
            privacy_flags["gps_mismatch"] = True

    # Proximity to a valid road edge, measured in meters.
    if edge_dist_m is not None and edge_dist_m <= 100.0:
        score += 0.05

    return max(0.0, min(1.0, round(score, 3)))


@router.post(
    "/reports",
    status_code=status.HTTP_201_CREATED,
    summary="Submit a crowdsourced report",
)
@limiter.limit("10/minute")
async def submit_report(
    request: Request,
    session: SessionDep,
    user: UserDep,
    lat: float = Form(...),
    lon: float = Form(...),
    obstacle_type: str = Form(...),
    reported_severity: str = Form(...),
    taken_at: str | None = Form(None),
    image: UploadFile | None = File(None),
):
    # --- Input validation ---
    _validate_coordinates(lat, lon)

    # --- Rate limiting (slowapi per-IP + Redis per-device/per-area) ---
    await _check_rate_limit(request, user, lat, lon)

    db_user_id = await _ensure_user_id(session, user)

    image_url = None
    image_path = None
    privacy_flags: dict = {}

    if image is not None:
        if image.content_type not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Unsupported image type '{image.content_type}'. "
                    f"Allowed types: {', '.join(sorted(ALLOWED_IMAGE_TYPES))}."
                ),
            )
        contents = await image.read()
        if len(contents) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded image is empty.",
            )
        if len(contents) > MAX_IMAGE_MB * 1024 * 1024:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Image exceeds maximum size of {MAX_IMAGE_MB} MB.",
            )

        ext = EXT_MAP.get(image.content_type, ".jpg")
        safe_name = f"{uuid.uuid4().hex}{ext}"
        image_path = os.path.join(UPLOAD_DIR, safe_name)
        with open(image_path, "wb") as f:
            f.write(contents)

        # Extract EXIF GPS/timestamp first, blur faces/plates, then strip identifying EXIF
        exif = extract_exif(image_path)
        privacy_flags.update({k: v for k, v in exif.items() if k != "gps"})
        blur_stats = blur_private_regions(image_path)
        privacy_flags["privacy_blur"] = blur_stats
        clean_path = image_path + ".clean" + ext
        strip_identifying_exif(image_path, clean_path)
        os.replace(clean_path, image_path)

        image_url = f"/uploads/{safe_name}"

    # Recent pHashes for duplicate-image blocking
    recent_cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    phash_rows = await session.execute(
        select(Report.image_phash).where(
            Report.image_phash.isnot(None),
            Report.created_at >= recent_cutoff,
        )
    )
    existing_phashes = [r[0] for r in phash_rows.all() if r[0]]

    vision = await run_vision_prechecks(image_path, existing_phashes=existing_phashes)
    if vision.get("rejected"):
        if image_path and os.path.exists(image_path):
            try:
                os.remove(image_path)
            except OSError:
                pass
        raise HTTPException(400, f"Image rejected: {', '.join(vision.get('flags', []))}")

    try:
        parsed_taken_at = (
            datetime.fromisoformat(taken_at.replace("Z", "+00:00"))
            if taken_at
            else datetime.now(timezone.utc)
        )
    except ValueError:
        parsed_taken_at = datetime.now(timezone.utc)

    # Snap to nearest road edge
    pt = func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326)
    pt_geography = cast(pt, Geography)
    road_geography = cast(RoadEdge.geom, Geography)
    edge_distance_m = func.ST_Distance(road_geography, pt_geography)
    edge_result = await session.execute(
        select(RoadEdge, edge_distance_m.label("dist"))
        .where(func.ST_DWithin(road_geography, pt_geography, 100.0))
        .order_by(edge_distance_m)
        .limit(1)
    )
    edge_row = edge_result.first()
    edge = edge_row[0] if edge_row else None
    edge_dist = float(edge_row[1]) if edge_row else None
    edge_id = edge.id if edge and (edge_dist is not None and edge_dist <= 100.0) else None

    geo_time_score = _compute_geo_time_score(lat, lon, parsed_taken_at, privacy_flags, edge_dist)

    cnn_prob = vision.get("cnn_prob", 0.0) if image_path else 0.35
    report = Report(
        user_id=db_user_id,
        edge_id=edge_id,
        geom=f"SRID=4326;POINT({lon} {lat})",
        image_url=image_url,
        image_phash=vision.get("phash"),
        obstacle_type=obstacle_type,
        reported_severity=reported_severity,
        taken_at=parsed_taken_at,
        cnn_prob=cnn_prob,
        predicted_depth=vision.get("predicted_depth", 0.0),
        meta_flags={**privacy_flags, "vision_flags": vision.get("flags", [])},
        geo_time_score=geo_time_score,
    )
    session.add(report)

    db_user = await session.get(User, db_user_id)
    if db_user:
        db_user.report_count += 1
    await session.flush()

    trust = compute_trust(
        image_conf=cnn_prob,
        geo_time=geo_time_score,
        duplicate_support=0.25,
        peer_confirm=0.0,
    )
    status_value = lifecycle_status(trust)

    cluster = await cluster_reports(session, report, lat, lon, trust, status_value)

    audit = HazardAuditLog(
        cluster_id=cluster.id,
        stage="verify",
        details={
            "cnn_prob": round(cnn_prob, 3),
            "geo_time_score": geo_time_score,
            "trust": round(cluster.trust, 3),
            "status": cluster.status,
            "privacy_flags": privacy_flags,
            "image_url": image_url,
        },
    )
    session.add(audit)
    await session.commit()
    await session.refresh(cluster)

    # Broadcast alert when cluster reaches PROVISIONAL or TRUSTED
    if cluster.status in ("PROVISIONAL", "TRUSTED"):
        from app.main import manager
        await manager.broadcast(
            {
                "type": "hazard_alert",
                "cluster_id": cluster.id,
                "edge_id": cluster.edge_id,
                "status": cluster.status,
                "trust": round(cluster.trust, 3),
                "severity": cluster.severity,
                "obstacle_type": cluster.obstacle_type,
                "support": cluster.support,
                "lat": lat,
                "lon": lon,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        # Push alerts to subscribed users in the area
        try:
            from app.api.subscriptions import deliver_push_for_cluster
            await deliver_push_for_cluster(session, cluster, lat, lon, cluster.status)
        except Exception:
            pass

    return {
        "report_id": report.id,
        "cluster_id": cluster.id,
        "edge_id": cluster.edge_id,
        "trust": round(cluster.trust, 3),
        "status": cluster.status,
        "support": cluster.support,
        "cnn_prob": round(cnn_prob, 3),
        "predicted_depth": vision.get("predicted_depth", 0.0),
        "image_url": image_url,
    }
