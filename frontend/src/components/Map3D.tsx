"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { Box, Layers } from "lucide-react";

export interface Hazard {
  id: number;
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
}

export interface RouteFeature {
  id: string;
  coords: [number, number][]; // [lon, lat]
  cost_m: number;
  label: string;
}

const STATUS_COLOR: Record<string, string> = {
  UNVERIFIED: "#94a3b8",
  PROVISIONAL: "#f59e0b",
  TRUSTED: "#ef4444",
  RESOLVED: "#8b5cf6",
};

function bearingBetween(p1: [number, number], p2: [number, number]): number {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const toDeg = (r: number) => (r * 180) / Math.PI;
  const lon1 = toRad(p1[0]);
  const lat1 = toRad(p1[1]);
  const lon2 = toRad(p2[0]);
  const lat2 = toRad(p2[1]);
  const y = Math.sin(lon2 - lon1) * Math.cos(lat2);
  const x =
    Math.cos(lat1) * Math.sin(lat2) -
    Math.sin(lat1) * Math.cos(lat2) * Math.cos(lon2 - lon1);
  return (toDeg(Math.atan2(y, x)) + 360) % 360;
}

export default function Map3D({
  hazards = [],
  routes = [],
  heatmapData = null,
  showHeatmap = false,
  pickMode = null,
  driving = false,
  flyToTarget = null,
  originPoint = null,
  destPoint = null,
  onHazardClick,
  onMapPick,
  onCenterChange,
  onDriveFinish,
  onOffRoute,
  onDrivePosition,
  simulatedPosition = null,
  simulationEnabled = false,
  simulationBearing = 0,
}: {
  hazards?: Hazard[];
  routes?: RouteFeature[];
  heatmapData?: GeoJSON.FeatureCollection | null;
  showHeatmap?: boolean;
  pickMode?: "origin" | "destination" | "report" | null;
  driving?: boolean;
  flyToTarget?: { lat: number; lon: number; zoom?: number; ts?: number } | null;
  originPoint?: [number, number] | null; // [lon, lat]
  destPoint?: [number, number] | null;   // [lon, lat]
  onHazardClick?: (h: Hazard) => void;
  onMapPick?: (lat: number, lon: number) => void;
  onCenterChange?: (lat: number, lon: number) => void;
  onDriveFinish?: () => void;
  onOffRoute?: (lat: number, lon: number) => void;
  onDrivePosition?: (lat: number, lon: number) => void;
  /** Simulated [lon, lat] position for auto-drive testing (no physical movement needed). */
  simulatedPosition?: [number, number] | null;
  /** When true, ignores real GPS and moves the drive puck along the route automatically. */
  simulationEnabled?: boolean;
  /** Bearing (degrees) for the simulated drive puck. */
  simulationBearing?: number;
}) {
  const mapRef = useRef<maplibregl.Map | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const hazardsRef = useRef(hazards);
  const routesRef = useRef(routes);
  const pickModeRef = useRef(pickMode);
  const onMapPickRef = useRef(onMapPick);
  const onHazardClickRef = useRef(onHazardClick);
  const onCenterChangeRef = useRef(onCenterChange);
  const onDriveFinishRef = useRef(onDriveFinish);
  const onOffRouteRef = useRef(onOffRoute);
  const onDrivePositionRef = useRef(onDrivePosition);
  const destinationRef = useRef(destPoint);
  const simulatedPositionRef = useRef<[number, number] | null>(null);
  const simulationEnabledRef = useRef(false);
  const simulationBearingRef = useRef(0);
  const driveMarkerRef = useRef<maplibregl.Marker | null>(null);
  const markerElementRef = useRef<HTMLDivElement | null>(null);
  const [navigationMessage, setNavigationMessage] = useState<string | null>(null);

  hazardsRef.current = hazards;
  routesRef.current = routes;
  pickModeRef.current = pickMode;
  onMapPickRef.current = onMapPick;
  onHazardClickRef.current = onHazardClick;
  onCenterChangeRef.current = onCenterChange;
  onDriveFinishRef.current = onDriveFinish;
  onOffRouteRef.current = onOffRoute;
  onDrivePositionRef.current = onDrivePosition;
  destinationRef.current = destPoint;
  simulatedPositionRef.current = simulatedPosition;
  simulationEnabledRef.current = simulationEnabled;
  simulationBearingRef.current = simulationBearing;

  const [initialized, setInitialized] = useState(false);
  const [is3D, setIs3D] = useState(true);
  const [darkMode, setDarkMode] = useState(false);

  const attachCustomLayers = useCallback((map: maplibregl.Map) => {
    // OpenFreeMap 3D extruded buildings source (non-fatal if offline)
    if (!map.getSource("openmaptiles")) {
      try {
        map.addSource("openmaptiles", {
          type: "vector",
          url: "https://tiles.openfreemap.org/planet",
        });
        map.addLayer({
          id: "3d-buildings",
          source: "openmaptiles",
          "source-layer": "building",
          type: "fill-extrusion",
          minzoom: 14,
          paint: {
            "fill-extrusion-color": darkMode ? "#1e293b" : "#cbd5e1",
            "fill-extrusion-height": ["coalesce", ["get", "render_height"], 12],
            "fill-extrusion-base": ["coalesce", ["get", "render_min_height"], 0],
            "fill-extrusion-opacity": 0.72,
          },
        });
      } catch {
        // fallback cleanly to 2D/hillshade if vector source unreachable
      }
    }

    // Future risk heatmap layer
    if (!map.getSource("future-heatmap")) {
      map.addSource("future-heatmap", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "future-heatmap-layer",
        type: "heatmap",
        source: "future-heatmap",
        layout: { visibility: showHeatmap ? "visible" : "none" },
        paint: {
          "heatmap-weight": ["coalesce", ["get", "risk"], 0.4],
          "heatmap-intensity": ["interpolate", ["linear"], ["zoom"], 6, 0.8, 10, 1.2, 16, 2.5],
          "heatmap-color": [
            "interpolate",
            ["linear"],
            ["heatmap-density"],
            0, "rgba(34,211,238,0)",
            0.2, "rgba(34,211,238,0.25)",
            0.4, "rgba(56,189,248,0.45)",
            0.65, "rgba(245,158,11,0.7)",
            1, "rgba(239,68,68,0.9)",
          ],
          "heatmap-radius": ["interpolate", ["linear"], ["zoom"], 6, 18, 8, 26, 10, 32, 14, 42, 16, 52],
          "heatmap-opacity": 0.78,
        },
      });
    }

    // Pulsing trusted halo
    if (!map.getSource("hazard-pulse")) {
      map.addSource("hazard-pulse", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "hazard-pulse-layer",
        type: "circle",
        source: "hazard-pulse",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, 16, 16, 36],
          "circle-color": "#ef4444",
          "circle-opacity": 0.25,
          "circle-stroke-width": 2,
          "circle-stroke-color": "#ef4444",
        },
      });
    }

    // Routes
    if (!map.getSource("route-fastest")) {
      map.addSource("route-fastest", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "route-fastest-layer",
        type: "line",
        source: "route-fastest",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": "#94a3b8",
          "line-width": 4,
          "line-dasharray": [2, 2],
          "line-opacity": 0.75,
        },
      });
    }

    if (!map.getSource("route-safest")) {
      map.addSource("route-safest", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "route-safest-glow",
        type: "line",
        source: "route-safest",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": "#06b6d4",
          "line-width": 10,
          "line-opacity": 0.25,
        },
      });
      map.addLayer({
        id: "route-safest-layer",
        type: "line",
        source: "route-safest",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": "#22d3ee",
          "line-width": 5,
          "line-opacity": 0.95,
        },
      });
    }

    // Hazard circles per status
    for (const status of ["UNVERIFIED", "PROVISIONAL", "TRUSTED", "RESOLVED"]) {
      const srcId = `hazards-${status.toLowerCase()}`;
      const layerId = `hazard-layer-${status.toLowerCase()}`;
      if (!map.getSource(srcId)) {
        map.addSource(srcId, {
          type: "geojson",
          data: { type: "FeatureCollection", features: [] },
        });
        map.addLayer({
          id: layerId,
          type: "circle",
          source: srcId,
          paint: {
            "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, 6, 16, 13],
            "circle-color": STATUS_COLOR[status] || "#94a3b8",
            "circle-stroke-color": "#ffffff",
            "circle-stroke-width": 2,
            "circle-opacity": status === "UNVERIFIED" ? 0.6 : 0.95,
          },
        });
      }
    }

    // Origin, Destination & Drive Puck markers
    if (!map.getSource("route-endpoints")) {
      map.addSource("route-endpoints", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "route-endpoints-layer",
        type: "circle",
        source: "route-endpoints",
        paint: {
          "circle-radius": 8,
          "circle-color": ["match", ["get", "kind"], "origin", "#22c55e", "#f97316"],
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 2.5,
        },
      });
    }

  }, [darkMode, showHeatmap]);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: {
        version: 8,
        sources: {
          osm: {
            type: "raster",
            tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
            tileSize: 256,
            attribution: "© OpenStreetMap contributors",
          },
          dem: {
            type: "raster-dem",
            tileSize: 512,
            url: "https://demotiles.maplibre.org/terrain-rgb/{z}/{x}/{y}.png",
          },
        },
        layers: [
          {
            id: "osm-layer",
            type: "raster",
            source: "osm",
            paint: {
              "raster-brightness-max": darkMode ? 0.45 : 1.0,
              "raster-saturation": darkMode ? -0.45 : 0.0,
              "raster-contrast": darkMode ? 0.2 : 0.0,
            },
          },
          { id: "terrain-hillshade", type: "hillshade", source: "dem" },
        ],
      },
      center: [76.6320, 8.9142], // Kollam (TKMCE) default; user can switch to Kottayam too
      zoom: 14.5,
      pitch: 55,
      bearing: -15,
      attributionControl: false,
    });

    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "bottom-right");
    map.addControl(new maplibregl.ScaleControl({}), "bottom-right");

    let layersInitialized = false;
    const initializeMapLayers = () => {
      if (layersInitialized) return;
      layersInitialized = true;
      try {
        attachCustomLayers(map);

        for (const status of ["unverified", "provisional", "trusted", "resolved"]) {
          const layerId = `hazard-layer-${status}`;
          map.on("mouseenter", layerId, () => {
            if (!pickModeRef.current) map.getCanvas().style.cursor = "pointer";
          });
          map.on("mouseleave", layerId, () => {
            map.getCanvas().style.cursor = pickModeRef.current ? "crosshair" : "";
          });
          map.on("click", layerId, (e) => {
            if (pickModeRef.current) return;
            if (!e.features?.length) return;
            const props = e.features[0].properties as any;
            const h: Hazard = {
              ...props,
              id: Number(props.id),
              lat: Number(props.lat),
              lon: Number(props.lon),
              trust: Number(props.trust),
              fresh_trust: Number(props.fresh_trust ?? props.trust),
              support: Number(props.support),
            };
            map.flyTo({ center: [h.lon, h.lat], zoom: 16.5, pitch: 60, duration: 900 });
            onHazardClickRef.current?.(h);
          });
        }

        map.on("click", (e) => {
          if (pickModeRef.current && onMapPickRef.current) {
            onMapPickRef.current(e.lngLat.lat, e.lngLat.lng);
          }
        });

        map.on("moveend", () => {
          const c = map.getCenter();
          onCenterChangeRef.current?.(c.lat, c.lng);
        });
      } catch (error) {
        console.error("Failed to initialize custom map layers", error);
      } finally {
        // Keep valid route and hazard layers in sync even if an optional layer fails.
        setInitialized(true);
      }
    };

    // `load` waits for every visible tile; a slow terrain/tile source can delay it
    // indefinitely. `style.load` is enough to safely attach and sync app layers.
    map.once("style.load", initializeMapLayers);
    map.once("load", initializeMapLayers);

    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
      setInitialized(false);
    };
  }, []);

  // Update dark/monsoon basemap filter dynamically
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !initialized) return;
    if (map.getLayer("osm-layer")) {
      map.setPaintProperty("osm-layer", "raster-brightness-max", darkMode ? 0.45 : 1.0);
      map.setPaintProperty("osm-layer", "raster-saturation", darkMode ? -0.45 : 0.0);
    }
    if (map.getLayer("3d-buildings")) {
      map.setPaintProperty("3d-buildings", "fill-extrusion-color", darkMode ? "#1e293b" : "#cbd5e1");
    }
  }, [darkMode, initialized]);

  // Cursor hint when picking coordinates on map
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.getCanvas().style.cursor = pickMode ? "crosshair" : "";
  }, [pickMode]);

  // Sync hazards data
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !initialized) return;
    const byStatus: Record<string, any> = {
      UNVERIFIED: { type: "FeatureCollection", features: [] },
      PROVISIONAL: { type: "FeatureCollection", features: [] },
      TRUSTED: { type: "FeatureCollection", features: [] },
      RESOLVED: { type: "FeatureCollection", features: [] },
      pulse: { type: "FeatureCollection", features: [] },
    };
    for (const h of hazards) {
      const feat = {
        type: "Feature",
        properties: h,
        geometry: { type: "Point", coordinates: [h.lon, h.lat] },
      };
      if (byStatus[h.status]) byStatus[h.status].features.push(feat);
      if (h.status === "TRUSTED") byStatus.pulse.features.push(feat);
    }
    for (const key of Object.keys(byStatus)) {
      const srcId = key === "pulse" ? "hazard-pulse" : `hazards-${key.toLowerCase()}`;
      const src = map.getSource(srcId) as maplibregl.GeoJSONSource | undefined;
      if (src) src.setData(byStatus[key]);
    }
  }, [hazards, initialized]);

  // Sync routes & fit map bounds
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !initialized) return;
    const fastest = routes.find((r) => r.label === "Fastest");
    const safest = routes.find((r) => r.label === "Safest");

    // Recreate route layers here if another optional map layer failed to initialize.
    if (!map.getSource("route-fastest")) {
      map.addSource("route-fastest", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
    }
    if (!map.getLayer("route-fastest-layer")) {
      map.addLayer({
        id: "route-fastest-layer",
        type: "line",
        source: "route-fastest",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#f8fafc", "line-width": 7, "line-opacity": 0.9 },
      });
    }
    if (!map.getSource("route-safest")) {
      map.addSource("route-safest", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
    }
    if (!map.getLayer("route-safest-glow")) {
      map.addLayer({
        id: "route-safest-glow",
        type: "line",
        source: "route-safest",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#0891b2", "line-width": 13, "line-opacity": 0.55 },
      });
    }
    if (!map.getLayer("route-safest-layer")) {
      map.addLayer({
        id: "route-safest-layer",
        type: "line",
        source: "route-safest",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#22d3ee", "line-width": 7, "line-opacity": 1 },
      });
    }

    const toGeoJson = (f?: RouteFeature): GeoJSON.FeatureCollection => ({
      type: "FeatureCollection",
      features:
        f && f.coords.length >= 2
          ? [{ type: "Feature", properties: { label: f.label }, geometry: { type: "LineString", coordinates: f.coords } }]
          : [],
    });

    (map.getSource("route-fastest") as maplibregl.GeoJSONSource | undefined)?.setData(toGeoJson(fastest));
    (map.getSource("route-safest") as maplibregl.GeoJSONSource | undefined)?.setData(toGeoJson(safest));
    const allCoords = [...(fastest?.coords || []), ...(safest?.coords || [])];
    if (allCoords.length >= 2) {
      const bounds = new maplibregl.LngLatBounds(allCoords[0], allCoords[0]);
      for (const c of allCoords) bounds.extend(c);
      map.fitBounds(bounds, { padding: { top: 90, bottom: 90, left: 410, right: 380 }, pitch: is3D ? 55 : 0, duration: 700 });
    }
  }, [routes, initialized, is3D]);

  // Origin & Destination markers
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !initialized) return;
    const features: GeoJSON.Feature[] = [];
    if (originPoint) {
      features.push({
        type: "Feature",
        properties: { kind: "origin" },
        geometry: { type: "Point", coordinates: originPoint },
      });
    }
    if (destPoint) {
      features.push({
        type: "Feature",
        properties: { kind: "dest" },
        geometry: { type: "Point", coordinates: destPoint },
      });
    }
    (map.getSource("route-endpoints") as maplibregl.GeoJSONSource | undefined)?.setData({
      type: "FeatureCollection",
      features,
    });
  }, [originPoint, destPoint, initialized]);

  // Future Risk Heatmap
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !initialized) return;
    const src = map.getSource("future-heatmap") as maplibregl.GeoJSONSource | undefined;
    if (src && heatmapData) src.setData(heatmapData);
    if (map.getLayer("future-heatmap-layer")) {
      map.setLayoutProperty("future-heatmap-layer", "visibility", showHeatmap ? "visible" : "none");
    }
  }, [heatmapData, showHeatmap, initialized]);

  // Fly to target (city switch or hazard click)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !initialized || !flyToTarget) return;
    map.flyTo({
      center: [flyToTarget.lon, flyToTarget.lat],
      zoom: flyToTarget.zoom ?? 15,
      pitch: is3D ? 55 : 0,
      duration: 900,
    });
  }, [flyToTarget, initialized, is3D]);

  // Follow live GPS (or simulated position) along the safest route corridor.
  // Sets up the drive marker once; ongoing position updates come from either
  // the GPS watch (real mode) or the sync effect below (simulation mode).
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !initialized) return;
    const safest = routesRef.current.find((r) => r.label === "Safest") || routesRef.current[0];

    if (!driving || !safest || safest.coords.length < 2) {
      if (!driving) {
        setNavigationMessage(null);
        driveMarkerRef.current?.remove();
        driveMarkerRef.current = null;
        markerElementRef.current = null;
      }
      return;
    }

    const coords = safest.coords;
    let lastRerouteAt = 0;
    let finished = false;

    const markerElement = document.createElement("div");
    markerElement.setAttribute("aria-label", "Your position");
    Object.assign(markerElement.style, {
      width: "34px",
      height: "34px",
      opacity: "0",
      display: "grid",
      placeItems: "center",
      borderRadius: "50%",
      background: "rgba(66, 133, 244, 0.2)",
      border: "2px solid #ffffff",
      boxShadow: "0 1px 8px rgba(15, 23, 42, 0.55)",
    });
    const arrowElement = document.createElement("div");
    Object.assign(arrowElement.style, {
      width: "17px",
      height: "23px",
      background: "#4285f4",
      clipPath: "polygon(50% 0%, 100% 100%, 50% 78%, 0% 100%)",
      filter: "drop-shadow(0 1px 1px rgba(15, 23, 42, 0.45))",
    });
    markerElement.appendChild(arrowElement);

    const driveMarker = new maplibregl.Marker({
      element: markerElement,
      anchor: "center",
      pitchAlignment: "viewport",
      rotationAlignment: "viewport",
    })
      .setLngLat(coords[0])
      .addTo(map);

    driveMarkerRef.current = driveMarker;
    markerElementRef.current = markerElement;

    const toMeters = (a: [number, number], b: [number, number]) => {
      const rad = (n: number) => (n * Math.PI) / 180;
      const dLat = rad(b[1] - a[1]);
      const dLon = rad(b[0] - a[0]);
      const value = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a[1])) * Math.cos(rad(b[1])) * Math.sin(dLon / 2) ** 2;
      return 6371000 * 2 * Math.atan2(Math.sqrt(value), Math.sqrt(1 - value));
    };

    const updatePosition = (current: [number, number], source: "gps" | "sim") => {
      if (finished) return;
      onDrivePositionRef.current?.(current[1], current[0]);
      const activeRoute = routesRef.current.find((route) => route.label === "Safest") || routesRef.current[0];
      const activeCoords = activeRoute?.coords?.length ? activeRoute.coords : coords;
      let nearestIndex = 0;
      let nearestDistance = Number.POSITIVE_INFINITY;
      activeCoords.slice(0, -1).forEach((start, index) => {
        const end = activeCoords[index + 1];
        const longitudeScale = 111320 * Math.cos((current[1] * Math.PI) / 180);
        const ax = (start[0] - current[0]) * longitudeScale;
        const ay = (start[1] - current[1]) * 110540;
        const bx = (end[0] - current[0]) * longitudeScale;
        const by = (end[1] - current[1]) * 110540;
        const dx = bx - ax;
        const dy = by - ay;
        const lengthSq = dx * dx + dy * dy;
        const t = lengthSq === 0 ? 0 : Math.max(0, Math.min(1, -(ax * dx + ay * dy) / lengthSq));
        const distance = Math.hypot(ax + t * dx, ay + t * dy);
        if (distance < nearestDistance) {
          nearestDistance = distance;
          nearestIndex = index;
        }
      });
      const next = activeCoords[Math.min(nearestIndex + 1, activeCoords.length - 1)];
      const b = bearingBetween(current, next);
      markerElement.style.opacity = "1";
      driveMarker.setLngLat(current);
      driveMarker.setRotation((b - map.getBearing() + 360) % 360);
      map.easeTo({ center: current, zoom: 16.5, pitch: 60, bearing: b, duration: source === "gps" ? 700 : 250 });

      const navMsg = source === "gps" ? `GPS active` : `Simulated drive`;
      setNavigationMessage(`${navMsg} • following safest route`);

      if (nearestDistance > 75 && Date.now() - lastRerouteAt > 15000) {
        lastRerouteAt = Date.now();
        setNavigationMessage("You are off route. Finding a safer route from your location…");
        onOffRouteRef.current?.(current[1], current[0]);
      }
      const destination = destinationRef.current;
      if (destination && toMeters(current, destination) <= 20) {
        finished = true;
        setNavigationMessage("You have arrived.");
        onDriveFinishRef.current?.();
      }
    };

    // In simulation mode, never start GPS watch — position comes from parent props via the sync effect.
    if (!simulationEnabledRef.current) {
      if (!navigator.geolocation) {
        setNavigationMessage("This device does not provide GPS navigation.");
        onDriveFinishRef.current?.();
        return;
      }
      setNavigationMessage("Waiting for a reliable GPS fix…");
      const watchId = navigator.geolocation.watchPosition(
        ({ coords: position }) => {
          if (finished || position.accuracy > 100) return;
          const current: [number, number] = [position.longitude, position.latitude];
          updatePosition(current, "gps");
        },
        () => {
          if (finished) return;
          finished = true;
          setNavigationMessage("GPS access failed. Allow location access and start navigation again.");
          onDriveFinishRef.current?.();
        },
        { enableHighAccuracy: true, maximumAge: 1500, timeout: 15000 }
      );
      return () => {
        navigator.geolocation.clearWatch(watchId);
        driveMarkerRef.current?.remove();
        driveMarkerRef.current = null;
        markerElementRef.current = null;
        finished = true;
      };
    }

    // Simulation mode: set initial puck position immediately.
    if (simulatedPositionRef.current) {
      console.log("[MAP3D] drive effect init sim puck", { pos: simulatedPositionRef.current });
      updatePosition(simulatedPositionRef.current, "sim");
    } else {
      console.log("[MAP3D] drive effect no sim position yet", { simulationEnabled: simulationEnabledRef.current });
    }
  }, [driving, initialized, simulationEnabledRef.current]);

  // Keep the simulated drive puck in sync when the parent updates its position/bearing.
  useEffect(() => {
    if (!simulationEnabledRef.current || !simulatedPositionRef.current) return;
    const map = mapRef.current;
    if (!map || !initialized || !driveMarkerRef.current || !markerElementRef.current) return;

    const current = simulatedPositionRef.current;
    const b = simulationBearingRef.current;
    markerElementRef.current.style.opacity = "1";
    driveMarkerRef.current.setLngLat(current);
    driveMarkerRef.current.setRotation((b - map.getBearing() + 360) % 360);
    map.easeTo({ center: current, zoom: 16.5, pitch: 60, bearing: b, duration: 200 });
    console.log("[MAP3D] sync sim puck", { current, bearing: b, opacity: markerElementRef.current.style.opacity });
  }, [simulatedPosition, simulationBearing, initialized]);

  const toggle3D = () => {
    const map = mapRef.current;
    const next = !is3D;
    setIs3D(next);
    map?.easeTo({ pitch: next ? 55 : 0, bearing: next ? -15 : 0, duration: 500 });
  };

  return (
    <div className="absolute inset-0 z-0">
      <div
        ref={containerRef}
        id="srp-map"
        className="w-full h-full"
      />

      {navigationMessage && (
        <div role="status" className="absolute bottom-4 left-1/2 z-20 -translate-x-1/2 rounded-lg border border-slate-600 bg-slate-900/95 px-3 py-2 text-xs text-white shadow-lg">
          {navigationMessage}
        </div>
      )}

      {/* Map view controls */}
      <div className="absolute bottom-24 right-3 z-20 flex flex-col gap-2">
        <button
          onClick={toggle3D}
          className={`px-2.5 py-2 rounded-lg border text-xs font-semibold shadow-lg backdrop-blur flex items-center gap-1.5 transition ${
            is3D
              ? "bg-cyan-600/90 border-cyan-400 text-white"
              : "bg-slate-900/90 border-slate-700 text-slate-200 hover:bg-slate-800"
          }`}
          title="Toggle 3D Perspective & Buildings"
        >
          <Box className="w-4 h-4" /> {is3D ? "3D" : "2D"}
        </button>
        <button
          onClick={() => setDarkMode((d) => !d)}
          className={`px-2.5 py-2 rounded-lg border text-xs font-semibold shadow-lg backdrop-blur flex items-center gap-1.5 transition ${
            darkMode
              ? "bg-indigo-600/90 border-indigo-400 text-white"
              : "bg-slate-900/90 border-slate-700 text-slate-200 hover:bg-slate-800"
          }`}
          title="Toggle Monsoon Dark / Street Map"
        >
          <Layers className="w-4 h-4" /> {darkMode ? "Dark" : "Street"}
        </button>
      </div>

      {/* Pick mode banner */}
      {pickMode && (
        <div className="absolute top-4 left-1/2 -translate-x-1/2 z-40 px-4 py-2 rounded-full bg-cyan-600 text-white text-xs font-semibold shadow-xl border border-cyan-300 animate-pulse">
          Click anywhere on the 3D map to set {pickMode} location
        </div>
      )}
    </div>
  );
}
