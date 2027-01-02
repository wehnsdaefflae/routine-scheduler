// UI traces: what the console records about its own use, for the audit that improves it — clicks (by
// visible label), navigations, error toasts, uncaught errors, stream reconnects, main-thread
// freezes, slow requests, page loads and view renders. Never a free-text input value.
//
// Fire-and-forget: batched, and sent with fetch `keepalive` when the page goes (sendBeacon carries
// no Authorization header). Each event carries the time it HAPPENED; batching decides only when it
// is sent.

import { onRequestTiming } from "/static/data/api.js";
import { getToken } from "/static/data/auth.js";
import { openStreamCount } from "/static/data/live-stream.js";
import { parseHash } from "/static/lib/router.js";

const FLUSH_MS = 5000;
const FLUSH_AT = 20;
const queue = [];
let timer = null;

function currentView() {
  return parseHash().path.slice(2).split("/")[0] || "conversations";
}

/** File one event. `kind` is from the server's closed set (web/diagnostics/traces.py KINDS), which
 *  drops any other. The time is taken here: a flush can carry minutes of events, and the interval
 *  between two is what their readers measure. */
export function trace(kind, target = "", detail = "") {
  queue.push({ kind, view: currentView(), ts: new Date().toISOString(),
               target: String(target).slice(0, 200),
               detail: String(detail).slice(0, 200) });
  if (queue.length >= FLUSH_AT) flush();
  else if (!timer) timer = setTimeout(flush, FLUSH_MS);
}

function flush(keepalive = false) {
  if (timer) { clearTimeout(timer); timer = null; }
  if (!queue.length) return;
  const token = getToken();
  if (!token) { queue.length = 0; return; }   // what happens before a sign-in is noise
  const events = queue.splice(0, FLUSH_AT * 2);
  fetch("/api/ui-trace", {
    method: "POST",
    keepalive,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ events }),
  }).catch(() => {});   // a trace that fails to send is never the reader's problem
}

/** Start recording. Called once, first thing at boot. */
export function installTracing() {
  window.addEventListener("hashchange", () => trace("nav", currentView()));
  document.addEventListener("click", (e) => {
    const el = e.target.closest("button, a[href^='#/']");
    if (!el) return;
    const label = (el.textContent || "").trim().slice(0, 40);
    if (label) trace("click", label);   // a button's or a link's own text — never a field's
  }, { capture: true, passive: true });
  window.addEventListener("error", (e) => trace("error", "js", String(e.message).slice(0, 200)));
  window.addEventListener("unhandledrejection",
    (e) => trace("error", "promise", String(e.reason).slice(0, 200)));
  window.addEventListener("pagehide", () => flush(true));
  installFreezeObserver();
  installRequestTiming();
  installLoadTiming();
  installRenderTiming();
}

// How long a view takes to settle after a navigation. The router swaps #view's children, so only
// the first page of a session has a browser `load`; every later one is timed here, by watching the
// DOM. "Settled" is a quiet period, and the observer disarms once it has reported, so a view that
// streams files one row per navigation too.
const SETTLE_MS = 150;
const RENDER_MAX_MS = 30000;   // a tab resuming from the background must not book its absence

function installRenderTiming() {
  const view = document.getElementById("view");
  if (!view || typeof MutationObserver === "undefined") return;
  let armed = false, startedAt = 0, quiet = null;
  const obs = new MutationObserver(() => {
    if (!armed) return;
    clearTimeout(quiet);
    quiet = setTimeout(() => {
      if (!armed) return;
      armed = false;
      const ms = Math.round(performance.now() - startedAt) - SETTLE_MS;
      if (ms < 0 || ms > RENDER_MAX_MS) return;
      trace("render", currentView(), `${ms}ms to settle`);
    }, SETTLE_MS);
  });
  obs.observe(view, { childList: true, subtree: true });
  window.addEventListener("hashchange", () => {
    clearTimeout(quiet);
    armed = true;
    startedAt = performance.now();
  });
}

// Requests over a floor: the console polls, and recording every request would bury the ones
// somebody waited on. api.js measures; what is worth a row is decided here.
const SLOW_REQUEST_MS = 1000;

// The PATH only: a query string can carry what somebody typed.
function endpointOf(path) { return String(path).split("?")[0]; }

// The clock runs on while a tab is hidden or the machine sleeps, so a duration that spans that is
// MARKED, not dropped: it is still evidence about the server, and a reader can filter on the mark.
// When the tab was last hidden is latched as it returns: by the time a response lands, the tab may
// look as if it had never been away.
// Where a slow request's time went, from the browser's own Resource Timing: `queued` is everything
// before the request was put on the wire — connection wait, and the wait for one of the browser's
// six connections per origin, which fifteen pollers and a burst of fetches contend for — and
// `server` is request to first byte. A row reading `queued 9,400ms, server 40ms` needs no handler
// sample at all. "" when the browser kept no entry: the buffer is finite and a cross-origin entry
// would be opaque, and a missing split must never cost the row its existing detail.
function requestSplit(path) {
  const entries = performance.getEntriesByType?.("resource") || [];
  for (let i = entries.length - 1; i >= 0; i--) {     // the newest answer for this path
    const e = entries[i];
    if (!String(e.name).endsWith(path) || !e.requestStart) continue;
    const ms = (v) => Math.round(Math.max(0, v));
    return `, queued ${ms(e.requestStart - e.startTime)}ms, `
         + `server ${ms(e.responseStart - e.requestStart)}ms`;
  }
  return "";
}

function installRequestTiming() {
  let lastHidden = null;
  document.addEventListener("visibilitychange", () => { lastHidden = performance.now(); });
  onRequestTiming((path, ms, status) => {
    if (ms < SLOW_REQUEST_MS) return;
    const slept = document.visibilityState === "hidden"
      || (lastHidden !== null && lastHidden >= performance.now() - ms);
    trace("slow", endpointOf(path),
          `${ms}ms, status ${status}, ${openStreamCount()} streams open`
          + requestSplit(path)
          + (slept ? ", backgrounded (wall clock, not server time)" : ""));
  });
}

// One row per page load, from the browser's Navigation Timing: when the server had answered, when the
// modules had run, when everything asked for was in. A tab in the background defers its `load`
// until it is looked at, so its milestone is reported as unavailable rather than as a false number.
function hiddenWhileLoading() {
  return document.visibilityState === "hidden" || document.visibilityState === "prerender";
}

function installLoadTiming() {
  // latched as it happens: by `load` the tab may be visible again
  let wasHidden = hiddenWhileLoading();
  const watch = () => { if (hiddenWhileLoading()) wasHidden = true; };
  document.addEventListener("visibilitychange", watch);
  window.addEventListener("load", () => {
    document.removeEventListener("visibilitychange", watch);
    // a timeout, so the `load` milestone itself has been written
    setTimeout(() => {
      const nav = performance.getEntriesByType?.("navigation")?.[0];
      if (!nav) return;
      const ms = (v) => Math.round(v || 0);
      const load = wasHidden || hiddenWhileLoading()
        ? "load unavailable (backgrounded)"
        : `load ${ms(nav.loadEventEnd)}ms`;
      trace("load", location.pathname,
            `response ${ms(nav.responseEnd)}ms, dom ${ms(nav.domContentLoadedEventEnd)}ms, `
            + load);
      flush();                                // a load row is worth its own POST
    }, 0);
  });
}

// Main-thread freezes, from the browser's Long Tasks API: the WORST block per window, over a floor
// that leaves out ordinary jank. The open-stream count says whether it came with stream fan-out.
const FREEZE_MIN_MS = 200;
const FREEZE_WINDOW_MS = 10000;

function installFreezeObserver() {
  if (typeof PerformanceObserver === "undefined") return;
  let worst = 0, lastReport = 0, pending = null;
  try {
    const obs = new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.duration < FREEZE_MIN_MS) continue;
        worst = Math.max(worst, Math.round(entry.duration));
        if (pending) continue;
        const wait = Math.max(0, FREEZE_WINDOW_MS - (Date.now() - lastReport));
        pending = setTimeout(() => {
          pending = null; lastReport = Date.now();
          const ms = worst; worst = 0;
          trace("freeze", "main-thread", `blocked ${ms}ms, ${openStreamCount()} streams open`);
        }, wait);
      }
    });
    obs.observe({ entryTypes: ["longtask"] });
  } catch { /* this browser reports no long tasks */ }
}
