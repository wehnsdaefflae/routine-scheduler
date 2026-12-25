// Web Push, which reaches this browser with the console closed: the per-browser subscription
// through the service worker (/sw.js), and the presence beat that holds a push back while somebody
// is AT the console. The daemon sends the pushes (daemon/push.py).

import { api } from "/static/data/api.js";
import { syncWorkerToken } from "/static/data/auth.js";

const supported = () =>
  "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

/** This browser's live subscription, or null. */
async function subscription() {
  const reg = await navigator.serviceWorker.getRegistration("/");
  return reg ? reg.pushManager.getSubscription() : null;
}

const register = (sub) =>
  api("/api/push/subscribe", { method: "POST", body: { subscription: sub.toJSON() } });

function b64ToBytes(b64url) {
  const pad = "=".repeat((4 - (b64url.length % 4)) % 4);
  const raw = atob((b64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

export async function pushStatus() {
  if (!supported()) return { supported: false, subscribed: false };
  const sub = await subscription();
  return { supported: true, subscribed: !!sub, endpoint: sub?.endpoint };
}

/** Subscribe this browser, asking for the permission first. Throws with what stood in the way. */
export async function pushSubscribe() {
  if (!supported()) throw new Error("this browser does not support Web Push");
  if ((await Notification.requestPermission()) !== "granted")
    throw new Error("notification permission was denied");
  const { public_key } = await api("/api/push");
  const reg = await navigator.serviceWorker.register("/sw.js");
  await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: b64ToBytes(public_key),
  });
  await register(sub);
  await syncWorkerToken();      // sw.js re-registers on rotation, and needs a credential to do it
  return sub;
}

/** Tell the server the live subscription again. A browser may rotate one without firing the event
 *  sw.js heals on, leaving the server a dead endpoint while the browser says "subscribed"; the
 *  POST is an upsert, so it changes nothing when nothing drifted. */
export async function pushReconcile() {
  const sub = await subscription();
  if (!sub) return;
  await register(sub).catch(() => {});   // read-only or offline: the next open heals it
  await syncWorkerToken();
}

export async function pushUnsubscribe() {
  const sub = await subscription();
  if (!sub) return;
  await api("/api/push/unsubscribe", { method: "POST",
    body: { endpoint: sub.endpoint } }).catch(() => {});
  await sub.unsubscribe();
}

const PRESENCE_MS = 30000;      // three beats inside the daemon's window (PRESENCE_S)

function beat() {
  // FOREGROUND ONLY: a console left open on another desktop is not a person looking at it
  if (document.hidden) return;
  api("/api/push/present", { method: "POST", body: {} }).catch(() => {});
}

/** Beat now, on every return to the foreground, and on a floor. While the beats arrive the daemon
 *  defers a push — the ask is already on this screen — and sends it once they lapse unanswered. */
export function startPresence() {
  beat();
  document.addEventListener("visibilitychange", beat);
  setInterval(beat, PRESENCE_MS);
}
