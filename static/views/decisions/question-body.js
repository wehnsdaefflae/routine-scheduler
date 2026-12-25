// A decision card's QUESTION BODY.
//
// An OPEN card renders the whole question: the operator reads every open decision in full before
// answering, so a height bound on it only cost a click per card. A SETTLED card folds its body
// behind its first line instead (views/decisions/page.js) — the receipts are where the page's height
// goes, and a receipt is read again only on purpose.

import { md } from "/static/lib/md.js";
import { linkifyReportRefs, linkifyRefs } from "/static/components/ui/ref-links.js";
import { linkifyDecisionRefs, supersedeNotes } from "/static/views/decisions/refs.js";
import { el } from "/static/lib/util.js";

/** One decision's question, rendered.
 *
 *  The text is MARKDOWN, block-rendered whoever wrote it: a run lays out what it found (a GFM
 *  table, a numbered list, a fenced snippet) before it asks, and inline those became literal
 *  pipes in the one place the user must read carefully. Finding/decision ids (F63, D14) link
 *  only in the audit's own voice (meta items); elsewhere a bare "D1" is a false positive — but
 *  REPORT ids link in every voice (R4232): an `R<n>` collides with no ordinary word, and a
 *  proposal's rationale cites the reports it came from, which is the content the operator can
 *  least go and look up from this page. A
 *  qid (`q-…`) links in every voice — it cannot be mistaken for prose — to the card in `items`
 *  it names, so "decline q-…" reads as that card's routine and first line. A card that
 *  REPLACES others, or that an open card would replace, says so above its text.
 */
export function questionText(q, items = []) {
  const node = linkifyDecisionRefs(el("div", { class: "q-text" }, md(q.question)), items);
  node.prepend(...supersedeNotes(q, items));   // a replacement's link, both ways (refs.js)
  return q.meta ? linkifyRefs(node) : linkifyReportRefs(node);
}
