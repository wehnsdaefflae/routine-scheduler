// Opening a file of a run in a NEW TAB without handing it this console's origin.
//
// A file is fetched with the bearer token and reaches the browser as a blob: URL, which carries the
// origin of the page that made it: a page a routine wrote, opened top-level from one, would run as
// this console, with the operator token and every API route in reach. So a tab gets the bytes as
// themselves only when their type cannot carry script, and anything else — html, svg, xml, a type
// not listed — inside a sandboxed frame, where its scripts run in an opaque origin.

import { apiBlobUrl } from "/static/data/api.js";
import { el } from "/static/lib/util.js";

// A PDF is passive because the browser refuses to render one in a sandboxed frame; an untyped
// download because a tab downloads it (which the frame would block) and never sniffs it into a page.
const PASSIVE = new RegExp("^\\s*(?:image/(?!svg\\b)[\\w.+-]+|audio/[\\w.+-]+|video/[\\w.+-]+"
  + "|application/pdf|application/octet-stream|text/plain)\\s*(?:;|$)", "i");

// How long a file handed to the browser keeps its object URL: the tab or the download has read it by
// then, and nothing says when it did.
const HANDOVER_MS = 60_000;
const REFUSAL_MS = 4000;

/** Where a new tab should open `url` — an object URL holding a file of MIME `type` — titled `name`:
 *  `href` is `url` itself for a passive type, else a sandboxing wrapper page. `revoke()` frees the
 *  wrapper; the caller owns both lifetimes and ends them together. */
export function newTabHref(url, type, name) {
  if (PASSIVE.test(type || "")) return { href: url, revoke() {} };
  // Built as a document and serialized, so the file name — the one value a routine chose — is escaped.
  const doc = document.implementation.createHTMLDocument(name || "file");
  const style = doc.createElement("style");
  style.textContent = "html,body{margin:0;height:100%}"
    + "iframe{display:block;border:0;width:100%;height:100%}";
  const frame = doc.createElement("iframe");
  // Downloads yes, same-origin never: the tab is a page the reader asked for, so a document in it
  // may save a file it made, while its origin stays its own.
  frame.setAttribute("sandbox", "allow-scripts allow-downloads");
  frame.setAttribute("src", url);
  doc.head.append(style);
  doc.body.append(frame);
  const page = new Blob([`<!doctype html>${doc.documentElement.outerHTML}`],
    { type: "text/html;charset=utf-8" });
  const href = URL.createObjectURL(page);
  return { href, revoke: () => URL.revokeObjectURL(href) };
}

function clickLink(attrs) {
  const a = el("a", attrs);
  document.body.append(a);
  a.click();
  a.remove();
}

/** Open a fetched file — apiBlobUrl's `{ url, type }` — in a new tab now. Returns newTabHref's answer,
 *  whose lifetime is the caller's. */
export function openTab({ url, type }, name) {
  const tab = newTabHref(url, type, name);
  clickLink({ href: tab.href, target: "_blank" });
  return tab;
}

/** Fetch the file at `route` and open it in a new tab, or save it with `download`; its object URLs are
 *  freed here. A failure is said for a moment in `said`, the node beside the control that was clicked,
 *  never as a dead tab: 400 is a path outside what the console serves, anything else a file that is no
 *  longer there. */
export async function openFile(route, name, said, { download = false } = {}) {
  try {
    const file = await apiBlobUrl(route);
    let tab = null;
    if (download) clickLink({ href: file.url, download: name });
    else tab = openTab(file, name);
    setTimeout(() => { URL.revokeObjectURL(file.url); tab?.revoke(); }, HANDOVER_MS);
  } catch (err) {
    const before = said.textContent;
    said.textContent = err.status === 400 ? "outside served scope" : "unavailable";
    setTimeout(() => { said.textContent = before; }, REFUSAL_MS);
  }
}
