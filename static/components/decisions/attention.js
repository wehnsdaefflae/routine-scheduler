// What a run left that might need the operator, in two sizes: a labelled block above its narrative,
// and a line per row where a routine's card or table row has room for no more. The rows and their
// order are the server's (readmodels/attention.py), never re-sorted here.

import { el } from "/static/lib/util.js";
import { mdInline } from "/static/lib/md.js";

//: The words for each class id the server sends: [in the block, in the strip].
const WORDS = {
  a: ["context to decide", "decide"],
  b: ["unexpected event", "unexpected"],
  c: ["communication", "message"],
  d: ["reached goal", "goal"],
  e: ["block the system cannot resolve", "blocked"],
  f: ["pivot", "pivot"],
  g: ["dead end", "dead end"],
};

const said = (r) => mdInline(`${r.text || ""}${r.occurrences > 1 ? ` ×${r.occurrences}` : ""}`);

/** One row of the block. It carries its own content (`detail`: an ask's options, a met goal's
 *  evidence), so nothing is only referenced by an id. */
function row(r) {
  return el("div", { class: "att-row", "data-att-class": r.class },
    el("span", { class: "att-label" }, `${r.class} ${WORDS[r.class]?.[0] || r.class}`),
    el("span", { class: "att-text" }, said(r)),
    r.detail ? el("div", { class: "att-detail faint small" }, r.detail) : null);
}

/** One row as a mark, held to two lines. A click opens the rest: `detail` also rides the tooltip,
 *  but a phone has no hover. */
function mark(r) {
  const label = WORDS[r.class]?.[1] || r.class;
  const node = el("span", { class: "att-mark", "data-att-class": r.class,
                            title: r.detail || r.text || label },
    el("span", { class: "att-mark-label" }, label),
    el("span", { class: "att-mark-text" }, said(r)));
  node.onclick = () => node.classList.toggle("open");
  return node;
}

const hasRows = (rows) => Array.isArray(rows) && rows.length > 0;

/** The block, or null when there is nothing the operator needs to see. */
export function attentionBlock(rows) {
  return hasRows(rows) ? el("div", { class: "att-block", "data-attention": "" }, ...rows.map(row)) : null;
}

/** The strip, or null when the run held nothing the operator needs to see. */
export function attentionCompact(rows) {
  return hasRows(rows)
    ? el("div", { class: "att-compact", "data-attention-compact": "" }, ...rows.map(mark)) : null;
}
