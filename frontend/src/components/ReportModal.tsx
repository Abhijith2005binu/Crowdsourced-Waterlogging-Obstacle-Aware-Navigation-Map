"use client";

import { useState, useEffect } from "react";
import { Camera, Image as ImageIcon, MapPin, ShieldCheck, WifiOff, X } from "lucide-react";

const DEPTH_OPTIONS = [
  { val: "wet", label: "Wet (0.3)" },
  { val: "ankle-deep", label: "Ankle-deep (0.5)" },
  { val: "knee-deep", label: "Knee-deep (0.8)" },
  { val: "impassable", label: "Impassable (1.0)" },
];

const OBSTACLE_OPTIONS = ["fallen_tree", "landslide", "roadblock", "severe_pothole"];

export default function ReportModal({
  open,
  initialCoords,
  onPickOnMap,
  onClose,
  onSubmit,
}: {
  open: boolean;
  initialCoords: { lat: number; lon: number } | null;
  onPickOnMap: () => void;
  onClose: () => void;
  onSubmit: (formData: FormData) => Promise<{ queuedOffline?: boolean; result?: any }>;
}) {
  const [category, setCategory] = useState<"waterlogging" | "road_obstacle">("waterlogging");
  const [severity, setSeverity] = useState("knee-deep");
  const [obstacle, setObstacle] = useState("fallen_tree");
  const [file, setFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [privacyConsent, setPrivacyConsent] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [statusMsg, setStatusMsg] = useState<{ offline: boolean; detail?: any } | null>(null);
  const [lat, setLat] = useState("");
  const [lon, setLon] = useState("");

  useEffect(() => {
    if (initialCoords) {
      setLat(initialCoords.lat.toFixed(5));
      setLon(initialCoords.lon.toFixed(5));
    } else if (navigator.geolocation) {
      navigator.geolocation.getCurrentPosition(
        (p) => {
          setLat(p.coords.latitude.toFixed(5));
          setLon(p.coords.longitude.toFixed(5));
        },
        () => {}
      );
    }
  }, [initialCoords]);

  useEffect(() => {
    if (!file) {
      setPreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(file);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  const handleFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files?.[0]) setFile(e.target.files[0]);
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!privacyConsent) return alert("Privacy consent is required before submitting.");
    if (!lat || !lon) return alert("Location is required.");
    setSubmitting(true);
    try {
      const form = new FormData();
      if (file) form.append("image", file);
      form.append("lat", lat);
      form.append("lon", lon);
      form.append("obstacle_type", category);
      form.append(
        "reported_severity",
        category === "waterlogging" ? severity : obstacle
      );
      form.append("taken_at", new Date().toISOString());
      const res = await onSubmit(form);
      setStatusMsg({ offline: Boolean(res?.queuedOffline), detail: res?.result });
    } catch (err) {
      alert("Submit failed: " + (err as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="bg-slate-900 border border-slate-700 rounded-2xl p-6 w-full max-w-md mx-4 shadow-2xl max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-bold text-white">Report Road Hazard</h2>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
            <X className="w-5 h-5" />
          </button>
        </div>

        {statusMsg ? (
          <div className="text-center py-6 space-y-3">
            {statusMsg.offline ? (
              <WifiOff className="w-12 h-12 text-amber-400 mx-auto" />
            ) : (
              <ShieldCheck className="w-12 h-12 text-cyan-400 mx-auto" />
            )}
            <h3 className="text-lg font-bold text-white">
              {statusMsg.offline ? "Saved Offline (PWA Queue)" : "Report Verified & Mapped"}
            </h3>
            <p className="text-slate-400 text-xs">
              {statusMsg.offline
                ? "Network unavailable. Your report is safely stored in IndexedDB and will auto-sync when connectivity returns."
                : `Cluster #${statusMsg.detail?.cluster_id} • Status: ${statusMsg.detail?.status} • Trust: ${Math.round((statusMsg.detail?.trust ?? 0) * 100)}%`}
            </p>
            <button
              onClick={() => {
                setStatusMsg(null);
                onClose();
              }}
              className="mt-2 px-5 py-2 bg-cyan-600 hover:bg-cyan-500 rounded-lg text-sm font-medium text-white"
            >
              Done
            </button>
          </div>
        ) : (
          <form onSubmit={submit} className="space-y-4">
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setCategory("waterlogging")}
                className={`flex-1 py-2 rounded-lg border text-xs font-semibold ${
                  category === "waterlogging"
                    ? "bg-cyan-600 border-cyan-500 text-white"
                    : "bg-slate-800 border-slate-700 text-slate-300"
                }`}
              >
                Waterlogging
              </button>
              <button
                type="button"
                onClick={() => setCategory("road_obstacle")}
                className={`flex-1 py-2 rounded-lg border text-xs font-semibold ${
                  category === "road_obstacle"
                    ? "bg-cyan-600 border-cyan-500 text-white"
                    : "bg-slate-800 border-slate-700 text-slate-300"
                }`}
              >
                Road Obstacle
              </button>
            </div>

            <div className="flex flex-col gap-1.5">
              <label className="text-[11px] font-medium text-slate-400 uppercase">
                Severity / Depth
              </label>
              {category === "waterlogging" ? (
                <div className="grid grid-cols-2 gap-1.5">
                  {DEPTH_OPTIONS.map((d) => (
                    <button
                      key={d.val}
                      type="button"
                      onClick={() => setSeverity(d.val)}
                      className={`px-3 py-1.5 rounded text-xs border ${
                        severity === d.val
                          ? "bg-cyan-600 border-cyan-500 text-white font-semibold"
                          : "bg-slate-800 border-slate-700 text-slate-300"
                      }`}
                    >
                      {d.label}
                    </button>
                  ))}
                </div>
              ) : (
                <div className="grid grid-cols-2 gap-1.5">
                  {OBSTACLE_OPTIONS.map((o) => (
                    <button
                      key={o}
                      type="button"
                      onClick={() => setObstacle(o)}
                      className={`px-3 py-1.5 rounded text-xs border capitalize ${
                        obstacle === o
                          ? "bg-cyan-600 border-cyan-500 text-white font-semibold"
                          : "bg-slate-800 border-slate-700 text-slate-300"
                      }`}
                    >
                      {o.replace("_", " ")}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="flex flex-col gap-1.5">
              <label className="text-[11px] font-medium text-slate-400 uppercase">
                Photo Evidence (Optional — boosts trust score)
              </label>
              <div className="flex gap-2">
                <label className="flex-1 py-2.5 px-3 rounded-lg border-2 border-dashed border-slate-600 text-center text-xs text-slate-300 hover:border-cyan-500 hover:text-cyan-400 transition cursor-pointer flex items-center justify-center gap-1.5">
                  <ImageIcon className="w-4 h-4" />
                  <span className="truncate">{file ? file.name : "Attach Photo"}</span>
                  <input type="file" accept="image/*" onChange={handleFile} className="hidden" />
                </label>
                <label className="px-3 py-2.5 rounded-lg bg-slate-800 border border-slate-600 text-xs text-slate-200 hover:bg-slate-700 cursor-pointer flex items-center gap-1.5">
                  <Camera className="w-4 h-4" /> Camera
                  <input
                    type="file"
                    accept="image/*"
                    capture="environment"
                    onChange={handleFile}
                    className="hidden"
                  />
                </label>
              </div>
              {previewUrl && (
                <img
                  src={previewUrl}
                  alt="Preview"
                  className="mt-1 h-28 w-full object-cover rounded-lg border border-slate-700"
                />
              )}
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label className="text-[11px] font-medium text-slate-400 uppercase">
                  Road Coordinates
                </label>
                <button
                  type="button"
                  onClick={onPickOnMap}
                  className="text-[11px] text-cyan-400 hover:text-cyan-300 flex items-center gap-1 font-medium"
                >
                  <MapPin className="w-3.5 h-3.5" /> Pick on 3D Map
                </button>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <input
                  className="bg-slate-800 border border-slate-600 rounded px-2.5 py-1.5 text-xs font-mono"
                  placeholder="Latitude"
                  value={lat}
                  onChange={(e) => setLat(e.target.value)}
                />
                <input
                  className="bg-slate-800 border border-slate-600 rounded px-2.5 py-1.5 text-xs font-mono"
                  placeholder="Longitude"
                  value={lon}
                  onChange={(e) => setLon(e.target.value)}
                />
              </div>
            </div>

            <div className="flex items-start gap-2.5 pt-1">
              <input
                id="privacy"
                type="checkbox"
                checked={privacyConsent}
                onChange={(e) => setPrivacyConsent(e.target.checked)}
                className="w-4 h-4 mt-0.5 rounded border-slate-600 bg-slate-800 text-cyan-600"
              />
              <label htmlFor="privacy" className="text-[11px] text-slate-400 leading-relaxed">
                I consent under India&apos;s DPDP Act, 2023. Faces and license plates are blurred before storage; raw images auto-delete after 30 days.
              </label>
            </div>

            <button
              type="submit"
              disabled={submitting || !privacyConsent}
              className="w-full py-2.5 bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 rounded-lg font-semibold text-white text-sm shadow-lg"
            >
              {submitting ? "Verifying & Submitting…" : "Submit Report"}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
