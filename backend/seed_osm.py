"""Seed script: import a connected OpenStreetMap road network into road_edges
and seed historical waterlogging hotspots.

Seeds intersection-to-intersection road segments so Dijkstra routing finds
real detours around flooded stretches. Supports Kollam (TKMCE) and Kottayam.
"""

import argparse
import math
import os
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, func, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.models.schemas import Base, RoadEdge, HazardCluster


def _haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def _interpolate_points(lon1: float, lat1: float, lon2: float, lat2: float, step_m: float = 10.0) -> list[tuple[float, float]]:
    """Interpolate intermediate points along a line segment at regular meter intervals (10m for high precision)."""
    dist = _haversine_m(lon1, lat1, lon2, lat2)
    if dist < step_m:
        return [(lon1, lat1), (lon2, lat2)]
    n = max(2, int(dist / step_m))
    points = []
    for i in range(n + 1):
        t = i / n
        lon = lon1 + (lon2 - lon1) * t
        lat = lat1 + (lat2 - lat1) * t
        points.append((lon, lat))
    return points


def _linestring_from_points(points: list[tuple[float, float]]) -> str:
    pts = ", ".join(f"{lon} {lat}" for lon, lat in points)
    return f"SRID=4326;LINESTRING({pts})"


def _synthetic_grid(
    center_lat: float,
    center_lon: float,
    prefix: str = "syn",
    size_m: int = 1200,
    spacing_m: int = 120,
    base_elevation: float = 48.0,
) -> list[RoadEdge]:
    """Build a connected, intersection-split rectangular road grid."""
    edges: list[RoadEdge] = []
    deg_per_m_lat = 1.0 / 111320.0
    deg_per_m_lon = 1.0 / (111320.0 * math.cos(math.radians(center_lat)))
    half = size_m / 2.0
    n = int(size_m / spacing_m) + 1

    lats = [center_lat + (-half + i * spacing_m) * deg_per_m_lat for i in range(n)]
    lons = [center_lon + (-half + i * spacing_m) * deg_per_m_lon for i in range(n)]

    eid = 0
    # Horizontal segments between consecutive intersections
    for r_idx, lat in enumerate(lats):
        for c_idx in range(n - 1):
            lon1, lon2 = lons[c_idx], lons[c_idx + 1]
            elev = base_elevation - 3.5 if (r_idx == n // 2 or c_idx == n // 2) else base_elevation
            pts = _interpolate_points(lon1, lat, lon2, lat)
            edges.append(
                RoadEdge(
                    osm_way_id=f"{prefix}_h_{eid}",
                    name=f"Cross St {r_idx + 1}-{c_idx + 1}",
                    geom=_linestring_from_points(pts),
                    length_m=float(spacing_m),
                    base_cost=1.0,
                    elevation_m=elev,
                    hazard_factor=0.0,
                )
            )
            eid += 1

    # Vertical segments between consecutive intersections
    for c_idx, lon in enumerate(lons):
        for r_idx in range(n - 1):
            lat1, lat2 = lats[r_idx], lats[r_idx + 1]
            elev = base_elevation - 3.5 if (r_idx == n // 2 or c_idx == n // 2) else base_elevation
            pts = _interpolate_points(lon, lat1, lon, lat2)
            edges.append(
                RoadEdge(
                    osm_way_id=f"{prefix}_v_{eid}",
                    name=f"Main Ave {c_idx + 1}-{r_idx + 1}",
                    geom=_linestring_from_points(pts),
                    length_m=float(spacing_m),
                    base_cost=1.0,
                    elevation_m=elev,
                    hazard_factor=0.0,
                )
            )
            eid += 1

    return edges


async def _snap_edge_id(session: AsyncSession, lat: float, lon: float) -> int | None:
    pt = func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326)
    res = await session.execute(
        select(RoadEdge.id).order_by(func.ST_Distance(RoadEdge.geom, pt)).limit(1)
    )
    return res.scalar_one_or_none()


async def seed(place: str | list[str] | None, dist_m: int, use_synthetic: bool):
    DATABASE_URL = os.getenv(
        "DATABASE_URL", "postgresql+asyncpg://srp:srp_password@localhost:5432/srp"
    )
    if DATABASE_URL.startswith("postgresql+psycopg2://"):
        DATABASE_URL = DATABASE_URL.replace("postgresql+psycopg2://", "postgresql+asyncpg://")
    elif DATABASE_URL.startswith("postgresql+psycopg://"):
        DATABASE_URL = DATABASE_URL.replace("postgresql+psycopg://", "postgresql+asyncpg://")
    elif DATABASE_URL.startswith("postgresql://"):
        DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://")
    engine = create_async_engine(DATABASE_URL, echo=False)
    async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        existing = (await session.execute(select(RoadEdge.id, RoadEdge.osm_way_id))).all()
        existing_ids = {way_id for _, way_id in existing}
        network_was_empty = not existing
        if use_synthetic and not network_was_empty:
            print("[seed] road network already exists; leaving all stored data untouched")
            return

        edges: list[RoadEdge] = []
        places = [place] if isinstance(place, str) else (place or [])
        if not use_synthetic and places:
            try:
                import osmnx as ox
                for place_name in places:
                    print(f"[seed] fetching OSM for {place_name} ({dist_m}m)")
                    graph = ox.graph_from_address(
                        place_name, dist=dist_m, dist_type="bbox", network_type="drive",
                        simplify=True, retain_all=True,
                    )
                    nodes = {nid: (data["x"], data["y"]) for nid, data in graph.nodes(data=True)}
                    for idx, (u, v, k, data) in enumerate(graph.edges(keys=True, data=True)):
                        way_id = f"osm_{u}_{v}_{k}"
                        if way_id in existing_ids:
                            continue
                        geom = data.get("geometry")
                        if geom is not None and hasattr(geom, "coords"):
                            coords = list(geom.coords)
                        elif u in nodes and v in nodes:
                            coords = [nodes[u], nodes[v]]
                        else:
                            continue
                        if len(coords) < 2:
                            continue
                        pts = ", ".join(f"{x} {y}" for x, y in coords)
                        raw_name = data.get("name")
                        if isinstance(raw_name, list):
                            raw_name = raw_name[0]
                        edges.append(
                            RoadEdge(
                                osm_way_id=way_id,
                                name=str(raw_name or f"Road {idx}"),
                                geom=f"SRID=4326;LINESTRING({pts})",
                                length_m=float(data.get("length", 80.0)) or 80.0,
                                base_cost=1.0,
                                elevation_m=float(data.get("elevation", 50.0) or 50.0),
                                hazard_factor=0.0,
                                one_way=bool(data.get("oneway", False)),
                            )
                        )
                        existing_ids.add(way_id)
                print(f"[seed] new OSM edges: {len(edges)}")
            except Exception as exc:
                print(f"[seed] OSM download failed ({exc}); keeping the existing road network")

        if use_synthetic:
            # Explicit demo-only network. Never overwrite a non-empty database.
            kottayam_edges = _synthetic_grid(9.5916, 76.5222, prefix="ktm", size_m=max(dist_m, 1200), spacing_m=120, base_elevation=22.0)
            kollam_edges = _synthetic_grid(8.9142, 76.6320, prefix="klm", size_m=max(dist_m, 1200), spacing_m=120, base_elevation=18.0)
            edges = kottayam_edges + kollam_edges
            print(f"[seed] connected synthetic grids: {len(edges)} edges (Kollam + Kottayam)")

        if edges:
            session.add_all(edges)
            await session.flush()

        # Replace only the old synthetic map edges after mapping their report
        # references to a nearby real OSM edge. Reports/users remain untouched.
        has_osm = any(way_id.startswith("osm_") for way_id in existing_ids) or any(
            edge.osm_way_id.startswith("osm_") for edge in edges
        )
        if has_osm:
            synthetic_filter = "osm_way_id LIKE 'del_%' OR osm_way_id LIKE 'ktm_%' OR osm_way_id LIKE 'klm_%' OR osm_way_id LIKE 'syn_%'"
            for table in ("reports", "hazard_clusters"):
                geom_col = "geom"
                await session.execute(text(f"""
                    UPDATE {table} AS item
                    SET edge_id = (
                        SELECT road.id FROM road_edges AS road
                        WHERE road.osm_way_id LIKE 'osm_%'
                          AND ST_DWithin(road.geom::geography, item.{geom_col}::geography, 75)
                        ORDER BY ST_Distance(road.geom::geography, item.{geom_col}::geography)
                        LIMIT 1
                    )
                    WHERE item.edge_id IN (SELECT id FROM road_edges WHERE {synthetic_filter})
                """))
            await session.execute(text(f"DELETE FROM road_edges WHERE {synthetic_filter}"))

        hotspots = [
            # Kottayam (Town / Kodimatha / Baker Junction)
            (9.5916, 76.5222, "waterlogging", "knee-deep", 0.84, "TRUSTED"),
            (9.5895, 76.5205, "road_obstacle", "fallen_tree", 0.76, "TRUSTED"),
            (9.5940, 76.5240, "waterlogging", "ankle-deep", 0.56, "PROVISIONAL"),
            # Kollam (TKM College area)
            (8.9142, 76.6325, "waterlogging", "knee-deep", 0.86, "TRUSTED"),
            (8.9130, 76.6308, "waterlogging", "ankle-deep", 0.58, "PROVISIONAL"),
        ]
        if use_synthetic:
            now = datetime.now(timezone.utc)
            for lat, lon, otype, sev, trust, status in hotspots:
                edge_id = await _snap_edge_id(session, lat, lon)
                session.add(
                    HazardCluster(
                        edge_id=edge_id,
                        geom=f"SRID=4326;POINT({lon} {lat})",
                        obstacle_type=otype,
                        support=4 if status == "TRUSTED" else 2,
                        trust=trust,
                        severity=sev,
                        status=status,
                        confirmations=3 if status == "TRUSTED" else 1,
                        clear_votes=0,
                        updated_at=now - timedelta(minutes=15),
                        expires_at=now + timedelta(hours=2),
                    )
                )

        await session.commit()
        print("[seed] done")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--place", action="append", default=None, help="OSM place name/address; repeat for multiple areas")
    parser.add_argument("--dist-m", type=int, default=1200, help="Grid / radius in meters")
    parser.add_argument("--synthetic", action="store_true", help="Use synthetic connected grid")
    args = parser.parse_args()
    import asyncio

    asyncio.run(seed(args.place, args.dist_m, args.synthetic))
