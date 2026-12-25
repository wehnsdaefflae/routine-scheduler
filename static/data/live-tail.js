// A transcript tail that survives its connection: a REST catch-up to an authoritative byte offset,
// then a live stream from that offset. A dropped stream backs off, catches up over REST (skipping
// what the dead stream already delivered) and reopens at the new offset, so nothing is lost and
// nothing arrives twice. A stream the server REFUSES (its cap on open sockets) takes the same path:
// the reader sees content slightly behind until a slot frees, never a blank page.

import { api } from "/static/data/api.js";
import { backoffMs, liveStream, openStreamCount } from "/static/data/live-stream.js";
import { trace } from "/static/data/trace.js";

/**
 * Start tailing at once; returns `{ resume, stop }`.
 *   page(offset)    the REST path answering {events, offset}
 *   events(offset)  the live-stream path emitting `transcript`, `state` and `end`
 *   offset          where to begin
 *   onEvent, onState, onEnd   what the stream carried
 *   onStatus        "live" | "reconnecting" | "ended"
 *   onGone          the resource answered 404 (pruned, archived): the tail has stopped for good
 */
export function liveTail({ page, events, offset = 0, onEvent, onState, onStatus, onEnd, onGone }) {
  let base = offset;       // last byte offset confirmed by a REST page
  let seen = 0;            // events delivered by the stream since `base` (skip on catch-up)
  let source = null, timer = null, retry = 0, stopped = false, ended = false;
  let openedAt = 0, seenSinceOpen = 0;   // how long each stream lived, and what it carried

  const status = (s) => { if (!stopped && onStatus) onStatus(s); };
  const close = () => {
    if (source) { try { source.close(); } catch { /* already closed */ } source = null; }
  };

  async function catchUp() {
    const { events: evs, offset: next } = await api(page(base));
    // The view may have gone while the page was in flight, and its onEvent acts on the WINDOW (a
    // followed transcript scrolls), so a page delivered now would move whatever replaced it.
    if (stopped) return;
    for (const ev of evs.slice(seen)) onEvent(ev);
    base = next;
    seen = 0;
  }

  function open() {
    if (stopped || ended) return;
    source = liveStream(events(base), {
      transcript: (ev) => { retry = 0; seen += 1; seenSinceOpen += 1; onEvent(ev); },
      state: (s) => { retry = 0; if (onState) onState(s); },
      end: () => { ended = true; close(); status("ended"); if (onEnd) onEnd(); },
      onopen: () => { openedAt = Date.now(); seenSinceOpen = 0; status("live"); },
      onerror: () => {
        if (stopped || ended) return;
        const streamsAtDrop = openStreamCount();   // BEFORE close() uncounts the dying stream
        close();
        reconnect(streamsAtDrop);
      },
    });
  }

  function reconnect(streamsAtDrop = openStreamCount()) {
    status("reconnecting");
    if (retry === 0) {
      // the first drop only: retries of one outage are no new evidence. Age and traffic tell an
      // idle-timeout kill from a mid-burst one, the open-stream count a burst under load.
      const detail = (openedAt
        ? `alive ${Math.round((Date.now() - openedAt) / 1000)}s, ${seenSinceOpen} events`
        : "before first open") + `, ${streamsAtDrop} streams open`;
      trace("reconnect", events(base), detail);
    }
    // ±25% jitter: tails killed together (a daemon restart) must not thunder back in lockstep
    const delay = backoffMs(retry) * (0.75 + Math.random() * 0.5);
    retry += 1;
    timer = setTimeout(kick, delay);
  }

  async function kick() {
    if (stopped || ended) return;
    try { await catchUp(); } catch (err) {
      if (stopped) return;   // stopped while the page was in flight: nobody to report to
      if (err.status === 404) { stopped = true; if (onGone) onGone(); return; }
      reconnect();
      return;
    }
    open();
  }

  // The browser knows when connectivity returns: retry now, not at the end of the backoff.
  const onOnline = () => {
    if (stopped || ended || source) return;
    clearTimeout(timer);
    retry = 0;
    kick();
  };
  window.addEventListener("online", onOnline);

  kick();

  return {
    /** Re-attach to a resource that ENDED and has more to say: a conversation is one run resumed
     *  in place, so the next message continues at the same offset. A tail begun anew would
     *  render the whole thread again. No-op while live, and after stop(). */
    resume() {
      if (stopped || !ended) return;
      ended = false;
      retry = 0;
      clearTimeout(timer);
      kick();
    },
    /** The view's teardown; final. */
    stop() {
      stopped = true;
      close();
      clearTimeout(timer);
      window.removeEventListener("online", onOnline);
    },
  };
}
