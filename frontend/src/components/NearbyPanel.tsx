"use client";

import { useState } from "react";
import { Bell, Clock, ThumbsUp, CheckCircle2 } from "lucide-react";
import type { Hazard } from "@/lib/api";

const STATUS_BADGE: Record<string, string> = {
  UNVERIFIED: "bg-slate-600 text-slate-200",
  PROVISIONAL: "bg-amber-500/20 border border-amber-500 text-amber-300",
  TRUSTED: "bg-red-500/20 border border-red-500 text-red-300",
  RESOLVED: "bg-purple-500/20 border border-purple-500 text-purple-300",
};

const RADIUS_OPTIONS = [
  { label: "1 km", meters: 1000 },
  { label: "3 km", meters: 3000 },
  { label: "5 km", meters: 5000 },
  { label: "25 km", meters: 25000 },
  { label: "50 km", meters: 50000 },
];

export default function NearbyPanel({
  className,
  hazards,
  radiusM,
  onRadiusChange,
  onSelectHazard,
  onVote,
}: {
  className?: string;
  hazards: Hazard[];
  radiusM: number;
  onRadiusChange: (m: number) => void;
  onSelectHazard: (h: Hazard) => void;
  onVote: (clusterId: number, vote: "confirm" | "clear") => Promise<void>;
}) {
  const [votingId, setVotingId] = useState<number | null>(null);

  const handleVote = async (
    e: React.MouseEvent,
    clusterId: number,
    vote: "confirm" | "clear"
  ) => {
    e.stopPropagation();
    setVotingId(clusterId);
    try {
      await onVote(clusterId, vote);
    } finally {
      setVotingId(null);
    }
  };

  return (
    <div
      className={`${className} bg-slate-900/92 backdrop-blur-md border border-slate-700/90 rounded-xl p-4 shadow-2xl z-30 flex flex-col`}
    >
      <div className="flex items-center gap-2 mb-3">
        <Bell className="w-4 h-4 text-cyan-400" />
        <h3 className="font-semibold text-sm text-slate-100">Nearby Hazards</h3>
        <span className="ml-auto flex items-center gap-1 text-[10px] font-semibold text-emerald-400">
          <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
          LIVE ({hazards.length})
        </span>
      </div>

      <div className="flex gap-1.5 mb-3">
        {RADIUS_OPTIONS.map((opt) => (
          <button
            key={opt.meters}
            type="button"
            onClick={() => onRadiusChange(opt.meters)}
            className={`flex-1 py-1 rounded text-xs border transition ${
              radiusM === opt.meters
                ? "bg-cyan-600 border-cyan-500 text-white font-semibold"
                : "bg-slate-800 border-slate-700 text-slate-300 hover:border-slate-500"
            }`}
          >
            {opt.label}
          </button>
        ))}
      </div>

      <div className="flex-1 overflow-y-auto space-y-2 pr-1">
        {hazards.length === 0 ? (
          <div className="text-center py-6 text-slate-500 text-xs">
            No active hazards within {radiusM / 1000} km
          </div>
        ) : (
          hazards.map((h) => (
            <div
              key={h.id}
              onClick={() => onSelectHazard(h)}
              className="flex items-start gap-2.5 p-2.5 rounded-lg bg-slate-800/90 border border-slate-700 hover:border-cyan-500/60 transition cursor-pointer"
            >
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-1.5 mb-1">
                  <span
                    className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                      STATUS_BADGE[h.status || "UNVERIFIED"]
                    }`}
                  >
                    {h.status || "UNVERIFIED"}
                  </span>
                  <span className="text-[10px] text-slate-400 font-mono">
                    {Math.round((h.fresh_trust ?? h.trust) * 100)}%
                  </span>
                  {h.distance_m !== undefined && (
                    <span className="ml-auto text-[10px] text-cyan-400 font-mono">
                      {h.distance_m >= 1000
                        ? `${(h.distance_m / 1000).toFixed(1)} km`
                        : `${Math.round(h.distance_m)} m`}
                    </span>
                  )}
                </div>

                <div className="text-xs font-semibold text-slate-100 truncate capitalize">
                  {(h.obstacle_type || "Hazard").replace("_", " ")}
                </div>
                <div className="text-[11px] text-slate-400 truncate">
                  {h.severity} • {h.support ?? 1} report(s)
                </div>

                <div className="flex items-center justify-between mt-2">
                  <div className="flex items-center gap-1 text-[10px] text-slate-500">
                    <Clock className="w-3 h-3" />
                    <span>
                      {new Date(h.updated_at || Date.now()).toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </span>
                  </div>

                  <div className="flex gap-1.5">
                    <button
                      type="button"
                      disabled={votingId === h.id}
                      onClick={(e) => handleVote(e, h.id, "confirm")}
                      className="px-2 py-1 rounded bg-emerald-600/20 border border-emerald-500/40 text-emerald-300 text-[10px] hover:bg-emerald-600 hover:text-white flex items-center gap-1 disabled:opacity-50"
                      title="Confirm Hazard Still Present"
                    >
                      <ThumbsUp className="w-3 h-3" /> Confirm
                    </button>
                    <button
                      type="button"
                      disabled={votingId === h.id}
                      onClick={(e) => handleVote(e, h.id, "clear")}
                      className="px-2 py-1 rounded bg-purple-600/20 border border-purple-500/40 text-purple-300 text-[10px] hover:bg-purple-600 hover:text-white flex items-center gap-1 disabled:opacity-50"
                      title="Mark Road is Clear"
                    >
                      <CheckCircle2 className="w-3 h-3" /> Clear
                    </button>
                  </div>
                </div>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
