// The attention rows of attention-block.js where there is room for a line each: a routine's card
// and its table row. Same rows, same server order, a shorter word per class.

import { el } from "/static/lib/util.js";
import { mdInline } from "/static/lib/md.js";

//: The short word for each class id the server sends.
const SHORT = {
  a: "decide",
  b: "unexpected",
  c: "message",
  d: "goal",
  e: "blocked",
  f: "pivot",
  g: "dead end",
};

/** One row as a mark, held to two lines. A click opens the rest: `detail` also rides the tooltip,
 *  but a phone has no hover. */
function mark(r) {
  const times = r.occurrences > 1 ? ` ×${r.occurrences}` : "";
  const label = SHORT[r.class] || r.class;
  const node = el("span", { class: "att-mark", "data-att-class": r.class,
                            title: r.detail || r.text || label },
    el("span", { class: "att-mark-label" }, label),
    el("span", { class: "att-mark-text" }, mdInline(`${r.text || ""}${times}`)));
  node.onclick = () => node.classList.toggle("open");
  return node;
}

/** The strip, or null when the run held nothing the operator needs to see. */
export function attentionCompact(rows) {
  if (!Array.isArray(rows) || !rows.length) return null;
  return el("div", { class: "att-compact", "data-attention-compact": "" }, ...rows.map(mark));
}
