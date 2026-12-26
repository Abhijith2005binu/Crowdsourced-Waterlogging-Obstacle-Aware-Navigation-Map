"use client";

import { useState, useEffect, useCallback, useRef, lazy, Suspense } from "react";
import { AlertTriangle, WifiOff, RefreshCw, ThumbsUp, CheckCircle2 } from "lucide-react";
import type { Hazard, RouteFeature } from "./components/Map3D";
import SearchPanel from "./components/SearchPanel";
import ReportModal from "./components/ReportModal";
import NearbyPanel from "./components/NearbyPanel";
import ForecastToggle from "./components/ForecastToggle";
import AuthDialog from "./components/AuthDialog";
import {
  api,
  clearTokens,
  getToken,
  uploadAssetUrl,
  type HazardDetail,
  type RouteResponse,
} from "./lib/api";
import {
  flushOfflineReports,
  getQueuedReportCount,
  queueOfflineReport,
} from "./lib/offlineQueue";
import { useWebSocket, type HazardAlert } from "./lib/useWebSocket";

const CITIES = {
  kollam: { label: "Kollam (TKMCE)", lat: 8.9142, lon: 76.632 },
  kottayam: { label: "Kottayam", lat: 9.5916, lon: 76.5222 },
};

const Map3D = lazy(() => import("./components/Map3D"));

function parseCoords(text: string): [number, number] | null {
  const parts = text.split(",").map((s) => parseFloat(s.trim()));
  if (parts.length === 2 && Number.isFinite(parts[0]) && Number.isFinite(parts[1])) {
    return [parts[0], parts[1]];
  }
  return null;
}

function bearingBetween(p1: [number, number], p2: [number, number]): number {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const toDeg = (r: number) => (r * 180) / Math.PI;
  const lon1 = toRad(p1[0]);
  const lat1 = toRad(p1[1]);
  const lon2 = toRad(p2[0]);
  const lat2 = toRad(p2[1]);
  const y = Math.sin(lon2 - lon1) * Math.cos(lat2);
  const x = Math.cos(lat1) * Math.sin(lat2) - Math.sin(lat1) * Math.cos(lat2) * Math.cos(lon2 - lon1);
  return (toDeg(Math.atan2(y, x)) + 360) % 360;
}

function haversineMeters(a: [number, number], b: [number, number]): number {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(b[1] - a[1]);
  const dLon = toRad(b[0] - a[0]);
  const lat1 = toRad(a[1]);
  const lat2 = toRad(b[1]);
  const value = Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
  return 6371000 * 2 * Math.atan2(Math.sqrt(value), Math.sqrt(1 - value));
}

/** Given a distance traveled along a polyline, interpolate the [lon, lat] position and bearing. */
function interpolateOnRoute(
  distanceTraveled: number,
  coords: [number, number][],
  cumulative: number[],
  total: number
): { pos: [number, number]; bearing: number } {
  if (coords.length < 2 || distanceTraveled >= total) {
    return { pos: coords[coords.length - 1], bearing: 0 };
  }
  let segIndex = 0;
  for (let i = 0; i < cumulative.length - 1; i++) {
    if (distanceTraveled >= cumulative[i] && distanceTraveled < cumulative[i + 1]) {
      segIndex = i;
      break;
    }
  }
  const segStart = cumulative[segIndex];
  const segEnd = cumulative[segIndex + 1];
  const segLen = segEnd - segStart;
  const t = segLen === 0 ? 0 : (distanceTraveled - segStart) / segLen;
  const p1 = coords[segIndex];
  const p2 = coords[segIndex + 1];
  const lon = p1[0] + (p2[0] - p1[0]) * t;
  const lat = p1[1] + (p2[1] - p1[1]) * t;
  const bearing = bearingBetween([lon, lat], p2);
  return { pos: [lon, lat], bearing };
}

export default function App() {
  const [city, setCity] = useState<"kollam" | "kottayam">("kollam");
  const [mapCenter, setMapCenter] = useState({ lat: 8.9142, lon: 76.632 });
  const [flyToTarget, setFlyToTarget] = useState<{
    lat: number;
    lon: number;
    zoom?: number;
    ts: number;
  } | null>(null);

  const [radiusM, setRadiusM] = useState(3000);
  const [hazards, setHazards] = useState<Hazard[]>([]);
  const [routes, setRoutes] = useState<RouteFeature[]>([]);
  const [routeResult, setRouteResult] = useState<RouteResponse | null>(null);

  const [originText, setOriginText] = useState("8.91100, 76.62850");
  const [destText, setDestText] = useState("8.91750, 76.63550");
  const [penaltyA, setPenaltyA] = useState(5);
  const [proactive, setProactive] = useState(false);

  const [selectedHazard, setSelectedHazard] = useState<Hazard | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<HazardDetail | null>(null);
  const [approachPrompt, setApproachPrompt] = useState<Hazard | null>(null);
  const [evidenceFile, setEvidenceFile] = useState<File | null>(null);
  const [evidenceBusy, setEvidenceBusy] = useState(false);

  const [reportOpen, setReportOpen] = useState(false);
  const [reportCoords, setReportCoords] = useState<{ lat: number; lon: number } | null>(null);
  const [pickMode, setPickMode] = useState<"origin" | "destination" | "report" | null>(null);

  const [forecastOn, setForecastOn] = useState(false);
  const [showHeatmap, setShowHeatmap] = useState(false);
  const [heatmapScope, setHeatmapScope] = useState<"local" | "kerala">("kerala");
  const [heatmapData, setHeatmapData] = useState<GeoJSON.FeatureCollection | null>(null);
  const [risk, setRisk] = useState<number | null>(null);
  const [riskBasis, setRiskBasis] = useState<string | null>(null);
  const [rainfallSource, setRainfallSource] = useState<string | null>(null);

  const [driving, setDriving] = useState(false);
  const [simulationEnabled, setSimulationEnabled] = useState(false);
  const [simulationPos, setSimulationPos] = useState<[number, number] | null>(null); // [lon, lat]
  const [simulationBearing, setSimulationBearing] = useState(0);
  const [simulationSpeed, setSimulationSpeed] = useState(12); // m/s (~43 km/h)
  const [liveBanner, setLiveBanner] = useState<string | null>(null);
  const [queuedCount, setQueuedCount] = useState(0);
  const [authDialogOpen, setAuthDialogOpen] = useState(false);
  const [accountName, setAccountName] = useState<string | null>(null);

  const activeRouteCoordsRef = useRef<{
    oLat: number;
    oLon: number;
    dLat: number;
    dLon: number;
  } | null>(null);
  const hazardRequestIdRef = useRef(0);
  const simIntervalRef = useRef<number | null>(null);
  const simDistanceRef = useRef(0);
  const simRouteCoordsRef = useRef<[number, number][]>([]);
  const simCumulativeDistRef = useRef<number[]>([]);
  const simTotalDistRef = useRef(0);
  const promptedHazardIdsRef = useRef<Set<number>>(new Set());
  const lastDrivePosRef = useRef<{ lat: number; lon: number } | null>(null);

  useEffect(() => {
    if (!getToken()) return;
    api.me()
      .then((profile) => setAccountName(profile.pseudonym || profile.email))
      .catch(() => { clearTokens(); setAccountName(null); });
  }, []);

  const refreshHazards = useCallback(
    async (lat = mapCenter.lat, lon = mapCenter.lon, rad = radiusM) => {
      const requestId = ++hazardRequestIdRef.current;
      try {
        const data = await api.nearbyHazards(lat, lon, rad, true);
        if (requestId === hazardRequestIdRef.current) setHazards(data);
      } catch (e) {
        console.warn("Failed to fetch nearby hazards", e);
      }
    },
    [mapCenter.lat, mapCenter.lon, radiusM]
  );

  useEffect(() => {
    const timer = window.setTimeout(() => {
      refreshHazards(mapCenter.lat, mapCenter.lon, radiusM);
    }, 300);
    return () => {
      window.clearTimeout(timer);
      hazardRequestIdRef.current += 1;
    };
  }, [mapCenter.lat, mapCenter.lon, radiusM, refreshHazards]);

  // Offline queue sync & listener
  const syncOffline = useCallback(async () => {
    const flushed = await flushOfflineReports();
    const count = await getQueuedReportCount();
    setQueuedCount(count);
    if (flushed > 0) {
      setLiveBanner(`Synced ${flushed} queued offline report(s) to server.`);
      refreshHazards();
    }
  }, [refreshHazards]);

  useEffect(() => {
    getQueuedReportCount().then(setQueuedCount);
    window.addEventListener("online", syncOffline);
    const swHandler = (event: MessageEvent) => {
      if (event.data?.type === "FLUSH_OFFLINE_REPORTS") syncOffline();
    };
    navigator.serviceWorker?.addEventListener("message", swHandler);
    return () => {
      window.removeEventListener("online", syncOffline);
      navigator.serviceWorker?.removeEventListener("message", swHandler);
    };
  }, [syncOffline]);

  const handleCalculateRoute = useCallback(
    async (oLat: number, oLon: number, dLat: number, dLon: number) => {
      activeRouteCoordsRef.current = { oLat, oLon, dLat, dLon };
      const data = await api.route(oLat, oLon, dLat, dLon, penaltyA, proactive);
      setRouteResult(data);
      setRoutes([
        {
          id: "Fastest",
          coords: data.fastest?.path || [],
          cost_m: data.fastest?.distance_m ?? data.fastest?.cost_m ?? 0,
          label: "Fastest",
        },
        {
          id: "Safest",
          coords: data.safest?.path || [],
          cost_m: data.safest?.distance_m ?? data.safest?.cost_m ?? 0,
          label: "Safest",
        },
      ]);
    },
    [penaltyA, proactive]
  );

  const handleOffRoute = useCallback(
    (lat: number, lon: number) => {
      const active = activeRouteCoordsRef.current;
      if (!active) return;
      setOriginText(`${lat.toFixed(5)}, ${lon.toFixed(5)}`);
      handleCalculateRoute(lat, lon, active.dLat, active.dLon).catch((error) => {
        setLiveBanner(`Could not recalculate from your location: ${(error as Error).message}`);
      });
    },
    [handleCalculateRoute]
  );

  const handleDrivePosition = useCallback((lat: number, lon: number) => {
    lastDrivePosRef.current = { lat, lon };
    if (!driving && !simulationEnabled) return;
    let nearest: { hazard: Hazard; distance: number } | null = null;
    for (const h of hazards) {
      if (h.status === "RESOLVED") continue;
      const distance = haversineMeters([lon, lat], [h.lon, h.lat]);
      if (distance > 90) continue;
      if (!nearest || distance < nearest.distance) nearest = { hazard: h, distance };
    }
    if (!nearest) return;
    if (promptedHazardIdsRef.current.has(nearest.hazard.id)) return;
    if (selectedHazard?.id === nearest.hazard.id || approachPrompt?.id === nearest.hazard.id) return;
    promptedHazardIdsRef.current.add(nearest.hazard.id);
    setEvidenceFile(null);
    setApproachPrompt(nearest.hazard);
  }, [driving, simulationEnabled, hazards, selectedHazard, approachPrompt]);

  // Recalculate when Proactive Routing toggles while a route is displayed
  useEffect(() => {
    if (activeRouteCoordsRef.current) {
      const { oLat, oLon, dLat, dLon } = activeRouteCoordsRef.current;
      handleCalculateRoute(oLat, oLon, dLat, dLon).catch(() => {});
    }
  }, [proactive, handleCalculateRoute]);

  // Live WebSocket alerts + automatic route redirection
  useWebSocket(
    "web-client",
    (alert: HazardAlert) => {
      setHazards((prev) => {
        const exists = prev.find((h) => h.id === alert.cluster_id);
        if (exists) {
          if (alert.status === "RESOLVED") {
            return prev.filter((h) => h.id !== alert.cluster_id);
          }
          return prev.map((h) =>
            h.id === alert.cluster_id
              ? { ...h, status: alert.status, trust: alert.trust, fresh_trust: alert.trust, support: (alert as any).support ?? h.support }
              : h
          );
        }
        if (alert.status === "RESOLVED") return prev;
        return [
          {
            id: alert.cluster_id,
            lat: alert.lat,
            lon: alert.lon,
            obstacle_type: alert.obstacle_type,
            severity: alert.severity,
            status: alert.status,
            trust: alert.trust,
            fresh_trust: alert.trust,
            support: (alert as any).support ?? 1,
            updated_at: alert.updated_at,
          },
          ...prev,
        ];
      });

      if (alert.status === "TRUSTED" || alert.status === "PROVISIONAL") {
        setLiveBanner(
          `ALERT: ${alert.severity} ${alert.obstacle_type.replace("_", " ")} reported nearby (${alert.status}).${
            activeRouteCoordsRef.current ? " Redirecting safest route…" : ""
          }`
        );
        if (activeRouteCoordsRef.current) {
          const { oLat, oLon, dLat, dLon } = activeRouteCoordsRef.current;
          handleCalculateRoute(oLat, oLon, dLat, dLon).catch(() => {});
        }
      }
    },
    null
  );

  // Toggle auto-drive simulation (moves a vehicle along the safest route without real GPS).
  const handleToggleSimulation = useCallback(() => {
    if (!routeResult?.safest?.path?.length) {
      setLiveBanner("Calculate a route first before starting auto-drive.");
      return;
    }
    const next = !simulationEnabled;
    console.log("[SIM] toggleSimulation", { next, routeHasPath: !!routeResult?.safest?.path?.length });
    setSimulationEnabled(next);
    simDistanceRef.current = 0;
    promptedHazardIdsRef.current.clear();
    setApproachPrompt(null);
    if (next) {
      setDriving(true);
      setLiveBanner("Auto-drive started — simulated vehicle moving along safest route.");
    } else {
      setDriving(false);
      setLiveBanner("Auto-drive stopped.");
    }
  }, [simulationEnabled, driving, routeResult]);

  // Initialize simulated-drive route data when navigation starts.
  useEffect(() => {
    if (!driving || !simulationEnabled || !routeResult?.safest?.path?.length) return;
    const coords: [number, number][] = routeResult.safest.path;
    const cumulative: number[] = [0];
    let total = 0;
    for (let i = 1; i < coords.length; i++) {
      total += haversineMeters(coords[i - 1], coords[i]);
      cumulative.push(total);
    }
    simRouteCoordsRef.current = coords;
    simCumulativeDistRef.current = cumulative;
    simTotalDistRef.current = total;
    simDistanceRef.current = 0;
    console.log("[SIM] init route", { coords: coords.length, totalMeters: total, startPos: coords[0] });
    setSimulationPos(coords[0]);
    setSimulationBearing(bearingBetween(coords[0], coords[1]));
  }, [driving, simulationEnabled, routeResult?.safest?.path]);

  // Re-init sim route data if the route is recalculated while driving (e.g. hazard detour).
  useEffect(() => {
    if (!driving || !simulationEnabled || !routeResult?.safest?.path?.length) return;
    const coords: [number, number][] = routeResult.safest.path;
    const cumulative: number[] = [0];
    let total = 0;
    for (let i = 1; i < coords.length; i++) {
      total += haversineMeters(coords[i - 1], coords[i]);
      cumulative.push(total);
    }
    simRouteCoordsRef.current = coords;
    simCumulativeDistRef.current = cumulative;
    simTotalDistRef.current = total;
    const { pos, bearing } = interpolateOnRoute(
      Math.min(simDistanceRef.current, total),
      coords,
      cumulative,
      total
    );
    setSimulationPos(pos);
    setSimulationBearing(bearing);
  }, [routeResult?.safest?.path]);

  // Simulation tick: advance position along the route automatically.
  useEffect(() => {
    if (!driving || !simulationEnabled) {
      if (simIntervalRef.current !== null) {
        window.clearInterval(simIntervalRef.current);
        simIntervalRef.current = null;
      }
      return;
    }
    if (!simRouteCoordsRef.current.length) return;
    const tickMs = 200;
    let tickCount = 0;
    simIntervalRef.current = window.setInterval(() => {
      tickCount++;
      simDistanceRef.current += simulationSpeed * (tickMs / 1000);
      const total = simTotalDistRef.current;
      if (tickCount <= 5 || tickCount % 50 === 0) {
        console.log("[SIM] tick", { tickCount, distance: simDistanceRef.current, total });
      }
      if (simDistanceRef.current >= total) {
        console.log("[SIM] arrived");
        window.clearInterval(simIntervalRef.current!);
        simIntervalRef.current = null;
        setSimulationEnabled(false);
        setDriving(false);
        setSimulationPos(simRouteCoordsRef.current[simRouteCoordsRef.current.length - 1]);
        setLiveBanner("You have arrived (simulated).");
        return;
      }
      const { pos, bearing } = interpolateOnRoute(
        simDistanceRef.current,
        simRouteCoordsRef.current,
        simCumulativeDistRef.current,
        total
      );
      setSimulationPos(pos);
      setSimulationBearing(bearing);
    }, tickMs);
    return () => {
      if (simIntervalRef.current !== null) {
        window.clearInterval(simIntervalRef.current);
        simIntervalRef.current = null;
      }
    };
  }, [driving, simulationEnabled, simulationSpeed]);

  const handleCityChange = (nextCity: "kollam" | "kottayam") => {
    setCity(nextCity);
    const c = CITIES[nextCity];
    setMapCenter({ lat: c.lat, lon: c.lon });
    setFlyToTarget({ lat: c.lat, lon: c.lon, zoom: 14.5, ts: Date.now() });
    if (nextCity === "kollam") {
      setOriginText("8.91100, 76.62850");
      setDestText("8.91750, 76.63550");
    } else {
      setOriginText("9.58800, 76.51900");
      setDestText("9.59550, 76.52600");
    }
    setRoutes([]);
    setRouteResult(null);
    activeRouteCoordsRef.current = null;
  };

  const handleSimulateDrill = async () => {
    try {
      // Drop drill hazard near active safest route midpoint or current map center
      let targetLat = mapCenter.lat;
      let targetLon = mapCenter.lon;
      const fastest = routes.find((r) => r.label === "Fastest");
      if (fastest && fastest.coords.length >= 2) {
        const mid = fastest.coords[Math.floor(fastest.coords.length / 2)];
        targetLon = mid[0];
        targetLat = mid[1];
      }
      const drill = await api.simulateDrill(targetLat, targetLon, "knee-deep");
      setFlyToTarget({ lat: drill.lat, lon: drill.lon, zoom: 15.5, ts: Date.now() });
      await refreshHazards(drill.lat, drill.lon, radiusM);
    } catch (e) {
      alert("Drill failed: " + (e as Error).message);
    }
  };

  const handleRunForecast = useCallback(async () => {
    try {
      const [d, hm] = await Promise.all([
        api.futureRisk(mapCenter.lat, mapCenter.lon, 3),
        api.futureHeatmap(
          mapCenter.lat,
          mapCenter.lon,
          3,
          heatmapScope === "kerala" ? 50000 : radiusM,
          heatmapScope === "kerala"
            ? { scope: "kerala", stepDeg: 0.04, maxPoints: 3500 }
            : { scope: "local" }
        ),
      ]);
      setRisk(d.future_risk_probability ?? null);
      setRiskBasis(d.basis ?? null);
      setRainfallSource(d.rainfall_source ?? null);
      setHeatmapData(hm);
      if (heatmapScope === "kerala") {
        // Frame the whole state when showing statewide coverage.
        setFlyToTarget({ lat: 10.2, lon: 76.3, zoom: 7.2, ts: Date.now() });
      }
    } catch (e) {
      console.error("Forecast failed", e);
      setLiveBanner(`Forecast failed: ${(e as Error).message}`);
    }
  }, [mapCenter.lat, mapCenter.lon, radiusM, heatmapScope]);

  const handleToggleHeatmap = async () => {
    const next = !showHeatmap;
    setShowHeatmap(next);
    if (next && !heatmapData) {
      await handleRunForecast();
    }
  };

  // When scope changes while heatmap is visible, regenerate for the selected coverage.
  const prevScopeRef = useRef<"local" | "kerala">(heatmapScope);
  useEffect(() => {
    if (showHeatmap && prevScopeRef.current !== heatmapScope) {
      handleRunForecast().catch(() => {});
    }
    prevScopeRef.current = heatmapScope;
  }, [heatmapScope, showHeatmap, handleRunForecast]);

  const handleReportSubmit = useCallback(
    async (formData: FormData) => {
      if (!navigator.onLine) {
        await queueOfflineReport(formData);
        setQueuedCount(await getQueuedReportCount());
        return { queuedOffline: true };
      }
      try {
        const result = await api.submitReport(formData);
        await refreshHazards();
        return { queuedOffline: false, result };
      } catch (err) {
        const msg = (err as Error).message || "";
        if (msg.includes("Failed to fetch") || !navigator.onLine) {
          await queueOfflineReport(formData);
          setQueuedCount(await getQueuedReportCount());
          return { queuedOffline: true };
        }
        throw err;
      }
    },
    [refreshHazards]
  );

  const handleSelectHazard = useCallback(async (h: Hazard) => {
    setSelectedHazard(h);
    setSelectedDetail(null);
    setFlyToTarget({ lat: h.lat, lon: h.lon, zoom: 16.5, ts: Date.now() });
    try {
      const det = await api.hazardDetail(h.id);
      setSelectedDetail(det);
    } catch {
      // keep basic card if detail unavailable
    }
  }, []);

  const handleVote = useCallback(
    async (clusterId: number, vote: "confirm" | "clear") => {
      try {
        await api.voteHazard(clusterId, vote);
        setLiveBanner(vote === "confirm" ? "Thanks — hazard confirmed." : "Thanks — marked as clear.");
      } catch (e) {
        setLiveBanner((e as Error).message || "Your vote could not be recorded");
        return;
      }
      await refreshHazards();
      if (selectedHazard?.id === clusterId) {
        try {
          const det = await api.hazardDetail(clusterId);
          setSelectedDetail(det);
          setSelectedHazard(det);
        } catch {
          setSelectedHazard(null);
        }
      }
      if (approachPrompt?.id === clusterId) {
        setApproachPrompt(null);
        setEvidenceFile(null);
      }
    },
    [refreshHazards, selectedHazard, approachPrompt]
  );

  const handleSubmitEvidence = useCallback(async (clusterId: number, vote: "confirm" | "clear") => {
    if (!evidenceFile) {
      await handleVote(clusterId, vote);
      return;
    }
    const pos = lastDrivePosRef.current || (approachPrompt ? { lat: approachPrompt.lat, lon: approachPrompt.lon } : null);
    if (!pos) {
      setLiveBanner("Location unavailable. Move closer or allow location, then try again.");
      return;
    }
    setEvidenceBusy(true);
    try {
      const form = new FormData();
      form.append("image", evidenceFile);
      form.append("lat", String(pos.lat));
      form.append("lon", String(pos.lon));
      form.append("vote", vote);
      await api.submitHazardEvidence(clusterId, form);
      setLiveBanner("Thanks — evidence uploaded. Trust score updated.");
      setApproachPrompt(null);
      setEvidenceFile(null);
      await refreshHazards();
      if (selectedHazard?.id === clusterId) {
        try {
          const det = await api.hazardDetail(clusterId);
          setSelectedDetail(det);
          setSelectedHazard(det);
        } catch {
          // ignore
        }
      }
    } catch (e) {
      setLiveBanner((e as Error).message || "Evidence upload failed");
    } finally {
      setEvidenceBusy(false);
    }
  }, [evidenceFile, approachPrompt, refreshHazards, selectedHazard, handleVote]);

  const handleMapPick = (lat: number, lon: number) => {
    const formatted = `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
    if (pickMode === "origin") setOriginText(formatted);
    else if (pickMode === "destination") setDestText(formatted);
    else if (pickMode === "report") {
      setReportCoords({ lat, lon });
      setReportOpen(true);
    }
    setPickMode(null);
  };

  const parsedOrigin = parseCoords(originText);
  const parsedDest = parseCoords(destText);

  return (
    <div className="flex flex-col h-screen overflow-hidden bg-slate-950 text-slate-100">
      <header className="z-20 flex items-center justify-between px-4 py-2.5 bg-slate-900/95 backdrop-blur border-b border-slate-800">
        <div className="flex items-center gap-3">
          <img
            src="/geoflux-icon.png"
            alt="GeoFlux logo"
            className="w-9 h-9 rounded-lg object-cover border border-cyan-500/40 shadow-lg"
          />
          <div>
            <span className="font-extrabold tracking-wider text-base text-white">
              GEO<span className="text-cyan-400">FLUX</span>
            </span>
            <span className="hidden sm:inline text-xs text-slate-400 ml-2">
              3-D Waterlogging &amp; Flood-Aware Routing
            </span>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={city}
            onChange={(e) => handleCityChange(e.target.value as "kollam" | "kottayam")}
            className="bg-slate-800 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none"
          >
            <option value="kollam">Kollam (TKMCE)</option>
            <option value="kottayam">Kottayam</option>
          </select>

          {accountName ? (
            <button type="button" onClick={() => {
              api.logout().catch(() => {}).finally(() => { clearTokens(); setAccountName(null); });
            }} className="px-2.5 py-1.5 text-xs rounded-lg border border-slate-700 text-slate-200 hover:bg-slate-800" title="Sign out">
              {accountName} · Sign out
            </button>
          ) : (
            <button type="button" onClick={() => setAuthDialogOpen(true)} className="px-2.5 py-1.5 text-xs rounded-lg border border-slate-700 text-slate-200 hover:bg-slate-800">Sign in</button>
          )}

          {queuedCount > 0 && (
            <button
              type="button"
              onClick={syncOffline}
              className="px-2.5 py-1.5 text-xs bg-amber-500/20 border border-amber-500/50 text-amber-300 rounded-lg flex items-center gap-1"
              title="Sync queued offline reports"
            >
              <WifiOff className="w-3.5 h-3.5" /> {queuedCount} queued <RefreshCw className="w-3 h-3" />
            </button>
          )}

          <button
            type="button"
            onClick={handleSimulateDrill}
            className="px-3 py-1.5 text-xs bg-slate-800 hover:bg-slate-700 rounded-lg border border-slate-600 text-slate-200 transition"
          >
            Simulate Monsoon Drill
          </button>

          <button
            type="button"
            onClick={() => {
              setReportCoords(mapCenter);
              setReportOpen(true);
            }}
            className="px-3.5 py-1.5 text-xs bg-cyan-600 hover:bg-cyan-500 rounded-lg text-white font-semibold shadow-lg transition"
          >
            + Report Obstacle
          </button>
        </div>
      </header>

      {authDialogOpen && <AuthDialog
        onClose={() => setAuthDialogOpen(false)}
        onAuthenticated={(name) => { setAccountName(name); setAuthDialogOpen(false); }}
      />}

      <div className="flex-1 relative overflow-hidden">
        <Suspense fallback={<div className="absolute inset-0 grid place-items-center bg-slate-950 text-sm text-slate-300">Loading map…</div>}>
        <Map3D
          hazards={hazards}
          routes={routes}
          heatmapData={heatmapData}
          showHeatmap={showHeatmap}
          pickMode={pickMode}
          driving={driving}
          simulationEnabled={simulationEnabled}
          simulatedPosition={simulationPos}
          simulationBearing={simulationBearing}
          flyToTarget={flyToTarget}
          originPoint={parsedOrigin ? [parsedOrigin[1], parsedOrigin[0]] : null}
          destPoint={parsedDest ? [parsedDest[1], parsedDest[0]] : null}
          onHazardClick={handleSelectHazard}
          onMapPick={handleMapPick}
          onCenterChange={(lat, lon) => setMapCenter({ lat, lon })}
          onDriveFinish={() => {
            setDriving(false);
            setSimulationEnabled(false);
            setApproachPrompt(null);
          }}
          onOffRoute={handleOffRoute}
          onDrivePosition={handleDrivePosition}
        />
        </Suspense>

        {liveBanner && (
          <div className="absolute top-3 left-1/2 -translate-x-1/2 z-40 max-w-lg w-[90%] px-4 py-2.5 rounded-xl bg-red-600/95 border border-red-300/60 text-white text-xs font-medium shadow-2xl flex items-center gap-2.5">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span className="flex-1">{liveBanner}</span>
            <button onClick={() => setLiveBanner(null)} className="text-white/80 hover:text-white">
              ✕
            </button>
          </div>
        )}

        <SearchPanel
          className="absolute top-4 left-4 w-[360px] max-w-[calc(100vw-2rem)]"
          originText={originText}
          destText={destText}
          onOriginChange={setOriginText}
          onDestChange={setDestText}
          onPickMode={(mode) => setPickMode(mode)}
          penaltyA={penaltyA}
          onPenaltyChange={setPenaltyA}
          routeResult={routeResult}
          driving={driving}
          onToggleDrive={() => setDriving((d) => !d)}
          onCalculate={handleCalculateRoute}
          simulationEnabled={simulationEnabled}
          simulationSpeed={simulationSpeed}
          onToggleSimulation={handleToggleSimulation}
          onSimulationSpeedChange={setSimulationSpeed}
        />

        <NearbyPanel
          className="absolute top-4 right-4 w-[330px] max-h-[62vh] hidden md:flex"
          hazards={hazards}
          radiusM={radiusM}
          onRadiusChange={setRadiusM}
          onSelectHazard={handleSelectHazard}
          onVote={handleVote}
        />

        <ForecastToggle
          className="absolute bottom-4 left-4 w-[300px]"
          forecastOn={forecastOn}
          onToggleForecast={() => {
            const next = !forecastOn;
            setForecastOn(next);
            if (next) handleRunForecast();
          }}
          proactive={proactive}
          onToggleProactive={setProactive}
          showHeatmap={showHeatmap}
          onToggleHeatmap={handleToggleHeatmap}
          heatmapScope={heatmapScope}
          onHeatmapScopeChange={setHeatmapScope}
          risk={risk}
          riskBasis={riskBasis}
          rainfallSource={rainfallSource}
          onRun={handleRunForecast}
        />

        {approachPrompt && (
          <div className="absolute bottom-4 left-1/2 -translate-x-1/2 z-40 w-[min(560px,calc(100vw-2rem))] rounded-xl border border-amber-400/60 bg-slate-900/95 backdrop-blur-md shadow-2xl p-3">
            <div className="flex items-start gap-3">
              <div className="mt-0.5 rounded-full bg-amber-500/20 p-2 border border-amber-400/40">
                <AlertTriangle className="w-4 h-4 text-amber-300" />
              </div>
              <div className="flex-1 min-w-0">
                <div className="text-sm font-semibold text-slate-100">
                  You're passing a reported hazard
                </div>
                <div className="text-xs text-slate-300 mt-0.5">
                  <span className="capitalize">{approachPrompt.obstacle_type.replace("_", " ")}</span>
                  {" "}({approachPrompt.severity}) nearby. Is it still present?
                </div>
                <div className="mt-2 space-y-2">
                  <label className="block">
                    <span className="text-[11px] text-slate-400">Optional photo (increases trust when confirmed)</span>
                    <input
                      type="file"
                      accept="image/jpeg,image/png,image/webp"
                      onChange={(e) => setEvidenceFile(e.target.files?.[0] || null)}
                      className="mt-1 block w-full text-[11px] text-slate-300 file:mr-2 file:rounded file:border-0 file:bg-slate-700 file:px-2 file:py-1 file:text-slate-100"
                    />
                  </label>
                  {evidenceFile && (
                    <div className="text-[11px] text-cyan-300 truncate">Selected: {evidenceFile.name}</div>
                  )}
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={evidenceBusy}
                      onClick={() => handleSubmitEvidence(approachPrompt.id, "confirm")}
                      className="px-3 py-1.5 rounded-lg bg-emerald-600/25 hover:bg-emerald-600 border border-emerald-500/50 text-emerald-200 hover:text-white text-xs font-semibold flex items-center gap-1.5 transition disabled:opacity-50"
                    >
                      <ThumbsUp className="w-3.5 h-3.5" /> {evidenceFile ? "Confirm + Upload Photo" : "Yes, still there"}
                    </button>
                    <button
                      type="button"
                      disabled={evidenceBusy}
                      onClick={() => handleSubmitEvidence(approachPrompt.id, "clear")}
                      className="px-3 py-1.5 rounded-lg bg-purple-600/25 hover:bg-purple-600 border border-purple-500/50 text-purple-200 hover:text-white text-xs font-semibold flex items-center gap-1.5 transition disabled:opacity-50"
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" /> {evidenceFile ? "Clear + Upload Photo" : "No, road is clear"}
                    </button>
                    <button
                      type="button"
                      disabled={evidenceBusy}
                      onClick={() => { setApproachPrompt(null); setEvidenceFile(null); }}
                      className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-slate-200 text-xs font-medium transition disabled:opacity-50"
                    >
                      Not now
                    </button>
                  </div>
                  <p className="text-[10px] text-slate-500">
                    Photo is optional. If uploaded, it is blurred/EXIF-stripped and used as evidence to update trust.
                  </p>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>

      {reportOpen && (
        <ReportModal
          open={reportOpen}
          initialCoords={reportCoords}
          onPickOnMap={() => {
            setReportOpen(false);
            setPickMode("report");
          }}
          onClose={() => setReportOpen(false)}
          onSubmit={handleReportSubmit}
        />
      )}

      {selectedHazard && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm"
          onClick={() => setSelectedHazard(null)}
        >
          <div
            className="relative w-[440px] max-w-[92vw] bg-slate-900 border border-slate-700 rounded-2xl p-5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              onClick={() => setSelectedHazard(null)}
              className="absolute top-3 right-3 text-slate-400 hover:text-white"
            >
              ✕
            </button>

            <div className="flex items-center gap-2 mb-1">
              <span
                className={`px-2 py-0.5 rounded text-[10px] font-bold ${
                  selectedHazard.status === "TRUSTED"
                    ? "bg-red-500/20 text-red-300 border border-red-500"
                    : selectedHazard.status === "PROVISIONAL"
                    ? "bg-amber-500/20 text-amber-300 border border-amber-500"
                    : "bg-slate-700 text-slate-300"
                }`}
              >
                {selectedHazard.status}
              </span>
              <h3 className="font-bold text-base capitalize">
                {selectedHazard.obstacle_type.replace("_", " ")} — {selectedHazard.severity}
              </h3>
            </div>

            <p className="text-xs text-slate-400 mb-3">
              Trust {Math.round(((selectedDetail?.fresh_trust ?? selectedHazard.fresh_trust) ?? selectedHazard.trust) * 100)}% • {selectedHazard.support} report(s) •{" "}
              {selectedHazard.confirmations ?? 0} confirm / {selectedHazard.clear_votes ?? 0} clear
            </p>

            {selectedDetail?.evidence?.some((e) => e.image_url) && (
              <div className="mb-3 space-y-2">
                <div className="text-[11px] uppercase text-slate-400 font-semibold">
                  Blurred Evidence Photo (DPDP Protected)
                </div>
                {selectedDetail.evidence
                  .filter((e) => e.image_url)
                  .slice(0, 1)
                  .map((ev) => (
                    <div key={ev.report_id} className="space-y-1">
                      <img
                        src={uploadAssetUrl(ev.image_url) || ""}
                        alt="Hazard evidence"
                        className="w-full h-40 object-cover rounded-lg border border-slate-700"
                      />
                      <div className="text-[11px] text-slate-400 flex justify-between">
                        <span>Vision Confidence: {Math.round(ev.cnn_prob * 100)}%</span>
                        <span>Geo-Time Score: {Math.round(ev.geo_time_score * 100)}%</span>
                      </div>
                    </div>
                  ))}
              </div>
            )}

            <div className="flex gap-2 mb-3">
              <button
                type="button"
                onClick={() => handleVote(selectedHazard.id, "confirm")}
                className="flex-1 py-2 rounded-lg bg-emerald-600/25 hover:bg-emerald-600 border border-emerald-500/50 text-emerald-200 hover:text-white text-xs font-semibold flex items-center justify-center gap-1.5 transition"
              >
                <ThumbsUp className="w-3.5 h-3.5" /> Confirm Hazard
              </button>
              <button
                type="button"
                onClick={() => handleVote(selectedHazard.id, "clear")}
                className="flex-1 py-2 rounded-lg bg-purple-600/25 hover:bg-purple-600 border border-purple-500/50 text-purple-200 hover:text-white text-xs font-semibold flex items-center justify-center gap-1.5 transition"
              >
                <CheckCircle2 className="w-3.5 h-3.5" /> Road is Clear
              </button>
            </div>

            <button
              onClick={() => setSelectedHazard(null)}
              className="w-full py-2 bg-slate-800 hover:bg-slate-700 rounded-lg text-xs font-medium text-slate-200"
            >
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
