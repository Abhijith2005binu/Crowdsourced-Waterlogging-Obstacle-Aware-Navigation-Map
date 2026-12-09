/// <reference lib="webworker" />
/// <reference lib="serviceworker" />

const CACHE_NAME = "srp-v2";
const ASSETS = ["/", "/index.html", "/manifest.json"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(ASSETS))
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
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

self.addEventListener("activate", (event) => {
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
