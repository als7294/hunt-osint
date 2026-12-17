// Minimal service worker: it makes Hunt installable (Chrome and Edge want one with a fetch handler). It caches
// nothing: every request goes to the network, so the app is never stale and no case data is stored offline.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
