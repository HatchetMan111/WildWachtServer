/* WildWacht Service Worker – bewusst schlank: keine API-Caches, immer frisches UI. */
self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (
    event.request.method !== "GET" ||
    url.origin !== self.location.origin ||
    url.pathname.startsWith("/api/") ||
    url.pathname === "/health"
  ) {
    return;
  }
  event.respondWith(
    fetch(event.request).catch(
      () =>
        new Response(
          "WildWacht ist gerade offline. Bitte Netzwerk/Server prüfen.",
          { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } }
        )
    )
  );
});
