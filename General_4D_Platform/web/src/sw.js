// Offline shell for the web client: the page, script and styles are kept so the app opens without a connection;
// public reference data (gazetteer look-ups, parcel tiles) are cached as they are used. Signed-in API calls are never cached.
const C = 'o3-shell-v5', D = 'o3-data-v3';
const SHELL = ['./', 'index.html', 'main.js', 'style.css', 'ol.css', 'manifest.webmanifest', 'icon-192.png'];
self.addEventListener('install', (e) => { e.waitUntil(caches.open(C).then((c) => Promise.all(SHELL.map((u) => fetch(u, { cache: 'reload' }).then((r) => r.ok && !r.redirected ? c.put(u, r) : null).catch(() => null)))).then(() => self.skipWaiting())); });
self.addEventListener('activate', (e) => { e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== C && k !== D).map((k) => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin || e.request.headers.has('Authorization')) return;
  if (u.pathname.startsWith('/app/cesium/')) return;   // the 3D library (about 20 MB) is left to the browser's own cache
  if (u.pathname.startsWith('/app/')) {
    e.respondWith(fetch(e.request).then((r) => { if (r.ok) { const cp = r.clone(); caches.open(C).then((c) => c.put(e.request, cp)); } return r; })
      .catch(() => caches.match(e.request, { ignoreSearch: true }).then((r) => r || caches.match('index.html'))));
  } else if (u.pathname.startsWith('/api/gazetteer/') || u.pathname.startsWith('/tiles/') || u.pathname.startsWith('/lite')) {
    e.respondWith(fetch(e.request).then((r) => { if (r.ok) { const cp = r.clone(); caches.open(D).then((c) => c.put(e.request, cp)); } return r; }).catch(() => caches.match(e.request)));
  }
});
