// The Web Push service worker, served at /sw.js so its scope is the whole console. It turns pushes
// into notifications, a click into a focused page, and a subscription the browser rotated back into
// one the server knows. It caches nothing and works nothing offline: the daemon updates itself, and
// what is fresh is the server's to say.

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; }
  catch { data = { body: event.data && event.data.text() }; }
  const tag = data.tag || "rsched-decision";   // one notification per decision, however many pushes
  if (data.close) {
    // answered or withdrawn: clear the notification this tag raised, and show nothing
    event.waitUntil(self.registration.getNotifications({ tag })
      .then((ns) => ns.forEach((n) => n.close())));
    return;
  }
  event.waitUntil(self.registration.showNotification(data.title || "rsched", {
    body: data.body || "a routine needs a decision",
    tag,
    data: { url: data.url || "/#/questions" },
  }));
});

// A browser may retire a push subscription on its own. The server would learn of the dead endpoint
// only from its next push, which is lost, while the browser still says "subscribed" — so re-register
// here, on the spot. The two literals are PAIRED WITH static/data/auth.js (a worker cannot read
// localStorage): changed in one file alone, this goes silently dead.
const AUTH_CACHE = "rsched-auth";
const AUTH_ENTRY = "/__auth_token";

async function authHeaders() {
  const cache = await caches.open(AUTH_CACHE);
  const hit = await cache.match(AUTH_ENTRY);
  if (!hit) return null;                       // no credential cached — heal on the next visit
  const token = (await hit.text()).trim();
  return token ? { Authorization: `Bearer ${token}`, "Content-Type": "application/json" } : null;
}

self.addEventListener("pushsubscriptionchange", (event) => {
  event.waitUntil((async () => {
    const headers = await authHeaders();
    if (!headers) return;
    const old = event.oldSubscription && event.oldSubscription.endpoint;
    if (old) {
      await fetch("/api/push/unsubscribe", { method: "POST", headers,
        body: JSON.stringify({ endpoint: old }) }).catch(() => {});
    }
    // Chrome fires this event with neither subscription populated — re-subscribe ourselves
    // then, reusing the server's VAPID key (applicationServerKey takes the base64url string).
    let sub = event.newSubscription;
    if (!sub) {
      const info = await (await fetch("/api/push", { headers })).json();
      sub = await self.registration.pushManager.subscribe({
        userVisibleOnly: true, applicationServerKey: info.public_key });
    }
    await fetch("/api/push/subscribe", { method: "POST", headers,
      body: JSON.stringify({ subscription: sub.toJSON() }) });
  })());
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/#/questions";
  // navigate() works only on a window this worker CONTROLS, which a tab opened before it activated
  // is not: so a controlled window is focused and navigated, and failing that a new one opens.
  event.waitUntil((async () => {
    for (const w of await self.clients.matchAll({ type: "window" })) {
      try { await w.focus(); await w.navigate(url); return; }
      catch { /* the next window, else a new one */ }
    }
    await self.clients.openWindow(url);
  })());
});
