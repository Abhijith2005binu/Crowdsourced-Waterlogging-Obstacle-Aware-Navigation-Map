const BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";
const REFRESH_ENDPOINT = "/auth/refresh";
const TOKEN_KEY = "srp_token";
const REFRESH_TOKEN_KEY = "srp_refresh_token";

export type AuthTokens = { access_token: string; refresh_token: string; token_type: string };
export type UserProfile = { id: number; pseudonym: string; email: string | null; role: string };

export function uploadAssetUrl(path: string | null | undefined): string | null {
  if (!path) return null;
  if (path.startsWith("http")) return path;
  return `${BASE_URL}${path.startsWith("/") ? "" : "/"}${path}`;
}

let isRefreshing = false;
let refreshPromise: Promise<string | null> | null = null;

/**
 * Get stored access token
 */
function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

/**
 * Get stored refresh token
 */
function getRefreshToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(REFRESH_TOKEN_KEY);
}

/**
 * Store tokens
 */
function setTokens(accessToken: string, refreshToken: string): void {
  if (typeof window === "undefined") return;
  localStorage.setItem(TOKEN_KEY, accessToken);
  localStorage.setItem(REFRESH_TOKEN_KEY, refreshToken);
}

/**
 * Clear tokens (logout)
 */
function clearTokens(): void {
  if (typeof window === "undefined") return;
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(REFRESH_TOKEN_KEY);
}

/**
 * Attempt to refresh the access token using the refresh token
 */
async function refreshAccessToken(): Promise<string | null> {
  if (isRefreshing && refreshPromise) {
    return refreshPromise;
  }

  isRefreshing = true;
  const refreshToken = getRefreshToken();

  if (!refreshToken) {
    isRefreshing = false;
    return null;
  }

  refreshPromise = (async () => {
    try {
      const res = await fetch(`${BASE_URL}${REFRESH_ENDPOINT}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });

      if (!res.ok) {
        clearTokens();
        return null;
      }

      const data = await res.json();
      const newAccessToken = data.access_token;
      const newRefreshToken = data.refresh_token || refreshToken;

      if (newAccessToken) {
        setTokens(newAccessToken, newRefreshToken);
      }

      return newAccessToken || null;
    } catch {
      clearTokens();
      return null;
    } finally {
      isRefreshing = false;
      refreshPromise = null;
    }
  })();

  return refreshPromise;
}

/**
 * Core request function with auth, retry on 401, and timeout
 */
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

  const token = getToken();
  if (token && !headers["Authorization"]) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 30000);

  try {
    const res = await fetch(`${BASE_URL}${input}`, {
      ...init,
      headers,
      signal: controller.signal,
    });

    // Token expired - try to refresh once
    if (res.status === 401) {
      const newToken = await refreshAccessToken();
      if (newToken) {
        headers["Authorization"] = `Bearer ${newToken}`;
        return request(input, { ...init, headers }); // retry once
      }
      // Refresh failed - clear tokens and let caller handle
      clearTokens();
    }

    clearTimeout(timeoutId);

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
  } catch (err) {
    clearTimeout(timeoutId);
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error("Request timed out");
    }
    throw err;
  }
}

/**
 * Helper to parse JSON response
 */
async function json<T>(res: Response): Promise<T> {
  return (await res.json()) as T;
}

/**
 * API client
 */
export const api = {
  // ---- Health ----
  health: () => request("/health").then((r) => json(r)),
  healthLive: () => request("/health/live").then((r) => json(r)),
  healthReady: () => request("/health/ready").then((r) => json(r)),

  // ---- Auth ----
  register: (body: {
    email: string;
    password: string;
    pseudonym: string;
    dpdp_consent: boolean;
  }) =>
    request("/auth/register", {
      method: "POST",
      body: JSON.stringify(body),
    }).then((r) => json<AuthTokens>(r)),

  login: (body: { email: string; password: string }) =>
    request("/auth/login", {
      method: "POST",
      body: JSON.stringify(body),
    }).then((r) => json<AuthTokens>(r)),

  loginGoogle: (body: { id_token: string; dpdp_consent?: boolean }) =>
    request("/auth/google", {
      method: "POST",
      body: JSON.stringify(body),
    }).then((r) => json(r)),

  refresh: () =>
    request("/auth/refresh", {
      method: "POST",
      body: JSON.stringify({ refresh_token: getRefreshToken() }),
    }).then((r) => json(r)),

  logout: () =>
    request("/auth/logout", {
      method: "POST",
      body: JSON.stringify({ refresh_token: getRefreshToken() }),
    }).then((r) => {
      clearTokens();
      return json(r);
    }),

  me: () => request("/auth/me").then((r) => json<UserProfile>(r)),

  // ---- Reports ----
  submitReport: (form: FormData) =>
    request("/api/v1/reports", { method: "POST", body: form }).then((r) =>
      json(r)
    ),

  // ---- Hazards ----
  nearbyHazards: (
    lat: number,
    lon: number,
    radiusM = 3000,
    includeUnverified = true
  ): Promise<Hazard[]> =>
    request(
      `/api/v1/hazards/nearby?lat=${lat}&lon=${lon}&radius_m=${radiusM}&include_unverified=${includeUnverified}`
    ).then((r) => json(r)),

  hazardDetail: (clusterId: number): Promise<HazardDetail> =>
    request(`/api/v1/hazards/${clusterId}`).then((r) => json(r)),

  voteHazard: (clusterId: number, vote: "confirm" | "clear") =>
    request(`/api/v1/hazards/${clusterId}/vote`, {
      method: "POST",
      body: JSON.stringify({ vote }),
    }).then((r) => json(r)),

  submitHazardEvidence: (clusterId: number, form: FormData) =>
    request(`/api/v1/hazards/${clusterId}/evidence`, {
      method: "POST",
      body: form,
    }).then((r) => json(r)),

  // ---- Routing ----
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
    ).then((r) => json(r)),

  // ---- Predictions ----
  futureRisk: (
    lat: number,
    lon: number,
    horizonHours = 3,
    rainfallMm?: number
  ): Promise<{ future_risk_probability?: number; basis?: "trained_model" | "fallback_formula"; rainfall_source?: string; [key: string]: any }> =>
    request(
      `/api/v1/predictions/future?lat=${lat}&lon=${lon}&horizon_hours=${horizonHours}${rainfallMm == null ? "" : `&rainfall_mm=${rainfallMm}`}`
    ).then((r) => json(r)),

  futureHeatmap: (
    lat: number,
    lon: number,
    horizonHours = 3,
    radiusM = 2000,
    options?: { scope?: "local" | "kerala"; stepDeg?: number; maxPoints?: number }
  ): Promise<GeoJSON.FeatureCollection> =>
    request(
      `/api/v1/predictions/heatmap?lat=${lat}&lon=${lon}&horizon_hours=${horizonHours}&radius_m=${radiusM}` +
        `&scope=${options?.scope ?? "local"}` +
        `${options?.stepDeg == null ? "" : `&step_deg=${options.stepDeg}`}` +
        `${options?.maxPoints == null ? "" : `&max_points=${options.maxPoints}`}`
    ).then((r) => json(r)),

  // ---- Demo / Drill ----
  simulateDrill: (
    lat: number,
    lon: number,
    severity = "knee-deep"
  ): Promise<{ lat: number; lon: number; [key: string]: any }> =>
    request(
      `/api/v1/demo/simulate-drill?lat=${lat}&lon=${lon}&severity=${encodeURIComponent(severity)}`,
      { method: "POST" }
    ).then((r) => json(r)),

  // ---- Moderator ----
  moderatorQueue: () =>
    request("/api/v1/moderator/queue").then((r) => json(r)),

  moderatorDecide: (clusterId: number, action: "approve" | "reject") =>
    request(`/api/v1/moderator/${clusterId}/decide`, {
      method: "POST",
      body: JSON.stringify({ action }),
    }).then((r) => json(r)),

  // ---- Token (legacy) ----
  issueToken: (userId: string, pseudonym = "anonymous") =>
    request("/auth/token", {
      method: "POST",
      body: JSON.stringify({ user_id: userId, pseudonym }),
    }).then((r) => json(r)),
};

// ---- Types ----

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
  source?: string;
  risk_cost?: number;
  proactive?: boolean;
  proactive_applied?: boolean;
  forecast_basis?: "trained_model" | "fallback_formula" | null;
  forecast_risk_probability?: number | null;
  alternatives_considered?: number;
  steps?: string[];
};

export type RouteResponse = {
  fastest: RouteResult;
  safest: RouteResult;
  penalty_multiplier: number;
  proactive?: boolean;
  proactive_applied?: boolean;
  rainfall_mm?: number;
  rainfall_source?: string;
};

// Export auth helpers for use in components
export { getToken, getRefreshToken, setTokens, clearTokens, isRefreshing };
