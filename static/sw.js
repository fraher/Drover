// herdr-voice service worker.
// Goal: the PWA ALWAYS runs the latest pushed code when online.
// Strategy: network-first for the page + static assets (cache is only an offline
// fallback); /api/* is never touched (live data). A new sw.js takes over
// immediately (skipWaiting + clients.claim) and the page reloads once.
const CACHE = 'hv-cache-v1';

self.addEventListener('install', () => { self.skipWaiting(); });

self.addEventListener('activate', (e) => {
  e.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)));
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;                       // never intercept POST/PUT etc.
  let url;
  try { url = new URL(req.url); } catch { return; }
  if (url.origin !== self.location.origin) return;        // same-origin only
  if (url.pathname.startsWith('/api/')) return;           // live data: straight to network

  if (req.mode === 'navigate') {                          // the HTML page: network-first, cached per path
    const key = url.pathname || '/';                      // ignore ?k=/?v= so tokened URLs share one entry
    e.respondWith((async () => {
      try {
        const fresh = await fetch(req);
        try { (await caches.open(CACHE)).put(key, fresh.clone()); } catch {}
        return fresh;
      } catch {
        return (await caches.match(key)) || (await caches.match('/')) || Response.error();
      }
    })());
    return;
  }

  e.respondWith((async () => {                            // static assets: network-first, cache fallback
    try {
      const fresh = await fetch(req);
      if (fresh && fresh.ok) { try { (await caches.open(CACHE)).put(req, fresh.clone()); } catch {} }
      return fresh;
    } catch {
      return (await caches.match(req)) || Response.error();
    }
  })());
});
