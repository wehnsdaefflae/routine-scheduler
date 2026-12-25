// Notifications while a console tab is open: one per open decision or standing proposal, opt-in per
// browser (Settings → Notifications). It reads the shared questions store, so it asks the server
// nothing of its own. The notifications that reach a CLOSED console are push.js.

import { loadQuestions, subscribeQuestions } from "/static/data/questions-store.js";
import { storage } from "/static/lib/util.js";

const ENABLED_KEY = "rsched_notify";        // "on" | anything else = off (opt-in)
const SEEN_KEY = "rsched_notify_seen";      // ids already notified
const SEEN_MAX = 200;

export const supported = () => "Notification" in window;
export const enabled = () =>
  supported() && storage.get(ENABLED_KEY) === "on" && Notification.permission === "granted";

/** Switch them on (asking for the permission) or off; resolves what they are now. */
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

/** Raise one notification — the only place in the console that constructs one — or do nothing while
 *  they are off: the caller states the event, not the policy. `tag` makes the same event raised
 *  from several open tabs ONE notification; `href` is the hash route a click opens.
 *
 *  Chrome on Android grants the permission but has no page constructor (it throws), so there the
 *  service worker raises it, if one is registered, and its click handler opens `data.url`. */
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
  // Here too, not only in show(): marking anything seen while notifications are off would skip the
  // backlog that is waiting when they are switched on.
  if (!enabled()) return;
  const seen = seenSet();
  let dirty = false;
  // Both wait on a person. A proposal's `pc-` id never collides with a question's, and the push
  // sender keys on the same two.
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
  if (dirty) storage.set(SEEN_KEY, JSON.stringify([...seen].slice(-SEEN_MAX)));
}

/** Notify of every snapshot of the questions store from now on. Called once, at boot. */
export function initNotifications() {
  if (!supported()) return;
  subscribeQuestions(check);
  loadQuestions().catch(() => { /* offline: the next snapshot notifies */ });
}
