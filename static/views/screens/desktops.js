// The Desktops page: every running agent desktop — one VM per routine, conversation or background
// task — as a card with its INTERACTIVE screen, for the moment a routine is stuck on a dialog only a
// person can answer. The corner dock is the read-only glance.
//
// Cards are RECONCILED, never rebuilt: re-creating or even moving an <iframe> reloads it, which
// would drop the connection under the operator's hands at every poll.

import { confirmDialog } from "/static/components/ui/dialog.js";
import { DESKTOP, screenSrc } from "/static/components/screens/relay.js";
import { api } from "/static/data/api.js";
import { labelOf, loadDesktops, subscribeDesktops } from "/static/data/desktops-store.js";
import { fmtDur } from "/static/lib/format.js";
import { act, chip, el, emptyState, toast } from "/static/lib/util.js";
import { openScreenPage } from "/static/views/screens/screen-page.js";

// in the run chip's colours: up or booting is the machine working, powering off is idle
function stateChip(d) {
  if (d.stopping) return chip("stopping", "idle");
  if (!d.ready) return chip("starting", "starting");
  return chip("running", "running");
}

function metaLine(d) {
  return `slot ${d.slot ?? "?"} · up ${fmtDur(d.up_s) || "0s"} · idle ${fmtDur(d.idle_s) || "0s"}`;
}

function foldersLine(d) {
  const folders = d.folders || [];
  if (!folders.length) return el("div", { class: "faint small" }, "no folders mounted");
  return el("div", { class: "desktop-folders small" },
    el("span", { class: "faint" }, "folders "),
    ...folders.map((f) => el("span", { class: "desktop-folder mono",
      title: `${f.path || ""} → ${f.guest_path || ""}` },
      `${f.name}${f.rw ? "" : " (read-only)"} → ${f.guest_path || "?"}`)));
}

/** `{ card, vnc, update }` for one desktop; `vnc` is the screen token the card was made for.
 *  `update` repaints the words and mounts the screen once the desktop is ready; the frame is never
 *  touched again. */
function desktopCard(d) {
  const meta = el("span", { class: "mono small faint" });
  const chipBox = el("span", {});
  const folders = el("div", {});
  const screen = el("div", { class: "desktop-screen-wrap" });
  const stop = el("button", { class: "btn small danger", type: "button",
    title: "power this desktop off now — its next desktop command starts it again" }, "stop");
  // the confirm runs INSIDE act(), so a second press while its dialog is open asks nothing twice
  stop.onclick = () => act(stop, async () => {
    const ok = await confirmDialog(`Stop ${labelOf(d)}'s desktop? Whatever is open on it `
      + "closes now; its home folder is kept, and its next desktop command starts it again.",
      { confirmLabel: "stop" });
    if (!ok) return;
    const res = await api(`/api/desktops/${encodeURIComponent(d.name)}/stop`,
      { method: "POST", body: {} });
    toast(res.stopped ? "desktop stopped" : "that desktop was no longer running");
    loadDesktops();
  });
  const owner = d.owner?.href
    ? el("a", { href: d.owner.href, class: "desktop-owner" }, labelOf(d))
    : el("span", { class: "desktop-owner" }, labelOf(d));
  const card = el("section", { class: "panel desktop-card", "data-desktop": d.name },
    el("div", { class: "desktop-head" }, owner, chipBox, meta, stop),
    folders, screen);

  let framed = false;
  const update = (row) => {
    meta.textContent = metaLine(row);
    chipBox.replaceChildren(stateChip(row));
    folders.replaceChildren(foldersLine(row));
    if (framed) return;
    if (!row.vnc) {
      screen.replaceChildren(el("div", { class: "desktop-screen-note faint small" },
        "this desktop reported no usable screen token, so its screen cannot be opened"));
    } else if (!row.ready) {
      screen.replaceChildren(el("div", { class: "desktop-screen-note faint small" },
        "starting — the screen appears once the desktop is up"));
    } else {
      framed = true;
      screen.replaceChildren(el("iframe", { class: "desktop-screen",
        title: `${labelOf(row)} — desktop screen`, allow: "clipboard-read; clipboard-write",
        src: screenSrc(DESKTOP, { token: row.vnc }) }));
    }
  };
  update(d);
  return { card, vnc: d.vnc, update };
}

export async function render(view) {
  const page = await openScreenPage(view, {
    title: "Desktops",
    about: "each routine's own computer — watch it work, or take the keyboard",
    relay: DESKTOP,
    published: (status) => status.desktops,
    unpublished: ["No agent desktops are configured",
      "Routines get a desktop of their own from the desktop service (the `desktop` compose "
      + "profile). Point this console at it under Settings → Server → desktop broker URL and "
      + "desktop screen (noVNC) URL."],
    refused: ["Couldn't get access to the screens",
      "the desktop screens need a pass from this console, and minting it failed."],
  });
  if (!page) return undefined;

  const summary = el("div", { class: "faint small" });
  const problem = el("div", {});
  const list = el("div", { class: "desktop-list" });
  page.box.replaceChildren(summary, problem, list);
  const cards = new Map();          // desktop name → its card

  const unsubscribe = subscribeDesktops((fleet) => {
    if (!list.isConnected) return;
    problem.replaceChildren(fleet.error
      ? el("div", { class: "panel warn small" }, `couldn't read the desktops: ${fleet.error}`)
      : "");
    if (fleet.error) return;        // keep the screens: a failed poll is not a stopped desktop
    const rows = fleet.desktops || [];
    summary.textContent = slotsLine(rows.length, fleet);
    reconcile(list, cards, rows);
  });
  loadDesktops();
  return unsubscribe;
}

function slotsLine(used, { slots, idle_limit_s: idleLimit }) {
  const limit = idleLimit ? ` · a desktop stops after ${fmtDur(idleLimit)} idle` : "";
  return `${used} of ${slots ?? "?"} desktop slot${slots === 1 ? "" : "s"} in use${limit}`;
}

/** Bring `list` to `rows`: drop the card of a desktop that is gone, or that came back as another
 *  machine (a new screen token), update the rest in place and append the new. */
function reconcile(list, cards, rows) {
  const tokens = new Map(rows.map((d) => [d.name, d.vnc]));
  for (const [name, { card, vnc }] of cards) {
    if (!tokens.has(name) || tokens.get(name) !== vnc) { card.remove(); cards.delete(name); }
  }
  if (!rows.length) {
    list.replaceChildren(emptyState("◌", "No desktop is running",
      "Desktops start on a routine's first desktop command and stop on their own once idle."));
    return;
  }
  list.querySelector(":scope > .empty")?.remove();
  for (const d of rows) {
    const shown = cards.get(d.name);
    if (shown) { shown.update(d); continue; }
    const made = desktopCard(d);
    cards.set(d.name, made);
    list.append(made.card);         // appended, never re-ordered: moving a frame reloads it
  }
}
