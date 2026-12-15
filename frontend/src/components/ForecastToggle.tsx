"use client";

import { CloudRain, Play, BarChart3 } from "lucide-react";

export default function ForecastToggle({
  className,
  forecastOn,
  onToggleForecast,
  proactive,
  onToggleProactive,
  showHeatmap,
  onToggleHeatmap,
  risk,
  riskBasis,
  rainfallSource,
  onRun,
}: {
  className?: string;
  forecastOn: boolean;
  onToggleForecast: () => void;
  proactive: boolean;
  onToggleProactive: (val: boolean) => void;
  showHeatmap: boolean;
  onToggleHeatmap: () => void;
  risk: number | null;
  riskBasis?: string | null;
  rainfallSource?: string | null;
  onRun: () => void | Promise<void>;
}) {
  return (
    <div
      className={`${className} bg-slate-900/92 backdrop-blur-md border border-slate-700/90 rounded-xl p-4 shadow-2xl z-30`}
    >
      <div className="flex items-center justify-between mb-2.5">
        <div className="flex items-center gap-2">
          <CloudRain className="w-4 h-4 text-cyan-400" />
          <span className="font-semibold text-xs text-slate-100">
            Future Risk Forecast
          </span>
        </div>
        <button
          type="button"
          onClick={onToggleForecast}
          className={`relative w-11 h-5 rounded-full transition ${
            forecastOn ? "bg-cyan-600" : "bg-slate-700"
          }`}
        >
          <span
            className={`block h-4 w-4 rounded-full bg-white transition transform ${
              forecastOn ? "translate-x-6" : "translate-x-1"
            }`}
          />
        </button>
      </div>

      <div className="flex items-center justify-between text-[11px] text-slate-300 mb-3">
        <label className="flex items-center gap-2 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={proactive}
            onChange={(e) => onToggleProactive(e.target.checked)}
            className="rounded border-slate-600 bg-slate-800 text-cyan-600 focus:ring-cyan-500"
          />
          Proactive Routing
        </label>
        {risk !== null && (
          <span
            className="font-mono text-cyan-300 font-semibold"
            title={`Area-level forecast near the map center; ${riskBasis === "trained_model" ? "trained model" : "estimated formula"}; rainfall: ${rainfallSource || "unknown"}. This is not the selected route's risk score.`}
          >
            Area {Math.round(risk * 100)}% (+3h) {riskBasis === "trained_model" ? "ML" : "Estimate"}
          </span>
        )}
      </div>

      <div className="flex gap-2">
        <button
          type="button"
          onClick={onRun}
          disabled={!forecastOn}
          className="flex-1 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-600 text-xs text-slate-200 disabled:opacity-40 flex items-center justify-center gap-1"
        >
          <Play className="w-3 h-3" /> Predict
        </button>
        <button
          type="button"
          onClick={onToggleHeatmap}
          className={`flex-1 py-1.5 rounded border text-xs flex items-center justify-center gap-1 transition ${
            showHeatmap
              ? "bg-cyan-600 border-cyan-500 text-white font-semibold"
              : "bg-slate-800 hover:bg-slate-700 border-slate-600 text-slate-200"
          }`}
        >
          <BarChart3 className="w-3 h-3" /> Heatmap
        </button>
      </div>
    </div>
  );
}
