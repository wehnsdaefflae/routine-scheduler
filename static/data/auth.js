// The console's bearer token: where it is kept, the copy the service worker reads, and the in-page
// gate that asks for one. Nothing here makes a request; api.js decides when a token is bad.

import { el, storage } from "/static/lib/util.js";

const KEY = "rsched_token";

export function getToken() {
  return (storage.get(KEY) || "").trim();
}

/** Drop a token the server refused, the worker's copy included. */
export function clearToken() {
  storage.remove(KEY);
  dropWorkerToken();
}

// A service worker cannot read localStorage, and sw.js has one request to authenticate on its own:
// re-registering the push subscription when the browser rotates it. The Cache API is the only store
// both reach. THESE TWO LITERALS ARE PAIRED WITH static/sw.js — changed in one file alone, push
// healing goes silently dead.
const AUTH_CACHE = "rsched-auth";
const AUTH_ENTRY = "/__auth_token";

/** Hand the worker the current token. Without a secure context there is no Cache API, and healing
 *  waits for the next visit to Settings → Notifications. */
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

let gate = null;   // the open gate's promise: every request refused meanwhile waits on the one

/** Ask for the token in an overlay, so nothing navigates away; resolves once one was entered. */
export function requestToken(message) {
  gate ||= new Promise((resolve) => {
    const input = el("input", { type: "password", placeholder: "paste the API token",
                                autocomplete: "off" });
    const err = el("div", { class: "tg-err" });
    const submit = () => {
      const token = input.value.trim();
      if (!token) { err.textContent = "enter the token first"; return; }
      storage.set(KEY, token);
      syncWorkerToken();
      wrap.remove();
      gate = null;
      resolve(token);
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
    const wrap = el("div", { class: "token-gate" }, el("div", { class: "panel" },
      el("div", { class: "tg-brand" }, el("strong", {}, "rsched"),
        el("span", { class: "faint small" }, "· access token required")),
      el("div", { class: "tg-msg" }, message),
      el("div", { class: "tg-msg faint" },
        "The token is in ~/.config/routine-scheduler/config.yaml on the server."),
      input, err, el("button", { class: "btn primary mt", onclick: submit }, "connect")));
    document.body.append(wrap);
    input.focus();
  });
  return gate;
}
