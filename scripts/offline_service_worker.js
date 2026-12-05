// Generated bundle prepends CACHE and the complete content-addressed asset list.
const absolute = (path) => new URL(path, self.registration.scope).href;
const urls = new Set(ASSETS.map(absolute));

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then(async (cache) => {
    // Limit simultaneous large WASM wheel reads on mobile.
    for (let offset = 0; offset < ASSETS.length; offset += 4) {
      await cache.addAll(ASSETS.slice(offset, offset + 4).map(absolute));
    }
  }));
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      if (key.startsWith("horticalc-") && key !== CACHE) await caches.delete(key);
    }
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== new URL(self.registration.scope).origin) return;
  url.search = "";
  const key = event.request.mode === "navigate" && url.href === self.registration.scope
    ? absolute("index.html") : url.href;
  if (!urls.has(key)) return;
  event.respondWith(caches.open(CACHE).then(async (cache) => {
    const response = await cache.match(key);
    return response || new Response("Offline installation incomplete", { status: 503 });
  }));
});
