// A relayed noVNC screen, as the console's pages and docks open one: the shared browser's, and
// every routine's in the virtual machine. The server half is `rsched/web/screens/`, which spells the
// prefixes too.
//
// EVERY SCREEN LOADS THROUGH THE CONSOLE'S OWN ORIGIN, never from the configured address: a page
// served over https may not open the insecure socket a raw upstream needs, while a same-origin one
// inherits the console's TLS.

import { api } from "/static/data/api.js";

export const BROWSER = "browser-view";
export const MACHINE = "machine-view";

/** Mint the screen's PASS, before any frame of it is created. It is a cookie, because noVNC fetches
 *  its assets and opens its socket with URLs it builds itself, and a cookie is what a browser attaches
 *  to those unasked. Scoped to the screen's own relay path, so one screen's opens no other. */
export async function grantPass(prefix) {
  await api(`/api/${prefix}/pass`, { method: "POST", body: {} });
}

/** The socket, relative to the console's root. One upstream serves every screen of the machine, and
 *  a token picks which. A `lease` picks a screen of the machine that was opened for this page, and the
 *  machine stays awake for as long as that socket is open; a token alone holds nothing. */
function socketPath(prefix, { token, lease }) {
  const query = new URLSearchParams(lease ? { lease } : token ? { token } : {}).toString();
  return `${prefix}/websockify${query ? `?${query}` : ""}`;
}

/** The frame's address. No credential of the console rides in it. `host` and `port` are named although
 *  they are this console's own: without a host, the machine's noVNC resolves `path` against the
 *  frame's own URL and the browser's from the root, and only the root is served. */
export function screenSrc(prefix, { viewOnly = false, token = "", lease = "" } = {}) {
  const query = new URLSearchParams({ autoconnect: "1", resize: "scale", host: location.hostname });
  if (location.port) query.set("port", location.port);
  query.set("path", socketPath(prefix, { token, lease }));
  if (viewOnly) query.set("view_only", "1");
  return `/${prefix}/vnc.html?${query}`;
}

/** Is there a SCREEN at the other end? Only a BYTE says so: noVNC's page loads and the relay accepts
 *  the socket with the upstream dead, while a live screen sends its version banner unprompted. The
 *  probe's socket is closed before a frame opens its own, so it never adds a viewer. */
export function relayReachable(prefix, { token = "", timeoutMs = 6000 } = {}) {
  return new Promise((resolve) => {
    const url = new URL(`/${socketPath(prefix, { token })}`, location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(url, "binary");
    const answer = (reachable) => {              // the first answer counts; a promise ignores the rest
      clearTimeout(timer);
      socket.close();
      resolve(reachable);
    };
    const timer = setTimeout(() => answer(false), timeoutMs);
    socket.onmessage = () => answer(true);
    socket.onerror = () => answer(false);
    socket.onclose = () => answer(false);
  });
}
