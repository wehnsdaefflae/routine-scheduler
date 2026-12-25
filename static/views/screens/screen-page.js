// What the two relayed-screen pages share: a head, one read of whether this instance publishes such
// a screen, and the pass every frame of it needs.

import { grantPass } from "/static/components/screens/relay.js";
import { api } from "/static/data/api.js";
import { el, emptyState, skeleton } from "/static/lib/util.js";

/**
 * Draw the page's head into `view` and establish that its screen can be opened. Returns
 * `{ box, status }` — the box to fill and the `/api/status` read — or null once the box says why
 * there is nothing to open.
 *
 * `relay` is the screen's prefix (relay.js), `published(status)` whether one is configured,
 * `unpublished` the `[title, detail]` said when not, and `refused` the `[title, reason]` said when
 * no pass could be minted.
 */
export async function openScreenPage(view, { title, about, relay, published, unpublished, refused }) {
  const box = el("div", { class: "mt" }, skeleton(["100%", "100%"]));
  view.append(el("div", { class: "page-head" },
    el("div", {}, el("h1", {}, title), el("div", { class: "sub" }, about))), box);

  let status;
  try { status = await api("/api/status"); }
  catch (err) {
    box.replaceChildren(emptyState("✕", "Couldn't reach the daemon", err.message));
    return null;
  }
  if (!published(status)) {
    // a legitimate state, not a failure: most instances have no such screen
    box.replaceChildren(emptyState("◌", ...unpublished),
      el("div", { class: "row mt" },
        el("a", { class: "btn small primary", href: "#/settings?section=server" }, "open Settings")));
    return null;
  }
  // Without the pass every request a frame makes is refused, and the frame would show the reader
  // the API's own refusal.
  try { await grantPass(relay); }
  catch (err) {
    const [headline, reason] = refused;
    box.replaceChildren(emptyState("✕", headline, `${err.message} — ${reason}`));
    return null;
  }
  return { box, status };
}
