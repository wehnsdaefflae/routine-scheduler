// The attention classes on a ROUTINE CARD — the compact register of the same seven classes
// `components/decisions/attention-block.js` renders above a run's narrative (D289/D304).
//
// His order, 2026-11-14: "Lead with the seven classes as a labelled block at the top,
// narrative below it". A card is the other surface R3365 named, and it has room for a line
// rather than a block — so the label and the text are drawn, and the `detail` he would
// otherwise hunt for rides the hover. The full form stays on the run page, one click away.
//
// WHY A MODULE OF ITS OWN rather than four lines in routines/rows.js: that file is AT the
// house size bar and is shrink-only, so anything added there has to come out of something
// else — this prose included, which is the second reason it lives here. The block's own module
// took the same route for the same reason.
//
// MOUNTED IN BOTH REGISTERS of the routines page, and the "both" is load-bearing: the page
// OPENS on the table (`views/routines/page.js` starts `viewMode` as "list"; the card grid is behind
// a "▦ card view" button), so a strip only the card carried would have been invisible to him
// until he opted in — the opposite of rendering where the operator reads. Three browser guards
// failed against correct code until the table's last-run cell drew it too.
//
// ORDER IS THE SERVER'S. `readmodels/attention.py` returns his order (a)…(g); sorting here
// would be a second judgement nobody asked for, and the two surfaces would disagree.
//
// EMPTY RENDERS NOTHING, exactly as the block does: a routine whose last run held nothing for
// him reads as it did before this existed. That is what makes the strip a lead and not a frame.

import { el } from "/static/lib/util.js";
import { mdInline } from "/static/lib/md.js";

// The class ids, by the single letter the server sends. The words are WORDING and live with
// the surface; the classification is the read model's.
const SHORT = {
  a: "decide",
  b: "unexpected",
  c: "message",
  d: "goal",
  e: "blocked",
  f: "pivot",
  g: "dead end",
};

/** One class as a line: his short label, the row's own text (markdown, as the run wrote it),
 *  `detail` in the title. The text is held to two lines and a CLICK opens the rest — a phone has
 *  no hover, so the hover can never be the only way to the content. */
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

/** The card strip, or null when the run held nothing he needs to see. */
export function attentionCompact(rows) {
  if (!Array.isArray(rows) || !rows.length) return null;
  return el("div", { class: "att-compact", "data-attention-compact": "" }, ...rows.map(mark));
}
