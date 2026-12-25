// ONE reader of item SUBJECTS (`R3361` → its one-line title) for the whole console, so that a
// reference can say what it names. Read once per session from /api/items: a subject does not change
// while somebody looks at it.
//
// Answers are SYNCHRONOUS, because prose is rendered inline and often before the read lands:
// `titleOf` answers from the cache or not at all, and `onTitles` lets a renderer fill in later.

import { api } from "/static/data/api.js";

const titles = new Map();   // id → subject
const waiting = new Set();
let loaded = false;
let inflight = null;

/** The subject of `id`, or "" when it is not known (yet, or at all). Never throws, never waits. */
export function titleOf(id) {
  return titles.get(String(id || "")) || "";
}

/** Has the one read landed? Lets a caller tell "no subject" from "not asked yet". */
export function titlesLoaded() {
  return loaded;
}

/** Run `fn` once the subjects are in (immediately if they already are). */
export function onTitles(fn) {
  if (loaded) { fn(); return; }
  waiting.add(fn);
}

/** Put subjects in without a round trip and mark the read done: the browser suite's seam. */
export function __seed(map) {
  for (const [id, title] of Object.entries(map || {})) titles.set(String(id), String(title));
  loaded = true;
}

/** Read every item's subject, once per session; a failed read is retried by the next call. `folded=1`
 *  because an item another one took over goes on being named in prose. */
export function loadRefTitles() {
  if (loaded || inflight) return inflight || Promise.resolve();
  inflight = api("/api/items?folded=1&limit=2000")
    .then((data) => {
      for (const row of (data && data.items) || []) {
        const id = String(row.id || "");
        const title = String(row.title || "").trim();
        if (id && title) titles.set(id, title);
      }
      loaded = true;
    })
    .catch(() => { /* a console that cannot read the index still renders every id as today */ })
    .finally(() => {
      inflight = null;
      for (const fn of waiting) { try { fn(); } catch { /* one bad subscriber, not the rest */ } }
      waiting.clear();
    });
  return inflight;
}
