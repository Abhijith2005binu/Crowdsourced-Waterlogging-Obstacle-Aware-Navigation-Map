/**
 * IndexedDB offline report queue for weak-network resilience (Stage 1 PWA).
 */

import { api } from "./api";

const DB_NAME = "srp-offline-db";
const STORE_NAME = "queued_reports";
const DB_VERSION = 1;

export interface QueuedReportRecord {
  id?: number;
  lat: string;
  lon: string;
  obstacle_type: string;
  reported_severity: string;
  taken_at: string;
  imageBlob?: Blob | null;
  imageName?: string;
  imageType?: string;
  createdAt: number;
}

function openDB(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: "id", autoIncrement: true });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function queueOfflineReport(form: FormData): Promise<void> {
  const file = form.get("image");
  const record: QueuedReportRecord = {
    lat: String(form.get("lat") ?? ""),
    lon: String(form.get("lon") ?? ""),
    obstacle_type: String(form.get("obstacle_type") ?? "waterlogging"),
    reported_severity: String(form.get("reported_severity") ?? "wet"),
    taken_at: String(form.get("taken_at") ?? new Date().toISOString()),
    imageBlob: file instanceof File ? file : null,
    imageName: file instanceof File ? file.name : undefined,
    imageType: file instanceof File ? file.type : undefined,
    createdAt: Date.now(),
  };

  const db = await openDB();
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    tx.objectStore(STORE_NAME).add(record);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });

  if ("serviceWorker" in navigator && "SyncManager" in window) {
    try {
      const reg = await navigator.serviceWorker.ready;
      await (reg as any).sync.register("sync-reports");
    } catch {
      // ignore if background sync unsupported
    }
  }
}

export async function getQueuedReportCount(): Promise<number> {
  if (typeof indexedDB === "undefined") return 0;
  try {
    const db = await openDB();
    return await new Promise<number>((resolve) => {
      const tx = db.transaction(STORE_NAME, "readonly");
      const req = tx.objectStore(STORE_NAME).count();
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(0);
    });
  } catch {
    return 0;
  }
}

export async function flushOfflineReports(): Promise<number> {
  if (typeof indexedDB === "undefined" || !navigator.onLine) return 0;
  const db = await openDB();
  const records: QueuedReportRecord[] = await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readonly");
    const req = tx.objectStore(STORE_NAME).getAll();
    req.onsuccess = () => resolve(req.result || []);
    req.onerror = () => reject(req.error);
  });

  let flushed = 0;
  for (const rec of records) {
    try {
      const form = new FormData();
      form.append("lat", rec.lat);
      form.append("lon", rec.lon);
      form.append("obstacle_type", rec.obstacle_type);
      form.append("reported_severity", rec.reported_severity);
      form.append("taken_at", rec.taken_at);
      if (rec.imageBlob) {
        form.append(
          "image",
          new File([rec.imageBlob], rec.imageName || "offline.jpg", {
            type: rec.imageType || "image/jpeg",
          })
        );
      }
      await api.submitReport(form);
      if (rec.id !== undefined) {
        await new Promise<void>((resolve) => {
          const tx = db.transaction(STORE_NAME, "readwrite");
          tx.objectStore(STORE_NAME).delete(rec.id!);
          tx.oncomplete = () => resolve();
          tx.onerror = () => resolve();
        });
      }
      flushed += 1;
    } catch {
      // Stop on first network failure and retry later
      break;
    }
  }
  return flushed;
}
