// The engine's default operation limits (`action_limits` on /api/status), read once per page load on
// first use: they are constants of the running process, and a page with no transcript asks nothing.
//
// UNKNOWN is a state, not a zero: until the read lands nothing is claimed about a deadline, because
// a made-up limit and a made-up "no deadline" are both wrong. Once it has landed, a kind the server
// does not name has no operation limit.

import { api } from "/static/data/api.js";

let limits = null;                        // the served map, or null while unknown
let started = false;
const waiting = new Set();

function load() {
  started = true;
  api("/api/status").then((s) => {
    limits = s?.action_limits && typeof s.action_limits === "object" ? s.action_limits : {};
    for (const cb of [...waiting]) cb();
    waiting.clear();
  }).catch(() => {
    // still unknown, never a substitute number; the next question asks again
    started = false;
  });
}

/** The seconds `action` is measured against — its own `timeout_s`, else its kind's default — or null
 *  when it has no limit OR none is known yet (`limitsKnown()` tells those apart). */
export function limitFor(action) {
  if (!started) load();
  // these read the util catalog; they run no util, so its limit is not theirs
  if (action.kind === "util" && ["list", "show", "search"].includes(action.name)) return null;
  const fallback = limits?.[action.kind];
  if (!fallback) return null;
  const own = Number(action.timeout_s);
  return Number.isFinite(own) && own > 0 ? own : Number(fallback);
}

/** Have the served limits landed? False means "nothing is known about any deadline yet". */
export function limitsKnown() {
  if (!started) load();
  return limits !== null;
}

/** Call `cb` once, when the limits land (immediately if they already have). */
export function onLimits(cb) {
  if (limitsKnown()) cb();
  else waiting.add(cb);
}
