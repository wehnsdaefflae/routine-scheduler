// A screen dock: a permanent, READ-ONLY corner preview of one relayed screen, in its slot of the
// #docks column (base.css), outside #view, so navigating neither rebuilds nor reconnects it. The
// browser dock and the machine dock are both this; they say which screen, and when there is one.
//
// It is an OVERLAY, so it rests open only where the page leaves a margin for it. Below that width it
// starts folded and a click-open folds again at the next route change; above, the choice is kept.
//
// It connects the first time it is SEEN, open and on screen: a preview nobody has looked at must not
// stream one. From then on it keeps the connection, folded too, until the screen to show changes.

import { api } from "/static/data/api.js";
import { backoffMs } from "/static/data/live-stream.js";
import { el, storage } from "/static/lib/util.js";
import { grantPass } from "/static/components/screens/relay.js";
import { createViewer } from "/static/components/screens/viewer.js";

//: The width from which the page leaves a margin beside its reading column (base.css agrees).
const WIDE = "(min-width: 1900px)";

/** The slot a dock may mount in, or null: `published(status)` says whether this instance has the
 *  screen at all, and only then is the nav link shown. Resolves once the screen's pass is granted;
 *  without one no frame could load, so there is no dock. */
export async function admittedSlot(slotId, { navId, prefix, published }) {
  const slot = document.getElementById(slotId);
  if (!slot) return null;
  // A daemon that is down says nothing about the screen, so it is asked again until it answers; a
  // refusal (4xx) is an answer.
  for (let retry = 0; ; retry++) {
    try {
      if (!published(await api("/api/status"))) return null;
      const navLink = document.getElementById(navId);
      if (navLink) navLink.hidden = false;
      await grantPass(prefix);
      return slot;
    } catch (err) {
      if (err.status >= 400 && err.status < 500) return null;
      await new Promise((resolve) => { setTimeout(resolve, backoffMs(retry)); });
    }
  }
}

/**
 * Build a dock in `slot` and return its controls:
 *   show(screen)          the screen to preview (viewer.js), or null; a new key drops the old
 *   setPresent(bool)      whether there is anything to preview (hidden when not)
 *   setSwitcher(node)     an optional control beside the title, shown while open
 *   setState(word)        an optional word beside the title, shown folded too
 *
 * `prefix` names the relay, `label` the title, `page` the route of the full, interactive screen. The
 * dock hides on that page. `storageKey` is where a wide console remembers open or folded.
 * `newTab` opens the dock's links to the full screen in a new tab, since it is read beside something
 * else. `releaseOnPage` hangs up while `page` is shown, for a page that IS the same screen: the hidden
 * dock would hold a second stream of it. `renewPass` is the viewer's.
 */
export function mountScreenDock(slot, { prefix, label, page, storageKey, frameTitle,
                                        newTab = false, releaseOnPage = false,
                                        renewPass = false }) {
  const wide = window.matchMedia(WIDE);
  let open = wide.matches && storage.get(storageKey) !== "0";
  let present = true;
  let target = null;             // the screen to preview; the viewer has it only once it was seen

  const fullPage = (cls, text, title) => el("a", { class: cls, href: page, title,
    ...(newTab ? { target: "_blank", rel: "noopener" } : {}) }, text);
  const state = el("span", { class: "sd-state", hidden: true });
  const extra = el("span", { class: "sd-extra" });
  const toggle = el("button", { class: "sd-toggle", type: "button" });
  const body = el("div", { class: "sd-body" });
  const viewer = createViewer(body, { prefix, frameTitle, fullPage, renewPass });
  slot.replaceChildren(el("div", { class: "sd-head" },
    fullPage("sd-title", label,
      `open the full screen${newTab ? " in a new tab" : ""} — that one takes the keyboard`),
    state, extra, toggle), body);

  const onPage = () => location.hash.startsWith(page);

  /** Bring the dock to its state, and connect if that is the first sight of its screen. */
  function settle() {
    slot.hidden = onPage() || !present;
    slot.classList.toggle("sd-collapsed", !open);
    body.hidden = !open;
    extra.hidden = !open;
    toggle.textContent = open ? "hide" : "show";
    toggle.title = open ? "collapse the preview" : `show the ${label.toLowerCase()} preview`;
    if (target && open && !slot.hidden) viewer.show(target);
  }

  function onRoute() {
    if (!onPage() && !wide.matches) open = false;
    if (releaseOnPage && onPage()) viewer.release();
    settle();
  }
  toggle.onclick = () => {
    open = !open;
    if (wide.matches) storage.set(storageKey, open ? "1" : "0");
    settle();
  };
  window.addEventListener("hashchange", onRoute);
  onRoute();

  return {
    show(screen) {
      target = screen;
      // a screen no longer shown must not stay connected behind a folded dock
      if (viewer.key !== screen?.key) viewer.release();
      settle();
    },
    setPresent(value) {
      present = value;
      settle();
    },
    setState(word) {
      state.textContent = word;
      state.hidden = !word;
    },
    setSwitcher(node) {
      // re-inserting the same node would snap an open <select> shut
      if (extra.firstChild !== node) extra.replaceChildren(...(node ? [node] : []));
    },
  };
}
