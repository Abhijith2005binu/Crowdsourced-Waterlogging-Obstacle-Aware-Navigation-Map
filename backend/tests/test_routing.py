"""Unit tests for dynamic edge-cost routing (BUILD_PROMPT.md Section 4).

Includes pure-function unit tests plus API-level route-calculation tests that
exercise POST /api/v1/route through the ASGI test client.
"""

from app.models.schemas import RoadEdge
from app.services.routing import (
    _severity_weight,
    _freshness,
    _edge_cost,
    _build_vertex_graph,
    _dijkstra_nodes,
    _assemble_polyline,
    _node_key,
)


def test_severity_mapping():
    assert _severity_weight("wet") == 0.3
    assert _severity_weight("ankle") == 0.5
    assert _severity_weight("ankle-deep") == 0.5
    assert _severity_weight("knee") == 0.8
    assert _severity_weight("knee-deep") == 0.8
    assert _severity_weight("impassable") == 1.0


def test_freshness_in_range():
    f = _freshness(None)
    assert 0.0 < f <= 1.0


def test_edge_cost_increases_with_hazard():
    class Edge:
        id = 1
        length_m = 100.0
        base_cost = 1.0
        elevation_m = 50.0
        hazard_factor = 0.0

    class Cluster:
        edge_id = 1
        status = "TRUSTED"
        severity = "knee"
        trust = 1.0
        updated_at = None

    base = _edge_cost(Edge(), [], 5.0)
    with_hazard = _edge_cost(Edge(), [Cluster()], 5.0)
    assert with_hazard > base


def test_edge_cost_formula_matches_spec():
    # edge_cost = length * (1 + A * severity * trust * freshness)
    class Edge:
        id = 2
        length_m = 1000.0
        base_cost = 1.0
        elevation_m = 50.0
        hazard_factor = 0.0

    class Cluster:
        edge_id = 2
        status = "TRUSTED"
        severity = "impassable"
        trust = 1.0
        updated_at = None

    A = 5.0
    expected = 1000.0 * (1 + A * 1.0 * 1.0 * 1.0)
    assert abs(_edge_cost(Edge(), [Cluster()], A) - expected) < 1e-6


def test_proactive_increases_low_elevation_cost():
    class LowEdge:
        id = 3
        length_m = 200.0
        base_cost = 1.0
        elevation_m = 30.0
        hazard_factor = 0.0

    normal = _edge_cost(LowEdge(), [], 5.0, proactive=False)
    proactive = _edge_cost(LowEdge(), [], 5.0, proactive=True)
    assert proactive > normal


def test_connected_graph_detours_around_flooded_edge():
    class Edge:
        def __init__(self, eid, length_m):
            self.id = eid
            self.length_m = length_m
            self.base_cost = 1.0
            self.elevation_m = 50.0
            self.hazard_factor = 0.0

    # Square loop: (0,0)->(1,0) [direct flooded] vs (0,0)->(0,1)->(1,1)->(1,0) [detour]
    edges = [Edge(1, 100.0), Edge(2, 100.0), Edge(3, 100.0), Edge(4, 100.0)]
    geoms = {
        1: [(76.63000, 8.91000), (76.63100, 8.91000)],
        2: [(76.63000, 8.91000), (76.63000, 8.91100)],
        3: [(76.63000, 8.91100), (76.63100, 8.91100)],
        4: [(76.63100, 8.91100), (76.63100, 8.91000)],
    }

    class Cluster:
        edge_id = 1
        status = "TRUSTED"
        severity = "knee-deep"
        trust = 0.9
        updated_at = None

    adj, edge_by_id = _build_vertex_graph(edges, geoms)
    start = _node_key(76.63000, 8.91000)
    goal = _node_key(76.63100, 8.91000)

    fastest_eids, _, _ = _dijkstra_nodes(adj, edge_by_id, start, goal, lambda e: e.length_m)
    safest_eids, safest_nodes, _ = _dijkstra_nodes(
        adj, edge_by_id, start, goal, lambda e: _edge_cost(e, [Cluster()], 5.0)
    )
    assert fastest_eids == [1]
    assert safest_eids == [2, 3, 4]
    coords = _assemble_polyline(safest_eids, safest_nodes, geoms)
    assert len(coords) == 4


# ---------------------------------------------------------------------------
# API-level route calculation tests (POST /api/v1/route)
# ---------------------------------------------------------------------------


async def test_route_calculation_valid_coordinates(client, session):
    """With a seeded road edge, /api/v1/route returns fastest + safest routes."""
    session.add(
        RoadEdge(
            osm_way_id="way-1",
            name="Main St",
            geom="SRID=4326;LINESTRING(76.63 8.91, 76.631 8.91)",
            length_m=100.0,
            base_cost=1.0,
            elevation_m=50.0,
            hazard_factor=0.0,
        )
    )
    await session.flush()

    resp = await client.post(
        "/api/v1/route",
        params={
            "origin_lat": 8.91,
            "origin_lon": 76.63,
            "dest_lat": 8.91,
            "dest_lon": 76.631,
            "penalty_multiplier": 5.0,
            "proactive": False,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) >= {"fastest", "safest", "penalty_multiplier", "proactive"}
    assert body["penalty_multiplier"] == 5.0
    assert body["fastest"]["edge_count"] >= 1
    assert body["safest"]["edge_count"] >= 1
    assert len(body["fastest"]["path"]) >= 2
    assert len(body["safest"]["path"]) >= 2


async def test_route_calculation_no_road_network(client):
    """With no road edges in the DB, the endpoint degrades to a corridor route
    instead of erroring."""
    resp = await client.post(
        "/api/v1/route",
        params={
            "origin_lat": 8.91,
            "origin_lon": 76.63,
            "dest_lat": 8.92,
            "dest_lon": 76.64,
            "penalty_multiplier": 5.0,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) >= {"fastest", "safest"}
    assert len(body["fastest"]["path"]) >= 2
    assert len(body["safest"]["path"]) >= 2
    assert body["fastest"]["distance_m"] > 0

