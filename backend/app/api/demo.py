"""Interactive Monsoon Drill endpoint for pilot simulation & live rerouting demos."""

from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import SessionDep
from app.models.schemas import HazardAuditLog, HazardCluster, RoadEdge

router = APIRouter()


@router.post("/demo/simulate-drill", summary="Inject a live simulated knee-deep waterlogging drill")
async def simulate_drill(
    session: SessionDep,
    lat: float = Query(28.6139),
    lon: float = Query(77.2090),
    severity: str = Query("knee-deep"),
    obstacle_type: str = Query("waterlogging"),
):
    """Creates/promotes a hazard snapped to the nearest road edge and broadcasts a live WS alert."""
    pt = func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326)
    edge_res = await session.execute(
        select(
            RoadEdge,
            func.ST_Y(func.ST_Centroid(RoadEdge.geom)).label("elat"),
            func.ST_X(func.ST_Centroid(RoadEdge.geom)).label("elon"),
        )
        .order_by(func.ST_Distance(RoadEdge.geom, pt))
        .limit(1)
    )
    edge_row = edge_res.first()
    edge = edge_row[0] if edge_row else None
    target_lat = float(edge_row.elat) if edge_row else lat
    target_lon = float(edge_row.elon) if edge_row else lon

    now = datetime.now(timezone.utc)
    cluster = HazardCluster(
        edge_id=edge.id if edge else None,
        geom=f"SRID=4326;POINT({target_lon} {target_lat})",
        obstacle_type=obstacle_type,
        support=4,
        trust=0.86,
        severity=severity,
        status="TRUSTED",
        confirmations=3,
        clear_votes=0,
        updated_at=now,
        expires_at=now + timedelta(hours=2),
    )
    session.add(cluster)
    await session.flush()

    session.add(
        HazardAuditLog(
            cluster_id=cluster.id,
            stage="simulate_drill",
            details={
                "edge_id": cluster.edge_id,
                "road_name": edge.name if edge else "Simulated Road",
                "severity": severity,
                "trust": 0.86,
                "status": "TRUSTED",
            },
        )
    )
    await session.commit()
    await session.refresh(cluster)

    from app.main import manager
    await manager.broadcast(
        {
            "type": "hazard_alert",
            "cluster_id": cluster.id,
            "edge_id": cluster.edge_id,
            "status": cluster.status,
            "trust": cluster.trust,
            "severity": cluster.severity,
            "obstacle_type": cluster.obstacle_type,
            "support": c.support if False else cluster.support,
            "lat": target_lat,
            "lon": target_lon,
            "drill": True,
            "updated_at": now.isoformat(),
        }
    )
    # Push alerts to subscribed users in the area
    try:
        from app.api.subscriptions import deliver_push_for_cluster
        await deliver_push_for_cluster(session, cluster, target_lat, target_lon, cluster.status)
    except Exception:
        pass

    return {
        "cluster_id": cluster.id,
        "edge_id": cluster.edge_id,
        "road_name": edge.name if edge else None,
        "lat": target_lat,
        "lon": target_lon,
        "status": cluster.status,
        "trust": cluster.trust,
        "severity": cluster.severity,
    }
