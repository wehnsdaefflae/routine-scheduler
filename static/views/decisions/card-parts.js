// The pieces an open decision's card and a settled one's receipt share, so both say the same thing
// about the same record.

import { revokeBlobs } from "/static/components/files/attachments.js";
import { mountInlineImages } from "/static/components/files/inline-images.js";
import { questionFileUrl } from "/static/components/decisions/question-files.js";
import { linkifyRefs, linkifyReportRefs } from "/static/components/ui/ref-links.js";
import { md } from "/static/lib/md.js";
import { chip, el } from "/static/lib/util.js";
import { linkifyDecisionRefs, supersedeNotes } from "/static/views/decisions/refs.js";

//: The object URLs of every picture mounted into a card's text. A page of decisions repaints on
//: each read of the store, discarding its cards: `revokeCardBlobs` goes with that discard and with
//: the view's teardown, so the set never grows with the polling.
const cardBlobs = [];

/** Free the images of the cards drawn so far — before a repaint replaces them, and at teardown. */
export function revokeCardBlobs() { revokeBlobs(cardBlobs); }

//: The types that are not a plain question: [label, chip state]. A root command is red, because a
//: run holds a command bound for a root login.
const TYPE_CHIPS = {
  "util-approval": ["util approval", "partial"],
  "command-approval": ["root command", "failed"],
  "request": ["access request", "partial"],
};

/** What kind of record this is, as chips. One born as a report names the report and who acts on
 *  the answer, which its text alone does not say. */
export const typeChips = (q) => [
  q.meta ? chip("meta", "meta") : null,
  TYPE_CHIPS[q.type] ? chip(...TYPE_CHIPS[q.type]) : null,
  q.type === "report"
    ? chip(`report ${q.report || ""}${q.report_target ? ` → ${q.report_target}` : " → triage"}`,
           "partial")
    : null,
];

/** A link to whoever asked: a routine, a conversation, or — for a background task, which has no
 *  page — the conversation that launched it. */
export function sourceLink(q) {
  if (q.conversation) return el("a", { href: `#/conversations/${q.routine}` }, q.routine);
  if (!q.background) return el("a", { href: `#/routine/${q.routine}` }, q.routine);
  const name = `${q.routine} (background)`;
  return q.owner
    ? el("a", { href: `#/conversations/${q.owner}`,
                title: "the conversation that launched this background task" }, name)
    : el("span", { class: "muted" }, name);
}

/** The question itself, whole and block-rendered: runs lay out tables and lists before they ask.
 *
 *  Decision and report ids link in every voice; the short finding and decision ids only in the
 *  self-audit's own, because elsewhere a bare "D1" is a word. `items` are the page's rows, which a
 *  link names; a card that replaces another, or may be replaced, says so above its text. */
export function questionText(q, items = []) {
  // A card may ASK ABOUT a picture — "which of these crops?" — and the decision is unanswerable
  // from filenames. The images the run named are mounted here, through the door that serves this
  // asker's files; the card's own `blobs` array frees them (views/decisions/page.js).
  const node = mountInlineImages(
    linkifyDecisionRefs(el("div", { class: "q-text" }, md(q.question)), items),
    questionFileUrl(q), cardBlobs);
  node.prepend(...supersedeNotes(q, items));
  return q.meta ? linkifyRefs(node) : linkifyReportRefs(node);
}
