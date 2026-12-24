// Browser notifications for pending decisions — both tiers, opt-in (Settings → Notifications).
// Tier 1 (tab open): the Notification API driven by the shared questions store
//   (questions-store.js, which owns the one bus listener and the one fetch for every reader
//   of /api/questions); unseen open decisions and standing proposals notify once (keyed by
//   qid / proposal id, remembered in localStorage, OS-deduped via the notification tag).
// Tier 2 (tab closed): Web Push through the service worker at /sw.js — this module only
//   manages the per-browser subscription; the daemon sends the pushes (daemon/push.py).

import { api, syncWorkerToken } from "/static/api.js";
import { loadQuestions, subscribeQuestions } from "/static/questions-store.js";
import { storage } from "/static/util.js";

const ENABLED_KEY = "rsched_notify";        // "on" | anything else = off (opt-in)
const SEEN_KEY = "rsched_notify_seen";      // qids already notified, capped

export const supported = () => "Notification" in window;
export const enabled = () =>
  supported() && storage.get(ENABLED_KEY) === "on" && Notification.permission === "granted";

export async function setEnabled(on) {
  if (!supported()) return false;
  if (on && Notification.permission !== "granted"
      && (await Notification.requestPermission()) !== "granted") return false;
  storage.set(ENABLED_KEY, on ? "on" : "off");
  return on;
}

function seenSet() {
  try { return new Set(JSON.parse(storage.get(SEEN_KEY) || "[]")); }
  catch { return new Set(); }
}

/** Raise ONE tier-1 notification — the only place in the console that constructs one.
 *
 *  Two conventions ride every notification and both are easy to forget at a second call
 *  site: the `tag`, which is how the same event raised from three open tabs collapses into
 *  one OS notification, and the click, which focuses this window and navigates. `href` is a
 *  hash route; omitted, the notification is inert on click. Silently does nothing while
 *  notifications are off — the caller states the event, not the policy.
 *
 *  Chrome on Android grants the permission but has no page constructor — it throws "Illegal
 *  constructor" — so there the same notification is raised through the console's service
 *  worker (registered once Web Push is enabled), whose click handler opens `data.url` (the
 *  Decisions page when there is none). Without a worker that platform has no way to show one,
 *  and the event passes silently — it used to throw instead, before `check()` could store the
 *  decision as seen, so every later snapshot threw again at the same one. */
export function show(title, body, { tag, href } = {}) {
  if (!enabled()) return;
  const options = { body, ...(tag ? { tag } : {}) };
  try {
    const n = new Notification(title, options);
    if (href) n.onclick = () => { window.focus(); location.hash = href; n.close(); };
  } catch {
    navigator.serviceWorker?.getRegistration("/")
      .then((reg) => reg?.showNotification(title,
        { ...options, ...(href ? { data: { url: `/${href}` } } : {}) }))
      .catch(() => { /* nothing left to show it with */ });
  }
}

function check({ items, proposals = [] }) {
  // Checked here, not only in show(): while notifications are off nothing may be marked
  // seen, or switching them on would silently skip the backlog that is already waiting.
  if (!enabled()) return;
  const seen = seenSet();
  let dirty = false;
  // Questions and standing proposals both wait on a person; a proposal is keyed by its
  // `pc-` id, which never collides with a qid — the same keys the Web Push sender uses.
  const asks = [
    ...items.filter((q) => !q.answered && q.qid)
      .map((q) => [q.qid, `decision needed · ${q.routine}`, q.question]),
    ...proposals.map((p) => [p.id, `proposal · ${p.routine}`, p.summary]),
  ];
  for (const [key, title, text] of asks) {
    if (!key || seen.has(key)) continue;
    seen.add(key);
    dirty = true;
    show(title, (text || "").replace(/\s+/g, " ").slice(0, 160),
         { tag: `rsched-${key}`, href: "#/questions" });
  }
  if (dirty) storage.set(SEEN_KEY, JSON.stringify([...seen].slice(-200)));
}

export function initNotifications() {
  if (!supported()) return;
  subscribeQuestions(check);
  loadQuestions().catch(() => { /* offline: the next snapshot notifies */ });
}

// ---- tier 2: the per-browser Web Push subscription -------------------------------------------

const pushSupported = () =>
  "serviceWorker" in navigator && "PushManager" in window && supported();

function b64ToBytes(b64url) {
  const pad = "=".repeat((4 - (b64url.length % 4)) % 4);
  const raw = atob((b64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

// ---- presence: tell the daemon he is AT the console, so it holds a push back (D280) ----------
//
// Tier 2 exists for an operator who is AWAY. While he is HERE the ask is already on his
// Decisions page and on the header badge, so pushing his phone for it is the noise that trains
// a person to ignore the channel. The daemon holds a new push for `PRESENCE_S` after the last
// beat and sends it once that lapses with the ask still open — deferred, never dropped, and a
// withdrawal is never held (daemon/push.py).
//
// FOREGROUND ONLY, which is the whole point: `document.hidden` is true for a background tab,
// and a browser left open on another desktop is not a person looking at this page. Only the
// client knows that, which is why this is a POST of its own rather than a flag on the
// `/api/status` poll every reader makes.
const PRESENCE_MS = 30000;      // three beats inside the daemon's 90 s window

function beat() {
  if (document.hidden) return;
  api("/api/push/present", { method: "POST", body: {} }).catch(() => {});
}

/** Start the heartbeat: now, on every visibility change back to the foreground, and on a
 *  floor. Called once by the entry module.
 */
export function startPresence() {
  beat();
  document.addEventListener("visibilitychange", beat);
  setInterval(beat, PRESENCE_MS);
}

export async function pushStatus() {
  if (!pushSupported()) return { supported: false, subscribed: false };
  const reg = await navigator.serviceWorker.getRegistration("/");
  const sub = reg ? await reg.pushManager.getSubscription() : null;
  return { supported: true, subscribed: !!sub, endpoint: sub?.endpoint };
}

export async function pushSubscribe() {
  if (!pushSupported()) throw new Error("this browser does not support Web Push");
  if ((await Notification.requestPermission()) !== "granted")
    throw new Error("notification permission was denied");
  const { public_key } = await api("/api/push");
  const reg = await navigator.serviceWorker.register("/sw.js");
  await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: b64ToBytes(public_key),
  });
  await api("/api/push/subscribe", { method: "POST", body: { subscription: sub.toJSON() } });
  await syncWorkerToken();      // sw.js re-registers on rotation, and needs a credential to do it
  return sub;
}

export async function pushReconcile() {
  // The belt to sw.js's braces: Chrome has not always fired pushsubscriptionchange, so a
  // rotated subscription can leave the server holding a dead endpoint while the browser
  // reports itself subscribed. Re-POSTing the live one is an upsert keyed on the endpoint
  // (push.add_subscription), so this is a no-op whenever nothing drifted.
  const reg = await navigator.serviceWorker.getRegistration("/");
  const sub = reg && await reg.pushManager.getSubscription();
  if (!sub) return;
  await api("/api/push/subscribe", { method: "POST", body: { subscription: sub.toJSON() } })
    .catch(() => {});           // a read-only tier or an offline console heals on the next open
  await syncWorkerToken();
}

export async function pushUnsubscribe() {
  const reg = await navigator.serviceWorker.getRegistration("/");
  const sub = reg && await reg.pushManager.getSubscription();
  if (!sub) return;
  await api("/api/push/unsubscribe", { method: "POST",
    body: { endpoint: sub.endpoint } }).catch(() => {});
  await sub.unsubscribe();
}
