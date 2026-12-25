// What every card of the pending bands shares: its heading row, its fold, and what one click on it
// does. Each card kind is its own module (goal-card.js, creation-card.js, …) and is built with the
// band's `{ reload, onChanged }`.

import { el, toast, toastError } from "/static/lib/util.js";

/** Run one click on a card: dead `buttons`, `run()`, then the band re-read.
 *
 *  A 404 means the ROW is gone — decided in another tab, or consumed by its run — so the band is
 *  re-read then too and no control comes back; `gone` names the row in the toast that says so.
 *  Any other failure leaves the row standing, so `rearm` hands its controls back. */
export async function bandAction(buttons, run, { gone, reload, onChanged,
  rearm = () => { for (const b of buttons) b.disabled = false; } }) {
  for (const b of buttons) b.disabled = true;
  try {
    await run();
  } catch (err) {
    if (err?.status !== 404) { toastError(err, 5000); rearm(); return; }
    toast(`${gone} is no longer there — nothing was done`, 5000);
  }
  await reload();
  onChanged?.();
}

/** A card's first line: what it is about, then its controls at the far end. */
export const cardHead = (title, ...controls) =>
  el("div", { class: "row", style: "gap:10px" },
    el("span", {}, ...title), el("span", { style: "margin-left:auto" }), ...controls);

/** The fold under a card's head, holding what is worth reading before deciding. */
export const cardFold = (summary, open, ...body) =>
  el("details", { class: "small mt", open: open || null },
    el("summary", { style: "cursor:pointer;color:var(--ink-2)" }, summary),
    el("div", { class: "small mt" }, ...body));
