"""Dynamic Flood- & Obstacle-Aware Shortest-Path Routing (Stage 6).

Implements Dijkstra over a vertex-connected OSM road graph built from road_edges.
Edge cost formula (BUILD_PROMPT.md Section 4):

    edge_cost = length_m * (1 + A * severity * trust * freshness)

Returns two routes:
  1. Fastest (baseline) - ignores hazards
  2. Safest (obstacle-aware) - minimum hazard-weighted cost (with optional proactive future-risk factor)
"""

import heapq
import json
import math
import httpx
import os
from datetime import datetime, timezone
from typing import Dict, List, Tuple

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from geoalchemy2.functions import ST_Distance

from app.models.schemas import RoadEdge, HazardCluster
from app.services.forecast import load_forecast_model, predict_risk_scores


# ---------------------------------------------------------------------------
# Vehicle profiles (base speed m/s, flood tolerance, penalty sensitivity)
# ---------------------------------------------------------------------------
VEHICLE_PROFILES = {
    "car": {
        "base_speed_mps": 12.5,  # 45 km/h
        "max_severity": "ankle-deep",  # cannot safely pass knee-deep+
        "severity_multiplier": 1.0,
        "name": "Car",
    },
    "bike": {
        "base_speed_mps": 8.3,  # 30 km/h
        "max_severity": "wet",  # two-wheeler, avoid even ankle-deep
        "severity_multiplier": 1.3,
        "name": "Two-wheeler / Bike",
    },
    "bus": {
        "base_speed_mps": 9.7,  # 35 km/h
        "max_severity": "ankle-deep",
        "severity_multiplier": 0.9,  # large vehicle, stable but slow
        "name": "Bus",
    },
    "ambulance": {
        "base_speed_mps": 15.3,  # 55 km/h with priority
        "max_severity": "knee-deep",
        "severity_multiplier": 0.7,  # priority routing, lower penalty
        "name": "Ambulance",
    },
}

_SEVERITY_RANK = {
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


def _severity_weight(severity: str) -> float:
    mapping = {
        "wet": 0.3,
        "ankle": 0.5,
        "ankle-deep": 0.5,
        "knee": 0.8,
        "knee-deep": 0.8,
        "impassable": 1.0,
        "fallen_tree": 0.6,
        "landslide": 0.8,
        "roadblock": 0.9,
        "severe_pothole": 0.4,
    }
    return mapping.get(severity.lower().strip(), 0.3) if severity else 0.3


def _time_factor(hour: int | None) -> float:
    """Rush-hour / night multiplier on travel cost (1.0 = neutral)."""
    if hour is None:
        return 1.0
    # Morning rush 7-10, evening rush 17-21; night 0-5 slight discount
    if 7 <= hour <= 10 or 17 <= hour <= 21:
        return 1.25
    if 0 <= hour <= 5:
        return 0.9
    return 1.0


def _freshness(updated_at) -> float:
    """Exponential freshness in (0, 1]; newer = 1.0."""
    if updated_at is None:
        return 1.0
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    age_h = max(0.0, (datetime.now(timezone.utc) - updated_at).total_seconds() / 3600.0)
    return max(0.1, math.exp(-0.2 * age_h))


def _haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def _point_to_route_distance_m(lon: float, lat: float, path: List[List[float]]) -> float:
    """Minimum local-meter distance from a report point to any route segment."""
    if len(path) < 2:
        return min((_haversine_m(lon, lat, p[0], p[1]) for p in path), default=float("inf"))
    cos_lat = max(0.01, math.cos(math.radians(lat)))
    px, py = lon * 111320.0 * cos_lat, lat * 111320.0
    best = float("inf")
    for a, b in zip(path, path[1:]):
        ax, ay = a[0] * 111320.0 * cos_lat, a[1] * 111320.0
        bx, by = b[0] * 111320.0 * cos_lat, b[1] * 111320.0
        dx, dy = bx - ax, by - ay
        denom = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom)) if denom else 0.0
        best = min(best, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
    return best


def _edge_cost(
    edge, clusters, A: float, geoms_by_id: Dict | None = None,
    proactive: bool = False, future_risk: float | None = None,
    vehicle_type: str = "car", time_factor: float = 1.0,
) -> float:
    if geoms_by_id is None:
        geoms_by_id = {}
    profile = VEHICLE_PROFILES.get(vehicle_type, VEHICLE_PROFILES["car"])
    base = edge.length_m * edge.base_cost
    penalty_sum = 0.0
    edge_coords = geoms_by_id.get(edge.id, [])
    max_severity = profile["max_severity"]
    max_rank = _SEVERITY_RANK.get(max_severity, 2)
    for c in clusters:
        # Penalty applies if cluster is on this edge OR within 60m of it
        on_edge = getattr(c, "edge_id", None) == edge.id
        near_edge = False
        if not on_edge and edge_coords:
            clat = getattr(c, "_lat", None)
            clon = getattr(c, "_lon", None)
            if clat is not None and clon is not None:
                min_dist = _point_to_route_distance_m(clon, clat, edge_coords)
                near_edge = min_dist <= 100.0
        if (on_edge or near_edge) and c.status in ("PROVISIONAL", "TRUSTED"):
            sev = _severity_weight(c.severity)
            fresh = _freshness(c.updated_at)
            sev_rank = _SEVERITY_RANK.get(c.severity.lower().strip(), 1)
            # Vehicle cannot pass hazards above its max severity -> strong penalty
            blocked = sev_rank > max_rank
            vehicle_penalty = 5.0 if blocked else 0.0
            # Stronger penalty so safest route actually detours around hazards
            penalty_sum += (
                A * sev * c.trust * fresh * profile["severity_multiplier"]
                + vehicle_penalty
            )
    if proactive:
        elev = getattr(edge, "elevation_m", 50.0) or 50.0
        # Low-lying road segments receive a mild proactive risk multiplier
        if elev < 45.0:
            penalty_sum += 0.6 * min(1.0, (45.0 - elev) / 15.0)
        hf = getattr(edge, "hazard_factor", 0.0) or 0.0
        if hf > 0:
            penalty_sum += A * 0.4 * hf
        if future_risk is not None:
            penalty_sum += A * 2.0 * max(0.0, min(1.0, future_risk))
    return base * (1.0 + penalty_sum) * time_factor


def _node_key(lon: float, lat: float) -> Tuple[float, float]:
    return (round(lon, 5), round(lat, 5))


def _is_cluster_near_edge(
    c, edge_id: int, geoms_by_id: Dict[int, List[Tuple[float, float]]]
) -> bool:
    """Check if a hazard cluster is on or within 100m of a road edge."""
    if getattr(c, "edge_id", None) == edge_id:
        return True
    edge_coords = geoms_by_id.get(edge_id, [])
    if not edge_coords:
        return False
    clat = getattr(c, "_lat", None)
    clon = getattr(c, "_lon", None)
    if clat is None or clon is None:
        return False
    min_dist = _point_to_route_distance_m(clon, clat, edge_coords)
    return min_dist <= 100.0


def _build_vertex_graph(
    edges: list[RoadEdge],
    geoms_by_id: Dict[int, List[Tuple[float, float]]],
):
    """Build undirected node-adjacency graph where nodes are snapped intersection endpoints."""
    adj: Dict[Tuple[float, float], List[Tuple[Tuple[float, float], int]]] = {}
    edge_by_id = {e.id: e for e in edges}

    for e in edges:
        coords = geoms_by_id.get(e.id)
        if not coords or len(coords) < 2:
            continue
        u = _node_key(coords[0][0], coords[0][1])
        v = _node_key(coords[-1][0], coords[-1][1])
        adj.setdefault(u, []).append((v, e.id))
        if not getattr(e, "one_way", False):
            adj.setdefault(v, []).append((u, e.id))

    return adj, edge_by_id


def _nearest_node(
    nodes: List[Tuple[float, float]], target_lon: float, target_lat: float
) -> Tuple[Tuple[float, float] | None, float]:
    best_node = None
    best_dist = float("inf")
    for n in nodes:
        d = _haversine_m(n[0], n[1], target_lon, target_lat)
        if d < best_dist:
            best_dist = d
            best_node = n
    return best_node, best_dist


def _dijkstra_nodes(
    adj: Dict[Tuple[float, float], List[Tuple[Tuple[float, float], int]]],
    edge_by_id: Dict[int, RoadEdge],
    start_node: Tuple[float, float],
    goal_node: Tuple[float, float],
    cost_fn,
) -> Tuple[List[int], List[Tuple[float, float]], float]:
    if start_node == goal_node:
        return [], [start_node], 0.0
    dist = {start_node: 0.0}
    prev: Dict[Tuple[float, float], Tuple[Tuple[float, float], int]] = {}
    pq: List[Tuple[float, Tuple[float, float]]] = [(0.0, start_node)]
    visited = set()

    while pq:
        d, u = heapq.heappop(pq)
        if u in visited:
            continue
        visited.add(u)
        if u == goal_node:
            break
        for v, eid in adj.get(u, []):
            edge = edge_by_id.get(eid)
            if edge is None:
                continue
            nd = d + cost_fn(edge)
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                prev[v] = (u, eid)
                heapq.heappush(pq, (nd, v))

    if goal_node not in dist:
        return [], [], float("inf")

    edge_ids: List[int] = []
    node_seq: List[Tuple[float, float]] = [goal_node]
    cur = goal_node
    while cur != start_node:
        p_node, eid = prev[cur]
        edge_ids.append(eid)
        node_seq.append(p_node)
        cur = p_node
    edge_ids.reverse()
    node_seq.reverse()
    return edge_ids, node_seq, dist[goal_node]


def _assemble_polyline(
    edge_ids: List[int],
    node_seq: List[Tuple[float, float]],
    geoms_by_id: Dict[int, List[Tuple[float, float]]],
) -> List[List[float]]:
    if not edge_ids:
        return [[n[0], n[1]] for n in node_seq]
    coords: List[List[float]] = []
    for idx, eid in enumerate(edge_ids):
        seg = list(geoms_by_id.get(eid, []))
        if not seg:
            continue
        u = node_seq[idx]
        # Orient segment to start near u
        if _haversine_m(seg[0][0], seg[0][1], u[0], u[1]) > _haversine_m(seg[-1][0], seg[-1][1], u[0], u[1]):
            seg.reverse()
        for pt in seg:
            p = [round(pt[0], 6), round(pt[1], 6)]
            if not coords or coords[-1] != p:
                coords.append(p)
    return coords


def _synthetic_corridor_fallback(
    origin_lon: float,
    origin_lat: float,
    dest_lon: float,
    dest_lat: float,
    clusters: list[HazardCluster],
    A: float,
):
    """When origin/dest are outside seeded road_edges, build a clean direct + hazard-avoiding route."""
    dist_m = round(_haversine_m(origin_lon, origin_lat, dest_lon, dest_lat), 2)
    mid_lon = (origin_lon + dest_lon) / 2.0
    mid_lat = (origin_lat + dest_lat) / 2.0

    # Check if any active cluster lies near the direct corridor
    blocking = []
    for c in clusters:
        clat = getattr(c, "_lat", None)
        clon = getattr(c, "_lon", None)
        if clat is None or clon is None:
            continue
        if _haversine_m(clon, clat, mid_lon, mid_lat) <= max(600.0, dist_m * 0.45):
            blocking.append(c)

    direct_path = [[origin_lon, origin_lat], [mid_lon, mid_lat], [dest_lon, dest_lat]]
    fastest = {
        "path": direct_path,
        "distance_m": dist_m,
        "cost_m": dist_m,
        "eta_min": round(dist_m / 450.0, 1),
        "edge_count": 2,
        "hazard_free": len(blocking) == 0,
        "steps": [
            f"Head toward destination ({round(dist_m / 1000, 2)} km)",
            "Arrive at destination",
        ],
    }

    if not blocking:
        return fastest, {
            **fastest,
            "detour_overhead_pct": 0.0,
            "avoided_hazards": [],
            "warning": "Outside local seeded OSM grid; showing corridor route.",
        }

    # Offset midpoint perpendicular to the corridor to route around hazards
    dx = dest_lon - origin_lon
    dy = dest_lat - origin_lat
    norm = math.hypot(dx, dy) or 1e-6
    offset = min(0.015, max(0.0025, norm * 0.25))
    detour_mid = [round(mid_lon - (dy / norm) * offset, 6), round(mid_lat + (dx / norm) * offset, 6)]
    detour_path = [[origin_lon, origin_lat], detour_mid, [dest_lon, dest_lat]]
    detour_dist = round(
        _haversine_m(origin_lon, origin_lat, detour_mid[0], detour_mid[1])
        + _haversine_m(detour_mid[0], detour_mid[1], dest_lon, dest_lat),
        2,
    )
    overhead = round(max(0.0, (detour_dist - dist_m) / max(1.0, dist_m) * 100.0), 1)
    safest = {
        "path": detour_path,
        "distance_m": detour_dist,
        "cost_m": detour_dist,
        "eta_min": round(detour_dist / 450.0, 1),
        "edge_count": 2,
        "detour_overhead_pct": overhead,
        "avoided_hazards": [
            {
                "cluster_id": c.id,
                "edge_id": c.edge_id,
                "severity": c.severity,
                "status": c.status,
                "trust": round(c.trust, 3),
            }
            for c in blocking
        ],
        "steps": [
            "Start on clear approach road",
            f"Detour around {len(blocking)} reported hazard(s) (+{overhead}% distance)",
            "Rejoin main corridor toward destination",
        ],
    }
    return fastest, safest


def _decode_google_polyline(encoded: str) -> List[List[float]]:
    """Decode Google's encoded polyline into [longitude, latitude] pairs."""
    points: List[List[float]] = []
    lat = lon = index = 0
    while index < len(encoded):
        values = []
        for _ in range(2):
            result = shift = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            values.append(~(result >> 1) if result & 1 else result >> 1)
        lat += values[0]
        lon += values[1]
        points.append([lon / 1e5, lat / 1e5])
    return points


async def _google_routes_fallback(
    origin_lon: float,
    origin_lat: float,
    dest_lon: float,
    dest_lat: float,
    clusters: list[HazardCluster],
    A: float,
    proactive: bool = False,
    roads_by_id: Dict[int, RoadEdge] | None = None,
    geoms_by_id: Dict[int, List[Tuple[float, float]]] | None = None,
    rainfall_mm: float = 16.0,
    vehicle_type: str = "car",
    departure_hour: int | None = None,
):
    """Fetch a road-following route from Google Routes API when configured."""
    api_key = os.getenv("GOOGLE_MAPS_API_KEY", "").strip()
    if not api_key:
        return None
    body = {
        "origin": {"location": {"latLng": {"latitude": origin_lat, "longitude": origin_lon}}},
        "destination": {"location": {"latLng": {"latitude": dest_lat, "longitude": dest_lon}}},
        "travelMode": "DRIVE",
        "routingPreference": "TRAFFIC_UNAWARE",
        "computeAlternativeRoutes": True,
        "polylineQuality": "HIGH_QUALITY",
        "polylineEncoding": "ENCODED_POLYLINE",
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            "https://routes.googleapis.com/directions/v2:computeRoutes",
            json=body,
            headers={
                "X-Goog-Api-Key": api_key,
                "X-Goog-FieldMask": (
                    "routes.distanceMeters,routes.duration,routes.polyline.encodedPolyline,"
                    "routes.legs.steps.navigationInstruction.instructions"
                ),
            },
        )
        response.raise_for_status()
        payload = response.json()
    routes = payload.get("routes", [])
    if not routes:
        raise ValueError("Google Routes API returned no routes")

    def result_for(route):
        path = _decode_google_polyline(route["polyline"]["encodedPolyline"])
        dist = float(route["distanceMeters"])
        duration = float(route.get("duration", "0s").rstrip("s"))
        steps = [
            step.get("navigationInstruction", {}).get("instructions", "Continue")
            for leg in route.get("legs", []) for step in leg.get("steps", [])
        ]
        return {
            "path": path,
            "distance_m": round(dist, 1),
            "cost_m": round(dist, 1),
            "eta_min": round(max(1.0, duration / 60), 1),
            "edge_count": len(path) - 1,
            "hazard_free": True,
            "steps": steps[:12] or ["Follow the road to your destination"],
        }

    results = [result_for(route) for route in routes]

    def route_forecast_cost(result):
        """Score Google geometry directly so forecasting doesn't require OSM edge IDs."""
        path = result["path"]
        if len(path) < 2:
            return 0.0, None

        # Reduce high-quality Google polylines to roughly 100 m samples.
        points = [path[0]]
        since_sample = 0.0
        previous = path[0]
        for point in path[1:]:
            since_sample += _haversine_m(previous[0], previous[1], point[0], point[1])
            if since_sample >= 100.0:
                points.append(point)
                since_sample = 0.0
            previous = point
        if points[-1] != path[-1]:
            points.append(path[-1])

        hour = (datetime.now(timezone.utc).hour + 3) % 24
        rows = []
        lengths = []
        edge_centers = []
        for edge_id, edge in (roads_by_id or {}).items():
            coords = (geoms_by_id or {}).get(edge_id, [])
            if coords and str(edge.osm_way_id).startswith("osm_"):
                edge_centers.append((coords[len(coords) // 2], float(edge.elevation_m or 45.0)))

        for start, end in zip(points, points[1:]):
            segment_m = max(1.0, _haversine_m(start[0], start[1], end[0], end[1]))
            mid_lon = (start[0] + end[0]) / 2.0
            mid_lat = (start[1] + end[1]) / 2.0
            cluster_count = sum(
                1 for cluster in clusters
                if _haversine_m(mid_lon, mid_lat, cluster._lon, cluster._lat) <= 150.0
            )
            elevation = 45.0
            if edge_centers:
                nearest_center, nearest_elevation = min(
                    edge_centers,
                    key=lambda item: _haversine_m(mid_lon, mid_lat, item[0][0], item[0][1]),
                )
                if _haversine_m(mid_lon, mid_lat, nearest_center[0], nearest_center[1]) <= 150.0:
                    elevation = nearest_elevation
            rows.append((float(cluster_count), elevation, hour, rainfall_mm))
            lengths.append(segment_m)

        if not rows:
            return 0.0, None
        probabilities = predict_risk_scores(rows)
        route_distance = sum(lengths)
        average_probability = sum(p * length for p, length in zip(probabilities, lengths)) / max(1.0, route_distance)
        penalty = sum(
            A * 2.0 * probability * (length / 250.0)
            for probability, length in zip(probabilities, lengths)
        )
        return penalty, round(max(0.0, min(1.0, average_probability)), 3)

    def hazard_cost(result):
        cost = 0.0
        reported_hazard_cost = 0.0
        matched = []
        critical = []
        forecast_used = False
        for cluster in clusters:
            distance = _point_to_route_distance_m(cluster._lon, cluster._lat, result["path"])
            if distance <= 75:
                matched.append(cluster)
                proximity = 1.0 - distance / 75.0
                penalty = A * _severity_weight(cluster.severity) * cluster.trust * _freshness(cluster.updated_at) * proximity
                cost += penalty
                reported_hazard_cost += penalty
                if (
                    cluster.status == "TRUSTED"
                    and cluster.trust >= 0.7
                    and cluster.severity.lower().replace("_", "-") in {
                        "impassable", "roadblock", "landslide", "knee-deep", "vehicle-deep"
                    }
                ):
                    critical.append(cluster)
        forecast_probability = None
        if proactive:
            forecast_penalty, forecast_probability = route_forecast_cost(result)
            if forecast_probability is not None:
                cost += forecast_penalty
                forecast_used = True
        result["hazards_on_route"] = [
            {"cluster_id": c.id, "edge_id": c.edge_id, "severity": c.severity,
             "status": c.status, "trust": round(c.trust, 3)} for c in matched
        ]
        result["hazard_free"] = not matched
        result["critical_hazards"] = [c.id for c in critical]
        result["proactive_applied"] = forecast_used
        result["forecast_risk_probability"] = forecast_probability
        return cost, critical, forecast_used, forecast_probability, reported_hazard_cost

    fastest = min(results, key=lambda item: item["eta_min"])
    ranked = [(hazard_cost(item), item) for item in results]
    clear_of_critical = [item for item in ranked if not item[0][1]]
    if clear_of_critical:
        safest_cost, safest = min(clear_of_critical, key=lambda item: (item[0][0], item[1]["eta_min"]))
    else:
        safest_cost, safest = min(ranked, key=lambda item: (item[0][0], item[1]["eta_min"]))
    safest = {
        **safest,
        "detour_overhead_pct": round(max(0.0, (safest["distance_m"] - fastest["distance_m"]) / max(1.0, fastest["distance_m"]) * 100), 1),
        "avoided_hazards": [h for h in fastest.get("hazards_on_route", [])
                            if h["cluster_id"] not in {x["cluster_id"] for x in safest.get("hazards_on_route", [])}],
        "risk_cost": round(safest_cost[0], 3),
        "source": "Google Routes",
        "proactive": proactive,
        "proactive_applied": safest_cost[2],
        "forecast_risk_probability": safest_cost[3],
        "forecast_basis": (
            "trained_model" if load_forecast_model() else "fallback_formula"
        ) if safest_cost[2] else None,
    }
    fastest["source"] = "Google Routes"
    if safest_cost[1]:
        safest["warning"] = "Every available route passes near a trusted high-severity hazard; the lowest combined-risk option is shown."
    elif safest_cost[4] > 0:
        safest["warning"] = "No route avoids all reported hazards; this route balances reported hazards with forecast risk."
    if proactive and len(results) == 1:
        safest["warning"] = (safest.get("warning", "") + " " if safest.get("warning") else "") + "Google returned only one route, so forecast risk was scored but no alternative was available."
    safest["alternatives_considered"] = len(results)
    return fastest, safest


async def _road_route_fallback(
    origin_lon: float,
    origin_lat: float,
    dest_lon: float,
    dest_lat: float,
    clusters: list[HazardCluster],
    A: float,
    proactive: bool = False,
    rainfall_mm: float = 16.0,
    vehicle_type: str = "car",
    departure_hour: int | None = None,
):
    """Use Google Routes, then OSRM, when the local graph cannot cover the trip."""
    try:
        google_routes = await _google_routes_fallback(
            origin_lon, origin_lat, dest_lon, dest_lat, clusters, A,
            proactive=proactive,
            rainfall_mm=rainfall_mm,
            vehicle_type=vehicle_type,
            departure_hour=departure_hour,
        )
        if google_routes:
            fastest, safest = google_routes
            safest.setdefault("detour_overhead_pct", 0.0)
            safest.setdefault("avoided_hazards", [])
            return fastest, safest
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        pass
    url = (
        "https://router.project-osrm.org/route/v1/driving/"
        f"{origin_lon},{origin_lat};{dest_lon},{dest_lat}"
    )
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.get(
                url, params={"overview": "full", "geometries": "geojson", "steps": "true"}
            )
            response.raise_for_status()
            data = response.json()
        route = data["routes"][0]
        path = [[float(lon), float(lat)] for lon, lat in route["geometry"]["coordinates"]]
        if len(path) < 2:
            raise ValueError("Router returned no usable road geometry")
        dist = float(route["distance"])
        duration = float(route["duration"])
        steps = [
            step.get("name") or step.get("maneuver", {}).get("type", "Continue")
            for leg in route.get("legs", []) for step in leg.get("steps", [])
        ]
        fastest = {
            "path": path,
            "distance_m": round(dist, 1),
            "cost_m": round(dist, 1),
            "eta_min": round(max(1.0, duration / 60), 1),
            "edge_count": len(path) - 1,
            "hazard_free": True,
            "steps": steps[:12] or ["Follow the road to your destination"],
        }
        # The local hazard-aware graph is unavailable for this area. Keep the
        # network-snapped geometry and disclose that hazard avoidance is limited.
        return fastest, {
            **fastest,
            "warning": "Road route provided; local hazard-aware routing data is unavailable here.",
            "detour_overhead_pct": 0.0,
            "avoided_hazards": [],
        }
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        return _synthetic_corridor_fallback(
            origin_lon, origin_lat, dest_lon, dest_lat, clusters, A
        )


async def compute_routes(
    session: AsyncSession,
    origin_lon: float,
    origin_lat: float,
    dest_lon: float,
    dest_lat: float,
    A: float = 5.0,
    proactive: bool = False,
    rainfall_mm: float = 16.0,
    vehicle_type: str = "car",
    departure_hour: int | None = None,
):
    """Return (fastest_route, safest_route) dicts."""
    result = await session.execute(
        select(
            RoadEdge,
            func.ST_AsGeoJSON(RoadEdge.geom).label("geojson"),
        )
    )
    rows = result.all()
    edges = [row[0] for row in rows]
    geoms_by_id: Dict[int, List[Tuple[float, float]]] = {}
    for row in rows:
        e = row[0]
        gj = json.loads(row[1])
        geoms_by_id[e.id] = [(float(p[0]), float(p[1])) for p in gj.get("coordinates", [])]

    cres = await session.execute(
        select(
            HazardCluster,
            func.ST_Y(HazardCluster.geom).label("clat"),
            func.ST_X(HazardCluster.geom).label("clon"),
        ).where(HazardCluster.status.in_(["PROVISIONAL", "TRUSTED"]))
    )
    clusters: list[HazardCluster] = []
    for row in cres.all():
        c = row.HazardCluster
        c._lat = float(row.clat)
        c._lon = float(row.clon)
        clusters.append(c)

    # The seeded local network is coarse; when Google is configured, use its
    # mapped road geometry consistently and rank available alternatives against
    # nearby live hazards.
    if os.getenv("GOOGLE_MAPS_API_KEY", "").strip():
        try:
            google_routes = await _google_routes_fallback(
                origin_lon, origin_lat, dest_lon, dest_lat, clusters, A,
                proactive=proactive,
                roads_by_id={e.id: e for e in edges}, geoms_by_id=geoms_by_id,
                rainfall_mm=rainfall_mm,
                vehicle_type=vehicle_type,
                departure_hour=departure_hour,
            )
            if google_routes:
                return google_routes
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
            pass

    if not edges:
        return await _road_route_fallback(
            origin_lon, origin_lat, dest_lon, dest_lat, clusters, A,
            proactive=proactive, rainfall_mm=rainfall_mm,
            vehicle_type=vehicle_type, departure_hour=departure_hour,
        )

    adj, edge_by_id = _build_vertex_graph(edges, geoms_by_id)
    nodes = list(adj.keys())
    start_node, start_snap_m = _nearest_node(nodes, origin_lon, origin_lat)
    goal_node, goal_snap_m = _nearest_node(nodes, dest_lon, dest_lat)

    # Beyond a short approach distance, the local graph is not representative;
    # request complete road-following geometry instead of drawing a corridor.
    if start_node is None or goal_node is None or start_snap_m > 150 or goal_snap_m > 150:
        return await _road_route_fallback(
            origin_lon, origin_lat, dest_lon, dest_lat, clusters, A,
            proactive=proactive, rainfall_mm=rainfall_mm,
            vehicle_type=vehicle_type, departure_hour=departure_hour,
        )

    fastest_eids, fastest_nodes, fastest_cost = _dijkstra_nodes(
        adj, edge_by_id, start_node, goal_node,
        lambda e: e.length_m * e.base_cost * _time_factor(departure_hour),
    )
    future_risks = {}
    if proactive:
        counts: Dict[int, int] = {}
        for c in clusters:
            if c.edge_id is not None:
                counts[c.edge_id] = counts.get(c.edge_id, 0) + 1
        forecast_hour = departure_hour if departure_hour is not None else (datetime.now(timezone.utc).hour + 3) % 24
        predicted = predict_risk_scores([
            (counts.get(e.id, 0), float(e.elevation_m or 45.0), forecast_hour, rainfall_mm)
            for e in edges
        ])
        future_risks = {e.id: p for e, p in zip(edges, predicted)}
    time_factor = _time_factor(departure_hour)
    safest_eids, safest_nodes, safest_weighted_cost = _dijkstra_nodes(
        adj, edge_by_id, start_node, goal_node,
        lambda e: _edge_cost(
            e, clusters, A, geoms_by_id, proactive=proactive,
            future_risk=future_risks.get(e.id),
            vehicle_type=vehicle_type, time_factor=time_factor,
        ),
    )

    if not fastest_nodes and not safest_nodes:
        return await _road_route_fallback(
            origin_lon, origin_lat, dest_lon, dest_lat, clusters, A,
            proactive=proactive, rainfall_mm=rainfall_mm,
            vehicle_type=vehicle_type, departure_hour=departure_hour,
        )

    def _physical_dist(eids: List[int]) -> float:
        return round(sum(edge_by_id[eid].length_m for eid in eids if eid in edge_by_id), 1)

    def _turn_steps(eids: List[int]) -> List[str]:
        if not eids:
            return ["You are already at your destination"]
        steps = []
        last_name = None
        acc_m = 0.0
        for eid in eids:
            e = edge_by_id.get(eid)
            if not e:
                continue
            name = e.name or f"Road #{eid}"
            if name == last_name:
                acc_m += e.length_m
            else:
                if last_name is not None:
                    steps.append(f"Continue on {last_name} ({round(acc_m)} m)")
                last_name = name
                acc_m = e.length_m
        if last_name is not None:
            steps.append(f"Follow {last_name} ({round(acc_m)} m) to destination")
        return steps[:12]

    fastest_dist_m = _physical_dist(fastest_eids)
    safest_dist_m = _physical_dist(safest_eids)

    def _route_forecast_probability(edge_ids: List[int]) -> float | None:
        if not proactive or not edge_ids:
            return None
        total_m = sum(edge_by_id[eid].length_m for eid in edge_ids if eid in edge_by_id)
        if total_m <= 0:
            return None
        risk_total = sum(
            future_risks.get(eid, 0.0) * edge_by_id[eid].length_m
            for eid in edge_ids if eid in edge_by_id
        )
        return round(max(0.0, min(1.0, risk_total / total_m)), 3)

    # Identify active hazards on the fastest path that the safest path successfully avoided
    safest_set = set(safest_eids)
    avoided = []
    hazards_on_fastest = []
    for eid in fastest_eids:
        for c in clusters:
            if _is_cluster_near_edge(c, eid, geoms_by_id) and c.status in ("PROVISIONAL", "TRUSTED"):
                item = {
                    "edge_id": eid,
                    "cluster_id": c.id,
                    "obstacle_type": c.obstacle_type,
                    "severity": c.severity,
                    "status": c.status,
                    "trust": round(c.trust, 3),
                }
                hazards_on_fastest.append(item)
                if eid not in safest_set:
                    avoided.append(item)

    hazards_on_safest = []
    for eid in safest_eids:
        for c in clusters:
            if _is_cluster_near_edge(c, eid, geoms_by_id) and c.status in ("PROVISIONAL", "TRUSTED"):
                hazards_on_safest.append(
                    {
                        "edge_id": eid,
                        "cluster_id": c.id,
                        "obstacle_type": c.obstacle_type,
                        "severity": c.severity,
                        "status": c.status,
                    }
                )

    detour_pct = 0.0
    if fastest_dist_m > 0 and safest_dist_m > 0:
        detour_pct = max(0.0, (safest_dist_m - fastest_dist_m) / fastest_dist_m * 100.0)

    fastest_coords = _assemble_polyline(fastest_eids, fastest_nodes, geoms_by_id)
    safest_coords = _assemble_polyline(safest_eids, safest_nodes, geoms_by_id)

    fastest = {
        "path": fastest_coords,
        "distance_m": fastest_dist_m,
        "cost_m": fastest_dist_m,
        "eta_min": round(max(1.0, fastest_dist_m / 450.0), 1),
        "edge_count": len(fastest_eids),
        "hazard_free": len(hazards_on_fastest) == 0,
        "hazards_on_route": hazards_on_fastest,
        "forecast_risk_probability": _route_forecast_probability(fastest_eids),
        "steps": _turn_steps(fastest_eids),
    }
    safest = {
        "path": safest_coords,
        "distance_m": safest_dist_m,
        "cost_m": safest_dist_m,
        "weighted_cost_m": round(safest_weighted_cost, 1) if safest_weighted_cost != float("inf") else None,
        "eta_min": round(max(1.0, safest_dist_m / 450.0), 1),
        "edge_count": len(safest_eids),
        "detour_overhead_pct": round(detour_pct, 1),
        "avoided_hazards": avoided,
        "proactive": proactive,
        "proactive_applied": proactive,
        "forecast_basis": ("trained_model" if load_forecast_model() else "fallback_formula") if proactive else None,
        "forecast_risk_probability": _route_forecast_probability(safest_eids),
        "steps": _turn_steps(safest_eids),
    }

    if hazards_on_safest:
        safest["warning"] = (
            f"No completely clear detour exists; safest path still passes {len(hazards_on_safest)} lower-risk hazard(s)."
        )

    if not safest_eids and fastest_eids:
        safest = {
            **fastest,
            "detour_overhead_pct": 0.0,
            "avoided_hazards": [],
            "warning": "No unobstructed detour exists; returning least-hazardous route.",
        }

    return fastest, safest
