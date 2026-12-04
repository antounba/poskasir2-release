// POSKasir V2 - Offline-First App Shell Service Worker
// Menyimpan aset statis & shell UI agar aplikasi tetap dapat dibuka saat internet putus.
// API (/api/*), upload (/uploads/*), webhook (/v1.0/*), dan Print Agent lokal (:5100) TIDAK pernah di-cache di sini.

const CACHE_NAME = 'poskasir-v2-shell-v1';
const SHELL_URLS = [
  '/',
  '/index.html',
  '/config.js',
  '/manifest.webmanifest',
  '/favicon.ico',
  '/favicon.svg',
  '/icons.svg',
];

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) =>
      Promise.allSettled(
        SHELL_URLS.map((url) =>
          fetch(new Request(url, { cache: 'reload' }))
            .then((res) => (res && res.ok ? cache.put(url, res) : null))
            .catch(() => null)
        )
      )
    )
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith('poskasir-v2-shell-') && key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (!req || req.method !== 'GET') return;

  const url = new URL(req.url);
  // Abaikan request cross-origin (misal Local Print Agent http://127.0.0.1:5100 atau Google Fonts)
  if (url.origin !== self.location.origin) return;

  // Jangan pernah meng-cache endpoint dinamis / SSE / upload / webhook
  if (
    url.pathname.startsWith('/api/') ||
    url.pathname.startsWith('/uploads/') ||
    url.pathname.startsWith('/v1.0/') ||
    url.pathname === '/sw.js'
  ) {
    return;
  }

  // Navigasi SPA & runtime config.js -> Network-First dengan fallback cache
  if (req.mode === 'navigate' || url.pathname === '/config.js' || url.pathname === '/index.html') {
    event.respondWith(
      fetch(req)
        .then((networkRes) => {
          if (networkRes && networkRes.ok) {
            const copy = networkRes.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy)).catch(() => {});
          }
          return networkRes;
        })
        .catch(async () => {
          const cached = await caches.match(req);
          if (cached) return cached;
          if (req.mode === 'navigate') {
            return (await caches.match('/index.html')) || (await caches.match('/')) || Response.error();
          }
          return Response.error();
        })
    );
    return;
  }

  // Aset statis (/assets/*, ikon, manifest) -> Cache-First dengan pengisian jaringan
  const isStaticAsset =
    url.pathname.startsWith('/assets/') ||
    url.pathname.includes('/pos-app/dist/assets/') ||
    url.pathname.endsWith('.webmanifest') ||
    url.pathname.endsWith('.svg') ||
    url.pathname.endsWith('.ico') ||
    url.pathname.endsWith('.png') ||
    url.pathname.endsWith('.woff2');

  if (isStaticAsset) {
    event.respondWith(
      caches.match(req).then((cached) => {
        if (cached) return cached;
        return fetch(req).then((networkRes) => {
          if (networkRes && networkRes.ok) {
            const copy = networkRes.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy)).catch(() => {});
          }
          return networkRes;
        });
      })
    );
  }
});
