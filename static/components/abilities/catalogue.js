// What the abilities panel and the rule picker share: both show what a subject holds over a catalogue
// of what it does not, and mark the rows a pending change would move.

import { el } from "/static/lib/util.js";
import { effectLine } from "/static/components/abilities/effect-line.js";

/** Mark `node` as staged where the draft departs from what is held, a removal apart from an addition.
 *  Returns whether it is staged. */
export function markStaged(node, { held, wanted }) {
  const staged = held !== wanted;
  node.classList.toggle("pending", staged);
  node.classList.toggle("pending-drop", staged && held);
  return staged;
}

/** The compact row of a library `doc` the subject does not hold: its checkbox, its name and what it
 *  would mean. `attrs` carry the row's address; `rest` follows the meaning. */
export function availableEntry(doc, box, attrs, ...rest) {
  return el("label", { class: "avail-row", ...attrs }, box,
    el("span", { class: "avail-name" }, doc.slug), effectLine(doc, false), ...rest);
}

/** The catalogue of `count` entries: standing open beside the held set on a wide screen, a closed
 *  fold on a narrow one, where it would stand between that set and the save. */
export function availableSection(count, ...entries) {
  const title = `Available · ${count}`;
  return window.matchMedia("(min-width: 861px)").matches
    ? el("div", {}, el("div", { class: "lbl mt" }, title), ...entries)
    : el("details", { class: "mt avail-fold" }, el("summary", { class: "lbl" }, title), ...entries);
}
