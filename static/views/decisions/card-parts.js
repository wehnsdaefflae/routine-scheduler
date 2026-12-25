// The pieces an open decision's card and a settled one's receipt share, so both say the same thing
// about the same record.

import { linkifyRefs, linkifyReportRefs } from "/static/components/ui/ref-links.js";
import { md } from "/static/lib/md.js";
import { chip, el } from "/static/lib/util.js";
import { linkifyDecisionRefs, supersedeNotes } from "/static/views/decisions/refs.js";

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
  const node = linkifyDecisionRefs(el("div", { class: "q-text" }, md(q.question)), items);
  node.prepend(...supersedeNotes(q, items));
  return q.meta ? linkifyRefs(node) : linkifyReportRefs(node);
}
