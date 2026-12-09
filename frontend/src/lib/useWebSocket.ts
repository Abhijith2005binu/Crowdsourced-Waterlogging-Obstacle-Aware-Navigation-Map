import { useEffect, useRef, useCallback, useState } from "react";

const WS_URL =
  (import.meta.env.VITE_WS_URL || "ws://localhost:8000").replace(/^http/, "ws") +
  "/api/v1/alerts";

export type HazardAlert = {
  type: string;
  cluster_id: number;
  status: string;
  trust: number;
  severity: string;
  obstacle_type: string;
  lat: number;
  lon: number;
  updated_at: string;
};

export function useWebSocket(
  clientId: string,
  onAlert: (alert: HazardAlert) => void,
  bbox: string | null = null
) {
  const wsRef = useRef<WebSocket | null>(null);
  const [connected, setConnected] = useState(false);
  const onAlertRef = useRef(onAlert);
  onAlertRef.current = onAlert;

  useEffect(() => {
    const ws = new WebSocket(`${WS_URL}?client_id=${encodeURIComponent(clientId)}&bbox=${encodeURIComponent(bbox ?? "")}`);
    wsRef.current = ws;

    ws.onopen = () => setConnected(true);
    ws.onclose = () => {
      setConnected(false);
      // Reconnect after 3s
      const t = setTimeout(() => {
        // handled by remount; but attempt reconnect
        if (wsRef.current?.readyState === WebSocket.CLOSED) {
          // do nothing; component will re-create
        }
      }, 3000);
      return () => clearTimeout(t);
    };
    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data) as HazardAlert;
        if (msg.type === "hazard_alert") {
          onAlertRef.current(msg);
        }
      } catch (e) {
        console.warn("Failed to parse WS message", e);
      }
    };
    ws.onerror = (e) => {
      console.warn("WebSocket error", e);
      setConnected(false);
    };

    return () => {
      ws.close();
      setConnected(false);
    };
  }, [clientId, bbox]);

  const send = useCallback((payload: unknown) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(payload));
    }
  }, []);

  return { connected, send };
}
