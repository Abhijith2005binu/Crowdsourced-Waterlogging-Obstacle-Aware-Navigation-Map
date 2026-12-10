/// <reference lib="webworker" />

const CACHE_NAME = "geoflux-v1";
const ASSETS = ["/", "/index.html", "/manifest.json", "/geoflux-icon.png", "/geoflux-logo.jpg"];

self.addEventListener("install", (event: any) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS))
  );
});

self.addEventListener("fetch", (event: any) => {
  const req: Request = event.request;
  const url = new URL(req.url);
  // Never cache API, WebSocket, or tile mutations
  if (req.method !== "GET" || url.pathname.startsWith("/api") || url.pathname.startsWith("/auth")) {
    return;
  }
  event.respondWith(
    caches.match(req).then((cached) => {
      if (cached) return cached;
      return fetch(req).then((resp) => {
        if (resp.ok && url.origin === self.location.origin) {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(req, clone));
        }
        return resp;
      });
    })
  );
});

self.addEventListener("activate", (event: any) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
});

self.addEventListener("sync", (event: any) => {
  if (event.tag === "sync-reports") {
    event.waitUntil(
      (self as any).clients.matchAll().then((clients: any[]) => {
        for (const client of clients) {
          client.postMessage({ type: "FLUSH_OFFLINE_REPORTS" });
        }
      })
    );
  }
});
