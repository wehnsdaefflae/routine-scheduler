// The Browser page: the shared browser's screen, full height and INTERACTIVE — signing a session in
// needs a keyboard. The corner dock is its read-only mirror.

import { BROWSER, screenSrc } from "/static/components/screens/relay.js";
import { el } from "/static/lib/util.js";
import { openScreenPage } from "/static/views/screens/screen-page.js";

/** Hands the upstream's address over as text. It is no link: the upstream answers only to a bearer
 *  token, which a browser cannot attach to a navigation. */
function copyAddress(url) {
  const label = "copy upstream address";
  const btn = el("button", { class: "btn small", type: "button",
    title: "the upstream needs a bearer token, so it cannot be opened from a browser tab — "
      + "the screen above is relayed through this console instead",
    onclick: async () => {
      try { await navigator.clipboard.writeText(url); btn.textContent = "copied"; }
      catch { btn.textContent = url; }           // no clipboard permission: show it to select
      setTimeout(() => { btn.textContent = label; }, 2000);
    } }, label);
  return btn;
}

export async function render(view) {
  const page = await openScreenPage(view, {
    title: "Browser",
    about: "the shared signed-in browser the routines drive — watch it, or take the keyboard",
    relay: BROWSER,
    published: (status) => status.browser_view_url,
    unpublished: ["No browser screen is published",
      "The shared browser runs headless inside the container. To watch it, serve its noVNC "
      + "page (websockify, usually port 6080) somewhere this console can reach, then set "
      + "that address under Settings → Server → browser screen (noVNC) URL."],
    refused: ["Couldn't get access to the screen",
      "the browser screen needs a pass from this console, and minting it failed."],
  });
  if (!page) return;
  const url = page.status.browser_view_url;
  page.box.replaceChildren(
    el("div", { class: "row", style: "gap:8px;align-items:center" },
      el("span", { class: "faint small" }, "relayed through this console · ",
        el("code", { class: "small" }, url)),
      copyAddress(url)),
    // no clipboard controls here: noVNC's own sidebar moves text over the screen's connection
    el("div", { class: "mt browser-screen-wrap" },
      el("iframe", { src: screenSrc(BROWSER), class: "browser-screen" })));
}
