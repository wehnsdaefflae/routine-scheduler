// Fetch + live-stream wrappers with bearer-token auth. The token lives in localStorage; when it
// is missing or rejected, an in-page gate overlay collects it and pending requests retry — no
// window.prompt, no lost navigation. A live stream is a WebSocket that mints a short-lived ticket
// per connection (the WebSocket API sends no headers).

import { storage } from "/static/util.js";

const KEY = "rsched_token";

export function getToken() {
  return (storage.get(KEY) || "").trim();
}

// FastAPI's error `detail` is a plain string for our HTTPExceptions, but a LIST of
// {loc, msg, type} validation records for a 422 (an unknown or forbidden request field).
// `new Error(list)` stringifies to "[object Object]" — the opaque toast a rejected
// config-patch apply on the Decisions page showed (F392). Render whichever shape arrives as
// a legible one-line message ("field: message; …") so every view's error toast is readable.
export function detailMessage(detail) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => {
      if (typeof d === "string") return d;
      const field = Array.isArray(d?.loc) ? d.loc[d.loc.length - 1] : null;
      const msg = d?.msg || JSON.stringify(d);
      return field ? `${field}: ${msg}` : msg;
    }).join("; ");
  }
  return detail ? JSON.stringify(detail) : "";
}

function clearToken() {
  storage.remove(KEY);
  dropWorkerToken();
}

// ---- the service worker's copy of the token --------------------------------------------------
// A service worker cannot read localStorage, and sw.js has exactly one request to authenticate
// on its own: re-registering the push subscription when the browser rotates it. The Cache API is
// the only store both sides reach. THESE TWO LITERALS ARE PAIRED WITH static/sw.js — change them
// in one file only and push healing goes silently dead. Absent a secure context there is no
// `caches` at all; healing then waits for the next visit to Settings → Notifications.
const AUTH_CACHE = "rsched-auth";
const AUTH_ENTRY = "/__auth_token";

export async function syncWorkerToken() {
  const token = getToken();
  if (!token) return;
  try {
    const cache = await caches.open(AUTH_CACHE);
    await cache.put(AUTH_ENTRY, new Response(token));
  } catch { /* no Cache API here — the worker just cannot self-heal */ }
}

async function dropWorkerToken() {
  try { await caches.delete(AUTH_CACHE); } catch { /* nothing cached */ }
}

// ---- token gate: one overlay shared by every concurrent 401 --------------------------------
let gatePromise = null;

function requestToken(message) {
  if (gatePromise) return gatePromise;
  gatePromise = new Promise((resolve) => {
    const wrap = document.createElement("div");
    wrap.className = "token-gate";
    const panel = document.createElement("div");
    panel.className = "panel";
    const brand = document.createElement("div");
    brand.className = "tg-brand";
    const name = document.createElement("strong");
    name.textContent = "rsched";
    const sub = document.createElement("span");
    sub.className = "faint small";
    sub.textContent = "· access token required";
    brand.append(name, sub);
    const msg = document.createElement("div");
    msg.className = "tg-msg";
    msg.textContent = message;
    const hint = document.createElement("div");
    hint.className = "tg-msg faint";
    hint.textContent = "The token is in ~/.config/routine-scheduler/config.yaml on the server.";
    const input = document.createElement("input");
    input.type = "password";
    input.placeholder = "paste the API token";
    input.autocomplete = "off";
    const err = document.createElement("div");
    err.className = "tg-err";
    const btn = document.createElement("button");
    btn.className = "btn primary mt";
    btn.textContent = "connect";
    const submit = () => {
      const t = input.value.trim();
      if (!t) { err.textContent = "enter the token first"; return; }
      storage.set(KEY, t);
      syncWorkerToken();
      wrap.remove();
      gatePromise = null;
      resolve(t);
    };
    btn.addEventListener("click", submit);
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
    panel.append(brand, msg, hint, input, err, btn);
    wrap.append(panel);
    document.body.append(wrap);
    input.focus();
  });
  return gatePromise;
}

// The ONE authed-fetch loop (token prompt + one re-gate retry) every request shape shares —
// JSON calls, multipart uploads AND the binary blob fetches behind every artifact preview,
// thumbnail and file download. Returns the Response; the caller decides what to read off it.
//
// Nothing may fetch around this: an apiBlobUrl that carried the stored token itself used to
// fail a rotated token with a bare "401 Unauthorized" toast (or a silently removed image) and
// re-gate nobody, so the operator had to trigger some OTHER call to be offered the token
// field at all.
// F858: ONE observer of request latency, registered by trace.js. api.js measures and reports;
// it holds no policy — no floor, no store, no idea that a trace exists — because this module is
// the console's transport and every view imports it. The hook is one-directional, like
// openStreamCount: nothing here reads back, and an observer that throws is swallowed, since a
// measurement must never be able to break the request it measured.
let timingObserver = null;
export function onRequestTiming(fn) { timingObserver = fn; }

async function authedFetch(path, makeInit) {
  for (let attempt = 0; ; attempt++) {
    let token = getToken();
    if (!token) token = await requestToken("This console is token-protected. Sign in to continue.");
    // The clock starts BELOW the token gate on purpose. `requestToken` waits on the operator
    // typing — minutes, on a phone — and a clock started above it would make the slowest rows
    // in the store the ones where somebody was signing in.
    const started = performance.now();
    const resp = await fetch(path, makeInit(token));
    try { timingObserver?.(path, Math.round(performance.now() - started), resp.status); }
    catch { /* an observer may never break the request it observed */ }
    // 401 = no/garbage credential. 403 + insufficient_scope (app.py, RFC 6750) = a VALID
    // token of the wrong TIER: the routine bearer reads everything, so the console renders
    // whole and only the first mutation fails — without re-gating here that browser can
    // never reach the token field again (no devtools on a phone). Other 403s are ordinary
    // refusals of an authorized caller and must fall through to the toast.
    const wrongToken = resp.status === 401
      || (resp.status === 403
          && (resp.headers.get("WWW-Authenticate") || "").includes("insufficient_scope"));
    if (wrongToken && attempt === 0) {
      // Only the credential this request CARRIED is known bad. Requests sent before a sign-in
      // answer after it, and one of those clearing the token the operator just entered
      // re-opened the gate over a good token; a newer one is simply retried.
      if (getToken() === token) {
        clearToken();
        await requestToken(resp.status === 403
          ? "That is the routine token — read-only. Enter the operator's primary token."
          : "Token rejected — enter the current one.");
      }
      continue;
    }
    return resp;
  }
}

// JSON on top of the gate loop: the FastAPI `detail` shape is parsed HERE, because it is the
// JSON contract and not something a binary fetch can carry.
async function authedJson(path, makeInit) {
  const resp = await authedFetch(path, makeInit);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const err = new Error(detailMessage(data.detail) || `${resp.status} ${resp.statusText}`);
    err.status = resp.status;
    throw err;
  }
  return data;
}

// A body that is ALREADY serialized JSON — the one mistake api()'s signature invites (F524).
// api() stringifies unconditionally, so a caller that stringified first sends a JSON *string*
// where the endpoint expects an object: well-formed, transported fine, and wrong in a way
// nothing client-side can see (it surfaces as the endpoint's own 4xx, pointing at the server).
// A string that PARSES as an object or an array is the tell; a plain string body stays legal,
// because an endpoint may genuinely take one.
function looksPreSerialized(body) {
  if (typeof body !== "string") return false;
  const s = body.trim();
  if (!s.startsWith("{") && !s.startsWith("[")) return false;
  try {
    const parsed = JSON.parse(s);
    return parsed !== null && typeof parsed === "object";
  } catch {
    return false;   // not JSON at all — a plain string that happens to start with a brace
  }
}

export async function api(path, { method = "GET", body } = {}) {
  if (looksPreSerialized(body)) {
    throw new Error(
      "api() serializes the body for you — this one is already JSON. " +
      `Pass the object itself, not JSON.stringify(...): api(${JSON.stringify(path)}, ` +
      "{ method, body: yourObject }).");
  }
  return authedJson(path, (token) => ({
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  }));
}

// Multipart upload (message attachments): same token/gate handling as api(), but the body
// is a FormData — the browser sets the multipart boundary, so no Content-Type of ours.
export async function apiUpload(path, formData, extraHeaders = {}) {
  return authedJson(path, (token) => ({
    method: "POST", headers: { Authorization: `Bearer ${token}`, ...extraHeaders }, body: formData }));
}

// Authenticated binary fetch → object URL, for content that renders via src attributes
// (iframes, images, PDFs) where no Authorization header can ride along. The caller owns
// the URL's lifetime (URL.revokeObjectURL when done).
export async function apiBlobUrl(path) {
  const resp = await authedFetch(path,
    (token) => ({ headers: { Authorization: `Bearer ${token}` } }));
  if (!resp.ok) {
    const err = new Error(`${resp.status} ${resp.statusText}`);
    err.status = resp.status;
    throw err;
  }
  return { url: URL.createObjectURL(await resp.blob()), type: resp.headers.get("content-type") || "" };
}

// Live stream over a WebSocket (web/live/streams.py). Handlers are keyed by event name ("bus",
// "transcript", "state", "end"); "onopen"/"onerror" are the connection callbacks. The WebSocket
// API cannot send an Authorization header, and the bearer token in a query string would leak
// into access logs — so every connection first mints a SHORT-LIVED, single-use ticket
// (POST /api/stream-ticket) and sends that instead; a reconnect (app.js globalStream,
// stream.js liveTail) calls this again and mints a fresh one. Returns { close() } — usable
// before the connection is even up. Prefer liveTail for transcript tails.
//
// WebSockets, not EventSource (F606): over HTTP/1.1 a browser keeps ~6 connections per origin
// and an EventSource holds one for its whole life, so the global bus plus a tail per live view
// filled the pool by the fourth tab, which then never loaded. WebSockets are counted against a
// separate, far larger limit, so no number of tabs or live views starves the page's fetches.
// The SERVER caps concurrent sockets instead (web/live/ioload.py, close code 4429): a tail's polls
// cost daemon I/O threads, which the browser's limit never bounded. A refused socket arrives
// here as an ordinary close — `liveTail` retries it with backoff.
//
// onerror fires ONCE per stream, for a close this side did not ask for (the daemon restarting,
// a refused ticket, the network) — and also when the socket goes SILENT: the server pings every
// KEEPALIVE_MS while idle, so STALE_MS without a frame is a dead socket nobody closed (a
// suspended laptop, a changed network), which would otherwise look live forever.
//
// The open-stream gauge (F263) counts this page's live sockets; it is stamped into the
// `reconnect` and `freeze` traces so an audit can correlate either with how many were open.
const KEEPALIVE_MS = 15000;          // web/live/streams.py KEEPALIVE_S
const STALE_MS = 3 * KEEPALIVE_MS;

let openStreams = 0;
export function openStreamCount() { return openStreams; }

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
      if (frame.event === "ping" || frame.event === "onopen" || frame.event === "onerror") return;
      handlers[frame.event]?.(frame.data);
    };
    socket.onclose = (e) => fail(Object.assign(
      new Error(`the live stream closed (${e.code}${e.reason ? `: ${e.reason}` : ""})`),
      { code: e.code }));
  })();
  return { close: () => { closed = true; clearTimeout(watchdog); release(); socket?.close(); } };
}
