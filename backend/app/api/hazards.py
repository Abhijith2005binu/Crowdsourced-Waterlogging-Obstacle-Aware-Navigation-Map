"""Nearby hazards query, detail breakdown, and peer confirm/clear voting."""

from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import os
import uuid
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile, status
from geoalchemy2 import Geography
from pydantic import BaseModel
from sqlalchemy import cast, func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import SessionDep, UserDep
from app.middleware.security import limiter
from app.models.schemas import HazardAuditLog, HazardCluster, HazardVote, Report, User
from app.services.clustering import haversine_m
from app.services.privacy import blur_private_regions, coarsen_coordinates, extract_exif, strip_identifying_exif
from app.services.trust_engine import W_PEER, compute_trust, decay_trust, lifecycle_status, should_resolve
from app.services.vision import run_vision_prechecks

router = APIRouter()

UPLOAD_DIR = os.getenv("UPLOAD_DIR", "./uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
EXT_MAP = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
MAX_IMAGE_MB = 8


class VotePayload(BaseModel):
    vote: Literal["confirm", "clear"]


@router.get("/hazards/nearby", summary="Nearby hazards (meters via PostGIS Geography)")
async def nearby_hazards(
    session: SessionDep,
    lat: float = Query(..., description="Latitude"),
    lon: float = Query(..., description="Longitude"),
    radius_m: float = Query(3000.0, ge=10, le=50000),
    status: str | None = Query(None, description="Filter by status"),
    include_unverified: bool = Query(True, description="Include UNVERIFIED reports in grey"),
):
    point = cast(func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326), Geography)
    geom_geog = cast(HazardCluster.geom, Geography)

    stmt = select(
        HazardCluster,
        func.ST_Y(HazardCluster.geom).label("lat"),
        func.ST_X(HazardCluster.geom).label("lon"),
        func.ST_Distance(geom_geog, point).label("distance_m"),
    ).where(func.ST_DWithin(geom_geog, point, radius_m))

    if status:
        stmt = stmt.where(HazardCluster.status == status)
    elif include_unverified:
        stmt = stmt.where(HazardCluster.status.in_(["UNVERIFIED", "PROVISIONAL", "TRUSTED"]))
    else:
        stmt = stmt.where(HazardCluster.status.in_(["PROVISIONAL", "TRUSTED"]))

    stmt = stmt.order_by(HazardCluster.trust.desc(), func.ST_Distance(geom_geog, point).asc())

    result = await session.execute(stmt)
    rows = result.all()

    now = datetime.now(timezone.utc)
    out = []
    for r in rows:
        c = r.HazardCluster
        updated_at = c.updated_at
        if updated_at and updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        age_hours = (now - updated_at).total_seconds() / 3600.0 if updated_at else 0.0
        decayed = decay_trust(c.trust, age_hours) if age_hours > 0 else c.trust
        if should_resolve(c.status, c.trust, updated_at, c.clear_votes, c.confirmations):
            continue
        out.append(
            {
                "id": c.id,
                "edge_id": c.edge_id,
                "lat": float(r.lat),
                "lon": float(r.lon),
                "distance_m": round(float(r.distance_m), 1),
                "obstacle_type": c.obstacle_type,
                "severity": c.severity,
                "status": c.status,
                "trust": round(c.trust, 3),
                "fresh_trust": round(decayed, 3),
                "support": c.support,
                "confirmations": c.confirmations,
                "clear_votes": c.clear_votes,
                "updated_at": updated_at.isoformat() if updated_at else None,
            }
        )
    return out


@router.get("/hazards/{cluster_id}", summary="Get hazard details, evidence photos, and audit trail")
async def hazard_detail(cluster_id: int, session: SessionDep):
    res = await session.execute(
        select(
            HazardCluster,
            func.ST_Y(HazardCluster.geom).label("lat"),
            func.ST_X(HazardCluster.geom).label("lon"),
        ).where(HazardCluster.id == cluster_id)
    )
    row = res.first()
    if not row:
        raise HTTPException(404, "Hazard cluster not found")

    c = row.HazardCluster
    updated_at = c.updated_at
    if updated_at and updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    age_hours = (
        max(0.0, (datetime.now(timezone.utc) - updated_at).total_seconds() / 3600.0)
        if updated_at else 0.0
    )
    fresh_trust = decay_trust(c.trust, age_hours) if age_hours > 0 else c.trust
    # Recent reports near this cluster (same obstacle_type & edge_id or within 60m)
    pt = cast(func.ST_SetSRID(func.ST_MakePoint(float(row.lon), float(row.lat)), 4326), Geography)
    rep_res = await session.execute(
        select(Report)
        .where(
            Report.obstacle_type == c.obstacle_type,
            func.ST_DWithin(cast(Report.geom, Geography), pt, 60.0),
        )
        .order_by(Report.created_at.desc())
        .limit(5)
    )
    reports = rep_res.scalars().all()

    audit_res = await session.execute(
        select(HazardAuditLog)
        .where(HazardAuditLog.cluster_id == cluster_id)
        .order_by(HazardAuditLog.created_at.desc())
        .limit(10)
    )
    audits = audit_res.scalars().all()

    return {
        "id": c.id,
        "edge_id": c.edge_id,
        "lat": float(row.lat),
        "lon": float(row.lon),
        "obstacle_type": c.obstacle_type,
        "severity": c.severity,
        "status": c.status,
        "trust": round(c.trust, 3),
        "fresh_trust": round(fresh_trust, 3),
        "support": c.support,
        "confirmations": c.confirmations,
        "clear_votes": c.clear_votes,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        "evidence": [
            {
                "report_id": r.id,
                "image_url": r.image_url,
                "cnn_prob": round(r.cnn_prob, 3),
                "geo_time_score": round(r.geo_time_score, 3),
                "reported_severity": r.reported_severity,
                "taken_at": r.taken_at.isoformat() if r.taken_at else None,
            }
            for r in reports
        ],
        "audit_logs": [
            {
                "stage": a.stage,
                "details": a.details,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in audits
        ],
    }


@router.post("/hazards/{cluster_id}/vote", summary="Confirm hazard or mark road as clear")
async def vote_hazard(
    cluster_id: int,
    payload: VotePayload,
    session: SessionDep,
    request: Request,
    user: UserDep,
):
    # A vote is counted once per signed-in account. Anonymous users are keyed by
    # a one-way hash of their client address so repeated clicks cannot inflate trust.
    if user.get("authenticated") and user.get("user_id"):
        identity = f"user:{user['user_id']}"
    else:
        # The deployed nginx proxy overwrites X-Real-IP with the socket peer.
        client_ip = request.headers.get("x-real-ip") or (request.client.host if request.client else None)
        if not client_ip:
            raise HTTPException(400, "Could not establish a voter identity")
        identity = f"network:{client_ip}"
    secret = os.getenv("JWT_SECRET", "local-development-voter-key").encode()
    voter_key = hmac.new(secret, identity.encode(), hashlib.sha256).hexdigest()

    existing_vote = await session.execute(
        select(HazardVote).where(
            HazardVote.cluster_id == cluster_id,
            HazardVote.voter_key == voter_key,
        )
    )
    previous_vote = existing_vote.scalar_one_or_none()
    if previous_vote is not None and previous_vote.vote == payload.vote:
        raise HTTPException(409, "You have already cast this vote")

    res = await session.execute(
        select(
            HazardCluster,
            func.ST_Y(HazardCluster.geom).label("lat"),
            func.ST_X(HazardCluster.geom).label("lon"),
        ).where(HazardCluster.id == cluster_id).with_for_update()
    )
    row = res.first()
    if not row:
        raise HTTPException(404, "Hazard cluster not found")

    c = row.HazardCluster
    if c.status == "RESOLVED":
        raise HTTPException(409, "This hazard has already been resolved")
    lat = float(row.lat)
    lon = float(row.lon)

    previous_net_confirms = min(3, max(0, c.confirmations - c.clear_votes))
    if previous_vote is None:
        session.add(HazardVote(cluster_id=cluster_id, voter_key=voter_key, vote=payload.vote))
    else:
        if previous_vote.vote == "confirm":
            c.confirmations = max(0, c.confirmations - 1)
        else:
            c.clear_votes = max(0, c.clear_votes - 1)
        previous_vote.vote = payload.vote

    if payload.vote == "confirm":
        c.confirmations += 1
        c.updated_at = datetime.now(timezone.utc)
        c.expires_at = c.updated_at + timedelta(hours=2)
        current_net_confirms = min(3, max(0, c.confirmations - c.clear_votes))
    else:
        c.clear_votes += 1
        c.updated_at = datetime.now(timezone.utc)
        current_net_confirms = min(3, max(0, c.confirmations - c.clear_votes))

    # Apply only the change in peer evidence so stored report/image evidence is
    # preserved when votes are added or corrected.
    peer_delta = W_PEER * (current_net_confirms - previous_net_confirms) / 3.0
    c.trust = max(0.0, min(1.0, c.trust + peer_delta))
    if payload.vote == "confirm":
        c.status = lifecycle_status(c.trust)
    else:
        if should_resolve(c.status, c.trust, c.updated_at, c.clear_votes, c.confirmations):
            c.status = "RESOLVED"
            c.trust = max(0.0, round(c.trust * 0.25, 3))
            clat, clon = coarsen_coordinates(lat, lon)
            c.geom = f"SRID=4326;POINT({clon} {clat})"
            lat, lon = clat, clon
        else:
            c.trust = max(0.1, round(c.trust - 0.12, 3))
            c.status = lifecycle_status(c.trust)

    session.add(
        HazardAuditLog(
            cluster_id=c.id,
            stage="peer_vote",
            details={
                "vote": payload.vote,
                "confirmations": c.confirmations,
                "clear_votes": c.clear_votes,
                "trust": round(c.trust, 3),
                "status": c.status,
            },
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        # The unique key also protects against two simultaneous requests.
        await session.rollback()
        raise HTTPException(409, "You have already voted on this hazard")
    await session.refresh(c)

    from app.main import manager
    await manager.broadcast(
        {
            "type": "hazard_alert",
            "cluster_id": c.id,
            "edge_id": c.edge_id,
            "status": c.status,
            "trust": round(c.trust, 3),
            "severity": c.severity,
            "obstacle_type": c.obstacle_type,
            "support": c.support,
            "confirmations": c.confirmations,
            "clear_votes": c.clear_votes,
            "lat": lat,
            "lon": lon,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    # Push alerts when status becomes PROVISIONAL/TRUSTED
    if c.status in ("PROVISIONAL", "TRUSTED"):
        try:
            from app.api.subscriptions import deliver_push_for_cluster
            await deliver_push_for_cluster(session, c, lat, lon, c.status)
        except Exception:
            pass

    return {
        "id": c.id,
        "status": c.status,
        "trust": round(c.trust, 3),
        "confirmations": c.confirmations,
        "clear_votes": c.clear_votes,
        "lat": lat,
        "lon": lon,
    }


def _validate_coordinates(lat: float, lon: float) -> None:
    if not (-90.0 <= lat <= 90.0):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid latitude")
    if not (-180.0 <= lon <= 180.0):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid longitude")


async def _ensure_user_id(session: SessionDep, user: dict) -> int | None:
    raw_id = user.get("user_id")
    if raw_id and str(raw_id).isdigit():
        existing = await session.get(User, int(raw_id))
        if existing:
            return existing.id
    pseudonym = user.get("pseudonym")
    if not pseudonym:
        return None
    res = await session.execute(select(User).where(User.pseudonym == pseudonym).limit(1))
    u = res.scalar_one_or_none()
    if u is None:
        u = User(pseudonym=pseudonym, reputation=1.0, report_count=0)
        session.add(u)
        await session.flush()
    return u.id


@router.post("/hazards/{cluster_id}/evidence", summary="Upload pass-by evidence photo for a hazard (optional)")
@limiter.limit("10/minute")
async def upload_hazard_evidence(
    request: Request,
    cluster_id: int,
    session: SessionDep,
    user: UserDep,
    lat: float = Form(...),
    lon: float = Form(...),
    note: str | None = Form(None),
    vote: Literal["confirm", "clear", "none"] = Form("none"),
    image: UploadFile = File(...),
):
    """Attach an optional photo evidence to an existing hazard cluster.

    This is used when a user passes by a reported hazard and wants to confirm/clear it
    with fresh evidence. Evidence increases trust/support (confirm) or helps resolve (clear).
    """
    _validate_coordinates(lat, lon)
    if image.content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported image type")
    contents = await image.read()
    if not contents:
        raise HTTPException(status_code=400, detail="Uploaded image is empty")
    if len(contents) > MAX_IMAGE_MB * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"Image exceeds {MAX_IMAGE_MB} MB")

    res = await session.execute(
        select(
            HazardCluster,
            func.ST_Y(HazardCluster.geom).label("clat"),
            func.ST_X(HazardCluster.geom).label("clon"),
        ).where(HazardCluster.id == cluster_id).with_for_update()
    )
    row = res.first()
    if not row:
        raise HTTPException(404, "Hazard cluster not found")
    c = row.HazardCluster
    clat = float(row.clat)
    clon = float(row.clon)
    if c.status == "RESOLVED":
        raise HTTPException(409, "This hazard has already been resolved")

    # Require the user to be near the hazard (pass-by confirmation)
    dist_m = haversine_m(lat, lon, clat, clon)
    if dist_m > 250.0:
        raise HTTPException(400, f"You must be near the hazard to upload pass-by evidence (distance {dist_m:.0f}m)")

    # Recent hashes for duplicate check
    recent_cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    phash_rows = await session.execute(
        select(Report.image_phash).where(
            Report.image_phash.isnot(None),
            Report.created_at >= recent_cutoff,
        )
    )
    existing_phashes = [r[0] for r in phash_rows.all() if r[0]]

    ext = EXT_MAP.get(image.content_type, ".jpg")
    safe_name = f"{uuid.uuid4().hex}{ext}"
    image_path = os.path.join(UPLOAD_DIR, safe_name)
    with open(image_path, "wb") as f:
        f.write(contents)

    exif = extract_exif(image_path)
    privacy_flags = {k: v for k, v in exif.items() if k != "gps"}
    privacy_flags["privacy_blur"] = blur_private_regions(image_path)
    clean_path = image_path + ".clean" + ext
    strip_identifying_exif(image_path, clean_path)
    os.replace(clean_path, image_path)

    vision = await run_vision_prechecks(image_path, existing_phashes=existing_phashes)
    if vision.get("rejected"):
        try:
            os.remove(image_path)
        except OSError:
            pass
        raise HTTPException(400, f"Image rejected: {', '.join(vision.get('flags', []))}")

    db_user_id = await _ensure_user_id(session, user)
    now = datetime.now(timezone.utc)
    cnn_prob = float(vision.get("cnn_prob", 0.0) or 0.0)
    geo_time_score = 0.85  # user is physically near hazard; evidence is timely by definition
    # Mild proximity bonus/penalty
    if dist_m <= 60:
        geo_time_score = 0.95
    elif dist_m > 150:
        geo_time_score = 0.75

    # Persist as a report linked to this cluster/edge; this is auditable evidence.
    report = Report(
        user_id=db_user_id,
        edge_id=c.edge_id,
        geom=f"SRID=4326;POINT({lon} {lat})",
        image_url=f"/uploads/{safe_name}",
        image_phash=vision.get("phash"),
        obstacle_type=c.obstacle_type,
        reported_severity=c.severity,
        taken_at=now,
        cnn_prob=cnn_prob,
        predicted_depth=vision.get("predicted_depth", 0.0),
        meta_flags={**privacy_flags, "vision_flags": vision.get("flags", []), "pass_by_evidence": True, "distance_to_cluster_m": round(dist_m, 1), "note": (note or "")[:200]},
        geo_time_score=geo_time_score,
    )
    session.add(report)
    if db_user_id:
        db_user = await session.get(User, db_user_id)
        if db_user:
            db_user.report_count += 1
    await session.flush()

    # Update cluster trust/support based on evidence (+ optional vote semantics).
    before_trust = c.trust
    before_status = c.status
    c.support += 1
    c.updated_at = now
    c.expires_at = now + timedelta(hours=2)

    if vote == "confirm":
        c.confirmations += 1
    elif vote == "clear":
        c.clear_votes += 1

    # Recompute trust with stronger evidence weight.
    # Use duplicate/support saturation + net peer confirmations.
    D = min(1.0, c.support / 5.0)
    net_votes = max(0, c.confirmations - c.clear_votes)
    P = min(1.0, net_votes / 3.0)
    evidence_trust = compute_trust(
        image_conf=max(cnn_prob, 0.55),  # real pass-by photo gets a confidence floor
        geo_time=geo_time_score,
        duplicate_support=D,
        peer_confirm=P,
    )
    # Blend to avoid wild swings but ensure evidence increases confidence.
    if vote == "clear":
        # Clear vote with evidence reduces trust more decisively.
        c.trust = max(0.0, min(1.0, (c.trust * 0.55) + (evidence_trust * 0.15)))
        if should_resolve(c.status, c.trust, c.updated_at, c.clear_votes, c.confirmations):
            c.status = "RESOLVED"
            c.trust = max(0.0, round(c.trust * 0.4, 3))
            clat_c, clon_c = coarsen_coordinates(clat, clon)
            c.geom = f"SRID=4326;POINT({clon_c} {clat_c})"
            clat, clon = clat_c, clon_c
        else:
            c.status = lifecycle_status(c.trust)
    else:
        c.trust = max(c.trust, min(1.0, (c.trust * 0.6) + (evidence_trust * 0.4) + 0.05))
        c.status = lifecycle_status(c.trust)

    session.add(
        HazardAuditLog(
            cluster_id=c.id,
            stage="evidence",
            details={
                "report_id": report.id,
                "image_url": report.image_url,
                "cnn_prob": round(cnn_prob, 3),
                "geo_time_score": geo_time_score,
                "distance_m": round(dist_m, 1),
                "vote": vote,
                "trust_before": round(before_trust, 3),
                "trust_after": round(c.trust, 3),
                "status_before": before_status,
                "status_after": c.status,
                "support": c.support,
            },
        )
    )
    await session.commit()
    await session.refresh(c)
    await session.refresh(report)

    from app.main import manager
    await manager.broadcast(
        {
            "type": "hazard_alert",
            "cluster_id": c.id,
            "edge_id": c.edge_id,
            "status": c.status,
            "trust": round(c.trust, 3),
            "severity": c.severity,
            "obstacle_type": c.obstacle_type,
            "support": c.support,
            "confirmations": c.confirmations,
            "clear_votes": c.clear_votes,
            "lat": clat,
            "lon": clon,
            "updated_at": now.isoformat(),
        }
    )

    return {
        "ok": True,
        "cluster_id": c.id,
        "report_id": report.id,
        "image_url": report.image_url,
        "status": c.status,
        "trust": round(c.trust, 3),
        "support": c.support,
        "confirmations": c.confirmations,
        "clear_votes": c.clear_votes,
    }
