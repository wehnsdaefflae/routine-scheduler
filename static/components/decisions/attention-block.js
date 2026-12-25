// What a run left that might need the operator, as a labelled block above its narrative. Every row
// carries its own content (`detail`: an ask's options, a met goal's evidence), so nothing is only
// referenced by an id. The order is the server's (readmodels/attention.py), never re-sorted here.

import { el } from "/static/lib/util.js";
import { mdInline } from "/static/lib/md.js";

//: The words for each class id the server sends.
const LABELS = {
  a: "context to decide",
  b: "unexpected event",
  c: "communication",
  d: "reached goal",
  e: "block the system cannot resolve",
  f: "pivot",
  g: "dead end",
};

function row(r) {
  const times = r.occurrences > 1 ? ` ×${r.occurrences}` : "";
  return el("div", { class: "att-row", "data-att-class": r.class },
    el("span", { class: "att-label" }, `${r.class} ${LABELS[r.class] || r.class}`),
    el("span", { class: "att-text" }, mdInline(`${r.text || ""}${times}`)),
    r.detail ? el("div", { class: "att-detail faint small" }, r.detail) : null);
}

/** The block, or null when there is nothing the operator needs to see. */
export function attentionBlock(rows) {
  if (!Array.isArray(rows) || !rows.length) return null;
  return el("div", { class: "att-block", "data-attention": "" }, ...rows.map(row));
}
