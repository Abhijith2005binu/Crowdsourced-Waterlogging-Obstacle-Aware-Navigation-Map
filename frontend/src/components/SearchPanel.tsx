"use client";

import { useEffect, useState } from "react";
import {
  Search,
  LocateIcon,
  ArrowRight,
  MapPin,
  Navigation,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Play,
  Pause,
} from "lucide-react";
import type { RouteResponse } from "@/lib/api";

function parseCoords(val: string): [number, number] | null {
  const parts = val.split(",").map((s) => parseFloat(s.trim()));
  if (parts.length === 2 && Number.isFinite(parts[0]) && Number.isFinite(parts[1])) {
    return [parts[0], parts[1]];
  }
  return null;
}

function formatDist(m?: number): string {
  if (m === undefined || m === null) return "–";
  if (m >= 1000) return `${(m / 1000).toFixed(2)} km`;
  return `${Math.round(m)} m`;
}

export default function SearchPanel({
  className,
  originText,
  destText,
  onOriginChange,
  onDestChange,
  onPickMode,
  penaltyA,
  onPenaltyChange,
  routeResult,
  driving,
  onToggleDrive,
  onCalculate,
  simulationEnabled,
  simulationSpeed,
  onToggleSimulation,
  onSimulationSpeedChange,
}: {
  className?: string;
  originText: string;
  destText: string;
  onOriginChange: (v: string) => void;
  onDestChange: (v: string) => void;
  onPickMode: (mode: "origin" | "destination") => void;
  penaltyA: number;
  onPenaltyChange: (a: number) => void;
  routeResult: RouteResponse | null;
  driving: boolean;
  onToggleDrive: () => void;
  onCalculate: (
    originLat: number,
    originLon: number,
    destLat: number,
    destLon: number
  ) => Promise<void>;
  simulationEnabled: boolean;
  simulationSpeed: number;
  onToggleSimulation: () => void;
  onSimulationSpeedChange: (v: number) => void;
}) {
  const [loading, setLoading] = useState(false);
  const [autoLocating, setAutoLocating] = useState(false);
  const [showSteps, setShowSteps] = useState(false);

  const geocode = async (q: string): Promise<[number, number] | null> => {
    const parsed = parseCoords(q);
    if (parsed) return parsed;
    try {
      const res = await fetch(
        `https://nominatim.openstreetmap.org/search?format=json&q=${encodeURIComponent(q)}&limit=1`,
        { headers: { "Accept-Language": "en" } }
      );
      const d = await res.json();
      if (d?.[0]) {
        return [parseFloat(d[0].lat), parseFloat(d[0].lon)];
      }
    } catch {
      // ignore network failure
    }
    return null;
  };

  const useMyGPS = async () => {
    if (!navigator.geolocation) {
      alert("Geolocation not supported");
      return;
    }
    setAutoLocating(true);
    try {
      const pos = await new Promise<GeolocationPosition>((res, rej) =>
        navigator.geolocation.getCurrentPosition(res, rej, { timeout: 6000 })
      );
      onOriginChange(`${pos.coords.latitude.toFixed(5)}, ${pos.coords.longitude.toFixed(5)}`);
    } catch {
      alert("Could not access GPS location");
    } finally {
      setAutoLocating(false);
    }
  };

  const calculate = async () => {
    setLoading(true);
    try {
      const o = await geocode(originText);
      const d = await geocode(destText);
      if (!o || !d) {
        alert("Enter valid coordinates (lat, lon) or place names");
        return;
      }
      onOriginChange(`${o[0].toFixed(5)}, ${o[1].toFixed(5)}`);
      onDestChange(`${d[0].toFixed(5)}, ${d[1].toFixed(5)}`);
      await onCalculate(o[0], o[1], d[0], d[1]);
    } catch (e) {
      alert("Routing failed: " + (e as Error).message);
    } finally {
      setLoading(false);
    }
  };

  // Auto-recalculate when penalty slider changes and a route is already active
  useEffect(() => {
    if (!routeResult) return;
    const o = parseCoords(originText);
    const d = parseCoords(destText);
    if (o && d) {
      onCalculate(o[0], o[1], d[0], d[1]).catch(() => {});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [penaltyA]);

  const fastest = routeResult?.fastest;
  const safest = routeResult?.safest;

  return (
    <div
      className={`${className} bg-slate-900/92 backdrop-blur-md border border-slate-700/90 rounded-xl p-4 shadow-2xl z-30`}
    >
      <div className="flex flex-col gap-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs font-semibold text-cyan-400">
            <Search className="w-4 h-4" /> Route Planner
          </div>
        </div>

        <div className="space-y-2">
          <div className="flex items-center gap-1.5">
            <input
              className="flex-1 bg-slate-800 border border-slate-600 rounded px-2.5 py-1.5 text-xs focus:outline-none focus:ring-1 focus:ring-cyan-500"
              placeholder="Origin (place or lat, lon)"
              value={originText}
              onChange={(e) => onOriginChange(e.target.value)}
            />
            <button
              type="button"
              onClick={() => onPickMode("origin")}
              className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-emerald-400"
              title="Pick origin on 3D map"
            >
              <MapPin className="w-4 h-4" />
            </button>
          </div>

          <div className="flex items-center gap-1.5">
            <input
              className="flex-1 bg-slate-800 border border-slate-600 rounded px-2.5 py-1.5 text-xs focus:outline-none focus:ring-1 focus:ring-cyan-500"
              placeholder="Destination (place or lat, lon)"
              value={destText}
              onChange={(e) => onDestChange(e.target.value)}
            />
            <button
              type="button"
              onClick={() => onPickMode("destination")}
              className="p-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-orange-400"
              title="Pick destination on 3D map"
            >
              <MapPin className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="flex items-center justify-between text-[11px] text-slate-400">
          <span>Avoidance Penalty (A = {penaltyA})</span>
          <input
            type="range"
            min={1}
            max={15}
            step={1}
            value={penaltyA}
            onChange={(e) => onPenaltyChange(Number(e.target.value))}
            className="w-32 accent-cyan-500"
          />
        </div>

        <div className="flex gap-2">
          <button
            type="button"
            onClick={useMyGPS}
            disabled={autoLocating}
            className="px-2.5 py-2 bg-slate-800 hover:bg-slate-700 border border-slate-600 rounded text-xs text-slate-200 disabled:opacity-50 flex items-center justify-center gap-1.5 transition"
          >
            <LocateIcon className="w-3.5 h-3.5" />
            {autoLocating ? "GPS…" : "My GPS"}
          </button>
          <button
            type="button"
            onClick={calculate}
            disabled={loading || !originText || !destText}
            className="flex-1 px-3 py-2 bg-cyan-600 hover:bg-cyan-500 rounded text-xs font-semibold text-white disabled:opacity-50 flex items-center justify-center gap-1.5 transition"
          >
            <ArrowRight className="w-3.5 h-3.5" />
            {loading ? "Routing…" : "Find Safest Route"}
          </button>
        </div>

        {(fastest || safest) && (
          <div className="pt-2 border-t border-slate-700 space-y-2 text-xs">
            <div className="grid grid-cols-2 gap-2">
              <div className="bg-slate-800/90 p-2.5 rounded-lg border border-slate-700">
                <div className="text-slate-400 text-[10px] uppercase font-semibold">
                  Fastest (Direct)
                </div>
                <div className="font-mono text-sm text-slate-200 mt-0.5">
                  {formatDist(fastest?.distance_m ?? fastest?.cost_m)}
                </div>
                <div className="text-[11px] text-slate-400">
                  {fastest?.eta_min ? `~${fastest.eta_min} min` : ""}{" "}
                  {fastest?.hazard_free === false ? "• ⚠ crosses hazard" : ""}
                </div>
                {routeResult.proactive && fastest?.forecast_risk_probability != null && (
                  <div className="text-[10px] text-amber-300 mt-0.5">
                    3h forecast risk {Math.round(fastest.forecast_risk_probability * 100)}%
                  </div>
                )}
              </div>

              <div className="bg-slate-800/90 p-2.5 rounded-lg border border-cyan-500/40">
                <div className="text-cyan-400 text-[10px] uppercase font-semibold">
                  Safest (Flood-Aware)
                </div>
                <div className="font-mono text-sm text-cyan-300 mt-0.5">
                  {formatDist(safest?.distance_m ?? safest?.cost_m)}
                </div>
                <div className="text-[11px] text-slate-400">
                  {safest?.eta_min ? `~${safest.eta_min} min • ` : ""}
                  +{safest?.detour_overhead_pct ?? 0}% detour
                </div>
                {routeResult.proactive && (
                  <div className="text-[10px] text-slate-400 mt-0.5">
                    {safest?.proactive_applied
                      ? safest.forecast_basis === "trained_model"
                        ? "Future risk model applied"
                        : "Estimated future risk applied"
                      : "Future risk unavailable for this route"}
                  </div>
                )}
                {routeResult.proactive && safest?.forecast_risk_probability != null && (
                  <div className="text-[10px] text-cyan-200 mt-0.5">
                    3h route risk {Math.round(safest.forecast_risk_probability * 100)}%
                    {safest.alternatives_considered && safest.alternatives_considered > 1
                      ? ` • ${safest.alternatives_considered} options checked`
                      : ""}
                  </div>
                )}
                {!!safest?.avoided_hazards?.length && (
                  <div className="text-[10px] text-emerald-400 mt-0.5">
                    Avoided {safest.avoided_hazards.length} hazard(s)
                  </div>
                )}
              </div>
            </div>

            {safest?.warning && (
              <div className="flex items-start gap-2 p-2 rounded bg-amber-500/15 border border-amber-500/40 text-amber-200 text-[11px]">
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                <span>{safest.warning}</span>
              </div>
            )}

            <div className="flex gap-2">
              <button
                type="button"
                onClick={onToggleDrive}
                className={`flex-1 py-1.5 rounded text-xs font-semibold flex items-center justify-center gap-1.5 transition ${
                  driving
                    ? "bg-red-600 hover:bg-red-500 text-white"
                    : "bg-emerald-600 hover:bg-emerald-500 text-white"
                }`}
              >
                <Navigation className="w-3.5 h-3.5" />
                {driving ? "Stop Navigation" : "Start GPS Navigation"}
              </button>

              {!!safest?.steps?.length && (
                <button
                  type="button"
                  onClick={() => setShowSteps((s) => !s)}
                  className="px-2.5 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-[11px] text-slate-300 flex items-center gap-1"
                >
                  Steps {showSteps ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                </button>
              )}

              {/* Auto-drive simulation (no physical movement needed for testing) */}
              <div className="mt-2 pt-2 border-t border-slate-700">
                <button
                  type="button"
                  onClick={onToggleSimulation}
                  disabled={!safest?.path?.length}
                  className={`w-full py-1.5 rounded text-xs font-semibold flex items-center justify-center gap-1.5 transition ${
                    simulationEnabled
                      ? "bg-amber-600 hover:bg-amber-500 text-white"
                      : "bg-slate-700 hover:bg-slate-600 text-slate-300"
                  } disabled:opacity-50`}
                >
                  {simulationEnabled ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                  {simulationEnabled ? "Stop Auto-Drive" : "Start Auto-Drive (Sim)"}
                </button>
                <div className="flex items-center justify-between mt-1 text-[11px] text-slate-400">
                  <span>Sim speed</span>
                  <input
                    type="range"
                    min={3}
                    max={25}
                    step={1}
                    value={simulationSpeed}
                    onChange={(e) => onSimulationSpeedChange(Number(e.target.value))}
                    className="w-24 accent-amber-500"
                  />
                  <span>{Math.round(simulationSpeed * 3.6)} km/h</span>
                </div>
                <p className="text-[10px] text-slate-500 mt-0.5">
                  Moves a simulated vehicle along the safest route automatically — no GPS needed.
                </p>
                <div className="text-[10px] text-slate-500 mt-1">
                  Sim: {simulationEnabled ? "RUNNING" : "stopped"} • Speed: {Math.round(simulationSpeed * 3.6)} km/h
                </div>
              </div>
            </div>

            {showSteps && safest?.steps && (
              <ol className="max-h-32 overflow-y-auto space-y-1 pl-4 list-decimal text-[11px] text-slate-300 bg-slate-950/60 p-2 rounded border border-slate-800">
                {safest.steps.map((s, idx) => (
                  <li key={idx}>{s}</li>
                ))}
              </ol>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
