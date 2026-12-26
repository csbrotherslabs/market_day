// Deliberately cache only the anonymous, self-contained offline document.
const CACHE = 'market-day-offline-v3';
const OFFLINE = '/pwa/offline/';
self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const response = await fetch(OFFLINE, {credentials: 'omit', cache: 'reload', redirect: 'error'});
    if (!response.ok || response.headers.get('X-Market-Day-Public') !== 'offline-v1') throw new Error('Offline shell unavailable');
    await (await caches.open(CACHE)).put(OFFLINE, response);
  })());
});
self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    for (const key of await caches.keys()) {
      if (key.startsWith('market-day-offline-') && key !== CACHE) await caches.delete(key);
    }
    await self.clients.claim();
  })());
});
self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET' || request.mode !== 'navigate' || new URL(request.url).origin !== self.location.origin) return;
  event.respondWith(fetch(request, {cache: 'no-store'}).catch(async () => {
    return (await caches.match(OFFLINE, {cacheName: CACHE})) || new Response('You are offline. Reconnect to continue.', {status: 503, headers: {'Content-Type': 'text/plain'}});
  }));
});

