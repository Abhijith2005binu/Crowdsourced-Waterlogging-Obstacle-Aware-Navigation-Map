const BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

export function uploadAssetUrl(path: string | null | undefined): string | null {
  if (!path) return null;
  if (path.startsWith("http")) return path;
  return `${BASE_URL}${path.startsWith("/") ? "" : "/"}${path}`;
}

async function request(
  input: RequestInfo | URL,
  init: RequestInit = {}
): Promise<Response> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...((init.headers as Record<string, string>) || {}),
  };
  const isFormData = init.body instanceof FormData;
  if (!isFormData) {
    headers["Content-Type"] = "application/json";
  }
  const token = typeof window !== "undefined" ? localStorage.getItem("srp_token") : null;
  if (token && !headers["Authorization"]) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const res = await fetch(`${BASE_URL}${input}`, {
    ...init,
    headers,
  });
  if (!res.ok) {
    let detail = "";
    try {
      const json = await res.json();
      detail = json.detail || JSON.stringify(json);
    } catch {
      // ignore
    }
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return res;
}

export const api = {
  health: () => request("/health").then((r) => r.json()),

  submitReport: (form: FormData) =>
    request("/api/v1/reports", { method: "POST", body: form }).then((r) => r.json()),

  nearbyHazards: (
    lat: number,
    lon: number,
    radiusM = 3000,
    includeUnverified = true
  ): Promise<Hazard[]> =>
    request(
      `/api/v1/hazards/nearby?lat=${lat}&lon=${lon}&radius_m=${radiusM}&include_unverified=${includeUnverified}`
    ).then((r) => r.json()),

  hazardDetail: (clusterId: number): Promise<HazardDetail> =>
    request(`/api/v1/hazards/${clusterId}`).then((r) => r.json()),

  voteHazard: (clusterId: number, vote: "confirm" | "clear") =>
    request(`/api/v1/hazards/${clusterId}/vote`, {
      method: "POST",
      body: JSON.stringify({ vote }),
    }).then((r) => r.json()),

  route: (
    originLat: number,
    originLon: number,
    destLat: number,
    destLon: number,
    penaltyMultiplier = 5,
    proactive = false
  ): Promise<RouteResponse> =>
    request(
      `/api/v1/route?origin_lat=${originLat}&origin_lon=${originLon}&dest_lat=${destLat}&dest_lon=${destLon}&penalty_multiplier=${penaltyMultiplier}&proactive=${proactive}`,
      { method: "POST" }
    ).then((r) => r.json()),

  futureRisk: (lat: number, lon: number, horizonHours = 3, rainfallMm = 14) =>
    request(
      `/api/v1/predictions/future?lat=${lat}&lon=${lon}&horizon_hours=${horizonHours}&rainfall_mm=${rainfallMm}`
    ).then((r) => r.json()),

  futureHeatmap: (lat: number, lon: number, horizonHours = 3, radiusM = 2000) =>
    request(
      `/api/v1/predictions/heatmap?lat=${lat}&lon=${lon}&horizon_hours=${horizonHours}&radius_m=${radiusM}`
    ).then((r) => r.json()),

  simulateDrill: (lat: number, lon: number, severity = "knee-deep") =>
    request(
      `/api/v1/demo/simulate-drill?lat=${lat}&lon=${lon}&severity=${encodeURIComponent(severity)}`,
      { method: "POST" }
    ).then((r) => r.json()),

  moderatorQueue: () => request("/api/v1/moderator/queue").then((r) => r.json()),

  moderatorDecide: (clusterId: number, action: "approve" | "reject") =>
    request(`/api/v1/moderator/${clusterId}/decide`, {
      method: "POST",
      body: JSON.stringify({ action }),
    }).then((r) => r.json()),

  issueToken: (userId: string, pseudonym = "anonymous") =>
    request("/auth/token", {
      method: "POST",
      body: JSON.stringify({ user_id: userId, pseudonym }),
    }).then((r) => r.json()),
};

export type Hazard = {
  id: number;
  edge_id?: number | null;
  lat: number;
  lon: number;
  distance_m?: number;
  obstacle_type: string;
  severity: string;
  status: string;
  trust: number;
  fresh_trust?: number;
  support: number;
  confirmations?: number;
  clear_votes?: number;
  updated_at?: string | null;
};

export type HazardDetail = Hazard & {
  evidence: Array<{
    report_id: number;
    image_url: string | null;
    cnn_prob: number;
    geo_time_score: number;
    reported_severity: string;
    taken_at: string | null;
  }>;
  audit_logs: Array<{
    stage: string;
    details: Record<string, any>;
    created_at: string | null;
  }>;
};

export type RouteResult = {
  path: [number, number][]; // [lon, lat]
  distance_m?: number;
  cost_m: number;
  weighted_cost_m?: number | null;
  eta_min?: number;
  edge_count: number;
  detour_overhead_pct?: number;
  avoided_hazards?: Array<any>;
  hazards_on_route?: Array<any>;
  warning?: string;
  hazard_free?: boolean;
  steps?: string[];
};

export type RouteResponse = {
  fastest: RouteResult;
  safest: RouteResult;
  penalty_multiplier: number;
  proactive?: boolean;
};
