const CACHE_NAME = "smartspend-shell-v2";
const APP_SHELL = [
    "/static/style.css",
    "/static/script.js",
    "/static/manifest.webmanifest",
    "/static/app-icon-180.png",
    "/static/app-icon-192.png",
    "/static/app-icon-512.png",
    "/static/offline.html"
];

self.addEventListener("install", event => {
    event.waitUntil(
        caches.open(CACHE_NAME)
            .then(cache => cache.addAll(APP_SHELL))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener("activate", event => {
    event.waitUntil(
        caches.keys()
            .then(keys => Promise.all(
                keys.filter(key => key.startsWith("smartspend-shell-") && key !== CACHE_NAME)
                    .map(key => caches.delete(key))
            ))
            .then(() => self.clients.claim())
    );
});

self.addEventListener("fetch", event => {
    const request = event.request;
    const url = new URL(request.url);
    if (request.method !== "GET" || url.origin !== self.location.origin) return;
    if (url.pathname.startsWith("/api/")) return;

    if (request.mode === "navigate") {
        event.respondWith(
            fetch(request).catch(() => caches.match("/static/offline.html"))
        );
        return;
    }

    if (url.pathname.startsWith("/static/")) {
        event.respondWith((async () => {
            const cached = await caches.match(request);
            try {
                const fresh = await fetch(request);
                if (fresh.ok) {
                    const cache = await caches.open(CACHE_NAME);
                    await cache.put(request, fresh.clone());
                }
                return fresh;
            } catch (error) {
                if (cached) return cached;
                throw error;
            }
        })());
    }
});
