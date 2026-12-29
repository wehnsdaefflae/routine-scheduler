// Every request the console makes: JSON, uploads and binary, through ONE authed fetch that asks for
// the token when it is missing or refused and then retries. Nothing may fetch around it — a caller
// carrying the stored token itself would fail on a rotated one and offer nobody the token field.
// (Live streams are live-stream.js; the token and its gate are auth.js.)

import { clearToken, getToken, requestToken } from "/static/data/auth.js";

/** FastAPI's error `detail` as one line: a string as it is, and the record LIST of a 422 as
 *  "field: message; …", which would otherwise print as "[object Object]". */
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

let timingObserver = null;

/** Register the ONE observer of request latency, called `(path, ms, status)` per response. This
 *  module only measures; what is worth recording is the observer's to say (trace.js). */
export function onRequestTiming(fn) { timingObserver = fn; }

async function authedFetch(path, makeInit) {
  for (let attempt = 0; ; attempt++) {
    let token = getToken();
    if (!token) token = await requestToken("This console is token-protected. Sign in to continue.");
    // the clock starts below the token gate, or it would measure somebody typing
    const started = performance.now();
    const resp = await fetch(path, makeInit(token));
    try { timingObserver?.(path, Math.round(performance.now() - started), resp.status); }
    catch { /* an observer may never break the request it observed */ }
    // 401 is no token or a bad one; a 403 with insufficient_scope is a VALID token of the wrong
    // tier (the read-only routine one), which must reach the token field too. Any other 403 is
    // an ordinary refusal.
    const wrongToken = resp.status === 401
      || (resp.status === 403
          && (resp.headers.get("WWW-Authenticate") || "").includes("insufficient_scope"));
    if (wrongToken && attempt === 0) {
      // Only the token this request CARRIED is known bad: one sent before a sign-in answers after
      // it, and must not clear the token just entered. A newer one is simply retried.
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

/** The JSON of an answer; a refusal throws its `detail`, with the HTTP `status` on the error. */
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

/** Is `body` JSON already? api() serializes, so a caller that did too would send a JSON *string*
 *  where the endpoint expects an object, and only the server could say so. A string that PARSES as
 *  an object or an array is the tell; any other string is a legal body. */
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

/** One JSON request; `body` is the object itself. Resolves the parsed answer. */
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

/** POST a FormData. No Content-Type here: the browser sets it, with the multipart boundary. */
export async function apiUpload(path, formData, extraHeaders = {}) {
  return authedJson(path, (token) => ({
    method: "POST", headers: { Authorization: `Bearer ${token}`, ...extraHeaders }, body: formData }));
}

/** Fetch a file as `{ url, type }`, an object URL for what renders through a `src` attribute, where
 *  no Authorization header can ride along. The CALLER revokes the URL. */
export async function apiBlobUrl(path) {
  const resp = await authedFetch(path,
    (token) => ({ headers: { Authorization: `Bearer ${token}` } }));
  if (!resp.ok) {
    // the refusal's own words, as authedJson gives them: a thumbnail that says only "404" reads as
    // "the model never got this file", when the server is saying WHICH door refused it and why
    const said = await resp.json().then((d) => detailMessage(d.detail)).catch(() => "");
    const err = new Error(said || `${resp.status} ${resp.statusText}`);
    err.status = resp.status;
    throw err;
  }
  return { url: URL.createObjectURL(await resp.blob()), type: resp.headers.get("content-type") || "" };
}
