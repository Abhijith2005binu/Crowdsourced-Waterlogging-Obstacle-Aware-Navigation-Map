"""Spatial-Temporal Clustering (Stage 4).

Merges reports within ~50 meters and 30 minutes into a unified hazard_clusters
entity using PostGIS geometry coordinates and ST_ClusterDBSCAN support.
"""

import math
from datetime import datetime, timezone, timedelta

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, text

from app.models.schemas import Report, HazardCluster, HazardAuditLog
from app.services.trust_engine import compute_trust, lifecycle_status

CLUSTER_DIST_M = 50.0          # ~50 meters
CLUSTER_WINDOW_MIN = 30        # 30 minutes


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def _within_window(t1: datetime, t2: datetime) -> bool:
    if t1.tzinfo is None:
        t1 = t1.replace(tzinfo=timezone.utc)
    if t2.tzinfo is None:
        t2 = t2.replace(tzinfo=timezone.utc)
    return abs((t1 - t2).total_seconds()) <= CLUSTER_WINDOW_MIN * 60


def _severity_rank(sev: str) -> int:
    order = {
        "wet": 1,
        "ankle": 2,
        "ankle-deep": 2,
        "severe_pothole": 2,
        "fallen_tree": 3,
        "knee": 4,
        "knee-deep": 4,
        "landslide": 4,
        "roadblock": 5,
        "impassable": 6,
    }
    return order.get(sev, 1)


async def cluster_reports(
    session: AsyncSession,
    report: Report,
    lat: float,
    lon: float,
    trust: float,
    status: str,
) -> HazardCluster:
    """Find an existing cluster within distance + time window, or create a new one.

    Increments support count on merge. Returns the (existing or new) cluster.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=CLUSTER_WINDOW_MIN * 2)
    stmt = select(
        HazardCluster,
        func.ST_Y(HazardCluster.geom).label("clat"),
        func.ST_X(HazardCluster.geom).label("clon"),
    ).where(
        HazardCluster.obstacle_type == report.obstacle_type,
        HazardCluster.updated_at >= cutoff,
        HazardCluster.status != "RESOLVED",
    )
    result = await session.execute(stmt)
    candidates = result.all()

    best = None
    best_dist = float("inf")
    for row in candidates:
        c = row.HazardCluster
        clat = float(row.clat)
        clon = float(row.clon)
        dist = haversine_m(lat, lon, clat, clon)
        if not _within_window(report.taken_at, c.updated_at or report.taken_at):
            continue
        if dist < best_dist and dist <= CLUSTER_DIST_M:
            best = c
            best_dist = dist

    if best is not None:
        best.support += 1
        best.updated_at = datetime.now(timezone.utc)
        if _severity_rank(report.reported_severity) > _severity_rank(best.severity):
            best.severity = report.reported_severity

        # Recompute trust with growing duplicate support (saturates at 5 reports)
        D = min(1.0, best.support / 5.0)
        net_votes = max(0, best.confirmations - best.clear_votes)
        P = min(1.0, net_votes / 4.0)
        new_trust = compute_trust(
            image_conf=report.cnn_prob,
            geo_time=report.geo_time_score,
            duplicate_support=D,
            peer_confirm=P,
        )
        best.trust = max(best.trust, new_trust)
        best.status = lifecycle_status(best.trust)
        best.expires_at = datetime.now(timezone.utc) + timedelta(hours=2)
        session.add(best)
        await session.flush()

        audit = HazardAuditLog(
            cluster_id=best.id,
            stage="cluster",
            details={
                "merged_report_id": report.id,
                "support": best.support,
                "dist_m": round(best_dist, 1),
                "new_trust": round(best.trust, 3),
                "status": best.status,
            },
        )
        session.add(audit)
        await session.commit()
        await session.refresh(best)
        return best

    # Create a new cluster
    now = datetime.now(timezone.utc)
    cluster = HazardCluster(
        edge_id=report.edge_id,
        geom=f"SRID=4326;POINT({lon} {lat})",
        obstacle_type=report.obstacle_type,
        support=1,
        trust=trust,
        severity=report.reported_severity,
        status=status,
        confirmations=0,
        clear_votes=0,
        updated_at=now,
        expires_at=now + timedelta(hours=2),
    )
    session.add(cluster)
    await session.flush()

    audit = HazardAuditLog(
        cluster_id=cluster.id,
        stage="cluster",
        details={
            "seed_report_id": report.id,
            "support": 1,
            "trust": round(trust, 3),
            "status": status,
        },
    )
    session.add(audit)
    await session.commit()
    await session.refresh(cluster)
    return cluster


async def run_postgis_dbscan(session: AsyncSession, eps_m: float = CLUSTER_DIST_M):
    """Run native PostGIS ST_ClusterDBSCAN over recent reports."""
    eps_deg = eps_m / 111320.0
    sql = text(
        """
        SELECT id, ST_ClusterDBSCAN(geom, :eps_deg, 1) OVER () AS cluster_id
        FROM reports
        WHERE created_at >= NOW() - INTERVAL '24 hours'
        """
    )
    result = await session.execute(sql, {"eps_deg": eps_deg})
    return result.all()
