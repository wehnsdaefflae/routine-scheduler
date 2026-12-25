// The two polling loops of the console. Each asks only while its node is in the document: a view
// that forgets to stop one must not leave requests running for the rest of the tab's life.

import { newestRead } from "/static/lib/latest.js";

const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

/**
 * Keep `node` current while a run is live: `read(mayPaint)` now, then every `everyMs` while
 * `isLive()`, then — if `wantsLast(wasLive)` — once more, `lastMs` after the run was seen to have
 * ended, because its close-out writes after its last turn. `wasLive` says whether this poller ever
 * saw the run live; by default a run that ended before the page opened gets the first read alone.
 *
 * `read` paints; it asks `mayPaint()` after each await — false once the node has left, `stop()` ran
 * or a `refresh()` overtook this read — and keeps what is painted on a failure (a rejection is
 * swallowed, never the end of the loop). Returns `{ refresh, stop }`: `refresh()` reads now and
 * restarts the interval, `stop()` is final. The node may enter the document while the first read
 * is out, not later.
 */
export function pollWhileLive(node, read, { isLive = () => false, everyMs,
                                            lastMs = everyMs,
                                            wantsLast = (wasLive) => wasLive }) {
  const reads = newestRead();
  let stopped = false, timer = null, wasLive = Boolean(isLive()), lastRead = false;
  const mounted = () => !stopped && node.isConnected;

  function arm() {
    if (!mounted()) return;
    const live = Boolean(isLive());
    if (live) { wasLive = true; lastRead = false; }
    else if (lastRead || !wantsLast(wasLive)) return;
    timer = setTimeout(() => {
      if (!mounted()) return;
      lastRead = !live;
      cycle();
    }, live ? everyMs : lastMs);
  }

  async function cycle() {
    clearTimeout(timer);
    const isNewest = reads.begin();
    try { await read(() => mounted() && isNewest()); } catch { /* the next read may answer */ }
    if (isNewest()) arm();   // an overtaken read leaves the interval to the one that overtook it
  }

  cycle();
  return {
    refresh() { if (mounted()) cycle(); },
    stop() { stopped = true; clearTimeout(timer); },
  };
}

/**
 * Wait for something another party finishes — a sign-in, a restart: `step()` every `everyMs`
 * (the first at once with `immediate`) until it returns true. Resolves `"done"`, `"timeout"` once
 * `forMs` have passed, or `"gone"` when `node` left the document, which nothing may report on. A
 * step that throws ends the wait with its error.
 */
export async function pollUntil(node, step, { everyMs, forMs, immediate = false }) {
  const deadline = Date.now() + forMs;
  if (!immediate) await pause(everyMs);
  for (;;) {
    if (!node.isConnected) return "gone";
    if (Date.now() > deadline) return "timeout";
    if (await step()) return node.isConnected ? "done" : "gone";
    await pause(everyMs);
  }
}
