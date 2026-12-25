// One live stream over a WebSocket (web/live/streams.py), and the gauge of how many are open.
// WebSockets, never EventSource: over HTTP/1.1 an EventSource holds one of the ~6 connections a
// browser keeps per origin, so a few open tabs would starve the page's own requests. The SERVER
// caps the sockets instead (web/live/ioload.py, close code 4429); a refused one arrives here as an
// ordinary close, and the caller's backoff retries it.

import { api } from "/static/data/api.js";

const KEEPALIVE_MS = 15000;          // the server pings this often while idle (KEEPALIVE_S)
const STALE_MS = 3 * KEEPALIVE_MS;
const MAX_BACKOFF_MS = 15000;

let openStreams = 0;

/** How many live sockets this page holds; the traces carry it beside a reconnect or a freeze. */
export function openStreamCount() { return openStreams; }

/** The capped exponential wait before reconnect number `retry` (from 0). */
export function backoffMs(retry) { return Math.min(MAX_BACKOFF_MS, 1000 * 2 ** retry); }

/**
 * Open `path`. `handlers` are keyed by event name ("bus", "transcript", "state", "end"), beside
 * `onopen` and `onerror`. Returns `{ close() }`, usable before the socket is up; this never
 * reconnects — a caller opens a new stream.
 *
 * A socket sends no Authorization header, and a bearer token in a URL would land in access logs, so
 * every connection first mints a short-lived, single-use ticket.
 *
 * `onerror` fires ONCE, for a close this side did not ask for: the daemon restarting, a refused
 * ticket, the network — or silence. The server pings while idle, so STALE_MS without a frame is a
 * dead socket nobody closed (a suspended laptop), which would otherwise look live forever.
 */
export function liveStream(path, handlers) {
  let socket = null;
  let closed = false;   // this side closed it: nothing more is reported
  let failed = false;   // onerror already ran for this stream
  let counted = false;
  let watchdog = null;
  const release = () => { if (counted) { counted = false; openStreams -= 1; } };
  const fail = (err) => {
    if (closed || failed) return;
    failed = true;
    clearTimeout(watchdog);
    try { socket?.close(); } catch { /* already closed */ }
    handlers.onerror?.(err);   // before release(): the gauge still counts the dying stream
    release();
  };
  const arm = () => {
    clearTimeout(watchdog);
    watchdog = setTimeout(() => fail(new Error(`the live stream went silent for ${STALE_MS} ms`)),
                          STALE_MS);
  };
  (async () => {
    let ticket;
    try { ticket = (await api("/api/stream-ticket", { method: "POST" })).ticket; }
    catch (err) { fail(err); return; }
    if (closed) return;
    const sep = path.includes("?") ? "&" : "?";
    const scheme = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(`${scheme}//${location.host}${path}${sep}ticket=${encodeURIComponent(ticket)}`);
    counted = true; openStreams += 1;
    arm();
    socket.onopen = () => { arm(); handlers.onopen?.(); };
    socket.onmessage = (msg) => {
      arm();
      let frame;
      try { frame = JSON.parse(msg.data); } catch { return; }
      // a frame may never pose as a connection callback
      if (frame.event === "ping" || frame.event === "onopen" || frame.event === "onerror") return;
      handlers[frame.event]?.(frame.data);
    };
    socket.onclose = (e) => fail(Object.assign(
      new Error(`the live stream closed (${e.code}${e.reason ? `: ${e.reason}` : ""})`),
      { code: e.code }));
  })();
  return { close: () => { closed = true; clearTimeout(watchdog); release(); socket?.close(); } };
}
