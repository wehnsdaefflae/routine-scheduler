// Decision references: a card's own qid, and every `q-…` a decision's text names.
//
// A run that corrects another routine's card can only name it by qid ("please decline
// q-20261218-020004-37"), so the qid is shown on every card, and a qid in a question's text
// becomes a link that reads as the card it names — routine and first line — and lands on it
// (#/questions?focus=<qid>, scrolled and flashed). A qid the page does not hold stays text,
// with a tooltip saying so, never a dead link.

import { flash, openFolds } from "/static/lib/landing.js";
import { summaryLine } from "/static/lib/md.js";
import { el } from "/static/lib/util.js";
import { disposed, inHistory } from "/static/components/decisions/taxonomy.js";

//: A qid as the engine mints it: `q-<yyyymmdd>-<hhmmss>-<n>`, plus `-<k>` for a batch's later
//: records. Anchored on word boundaries so a longer token is not read as a qid.
const QID_RE = /\bq-\d{8}-\d{6}-\d+(?:-\d+)?\b/g;
const QID_ONLY = /^q-\d{8}-\d{6}-\d+(?:-\d+)?$/;

//: Past this the named card's first line is a paragraph, and it would swamp the sentence it
//: sits in. The tooltip still carries the whole of it.
const SUBJECT_MAX = 80;

/** The one address of a decision card: the answered view when the card is history there. */
const decisionHref = (q) => `#/questions?${inHistory(q) ? "view=answered&" : ""}`
  + `focus=${encodeURIComponent(q.qid)}`;

/** The card's own id, shown in its meta row — what another card's text quotes — and the
 *  element `landOnDecision` finds. */
export const qidTag = (q) => (q.qid
  ? el("span", { class: "q-qid faint small", "data-qid": q.qid, title: "this decision's id" },
       q.qid)
  : null);

function refNode(qid, named, ownTag) {
  if (!named) {
    const span = el("span", { class: "q-ref-missing",
      title: `${qid} is not on this page — already settled and archived, or never filed` });
    span.append(ownTag ?? qid);
    return span;
  }
  const subject = summaryLine(named.question, "(no question)").textContent.trim();
  const short = subject.length > SUBJECT_MAX
    ? `${subject.slice(0, SUBJECT_MAX).replace(/\s+\S*$/, "")}…` : subject;
  const state = named.withdrawn ? "withdrawn" : named.answered ? "answered" : "open";
  return el("a", { class: "q-ref", href: decisionHref(named), "data-qref": qid,
                   title: `${qid} (${named.routine}, ${state}): ${subject}\n(jump to that card)` },
    ownTag ?? qid, ` — ${named.routine}: “${short}”`);
}

/** Link every qid in a rendered question to the card it names, looked up in `items` (the
 *  questions store's rows). A qid alone in a `code` span links that span; one in prose is
 *  matched in text nodes. Existing links and form controls are never rewritten. */
export function linkifyDecisionRefs(root, items = []) {
  const byQid = new Map(items.map((q) => [q.qid, q]));
  for (const code of root.querySelectorAll("code")) {
    const qid = code.textContent.trim();
    if (!QID_ONLY.test(qid) || code.closest("a, pre")) continue;
    code.replaceWith(refNode(qid, byQid.get(qid), code.cloneNode(true)));
  }
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.parentElement?.closest("a, code, pre, button, select, textarea, .q-ref-missing")
      ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const hits = [];
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    QID_RE.lastIndex = 0;
    if (QID_RE.test(n.nodeValue)) hits.push(n);
  }
  for (const n of hits) {
    const frag = document.createDocumentFragment();
    let last = 0;
    QID_RE.lastIndex = 0;   // matchAll starts where the `test` above left the shared regex
    for (const m of n.nodeValue.matchAll(QID_RE)) {
      frag.append(n.nodeValue.slice(last, m.index), refNode(m[0], byQid.get(m[0])));
      last = m.index + m[0].length;
    }
    frag.append(n.nodeValue.slice(last));
    n.replaceWith(frag);
  }
  return root;
}

const joined = (nodes) => nodes.flatMap((n, i) => (i ? [", ", n] : [n]));

/** The lines that tie a card to a REPLACEMENT (`ask_user`'s `supersedes`), in both directions:
 *  on the replacement, the cards it names and what accepting it does to them; on a named card
 *  still open, the replacement waiting on the operator — so nobody declines a card by hand. */
export function supersedeNotes(q, items = []) {
  const byQid = new Map(items.map((o) => [o.qid, o]));
  const notes = [];
  const named = (q.supersedes || []).map(String);
  if (named.length) {
    const refs = joined(named.map((qid) => refNode(qid, byQid.get(qid))));
    // only a card still OPEN waits on this one — the asker's own were withdrawn at filing
    const waiting = named.filter((qid) => byQid.has(qid) && !disposed(byQid.get(qid)));
    notes.push(el("div", { class: "q-supersede small" }, "↻ replaces ", ...refs,
      disposed(q) || !waiting.length ? ""
        : ` — accepting this card withdraws ${waiting.join(", ")}; declining it leaves `
          + `${waiting.length > 1 ? "them" : "it"} standing`));
  }
  const by = disposed(q) ? [] : items.filter((o) => !disposed(o)
    && (o.supersedes || []).map(String).includes(q.qid));
  if (by.length) {
    notes.push(el("div", { class: "q-supersede word warn small" },
      ...joined(by.map((o) => refNode(o.qid, o))),
      " would replace this card — accepting it withdraws this one, so this needs no decline"));
  }
  return notes;
}

/** The landing half: scroll the card wearing `qid`'s tag into view and flash it. Returns
 *  false when no card on the page carries it (a filter hides it, or it left the window). */
export function landOnDecision(root, qid) {
  const tag = qid ? root.querySelector(`[data-qid="${CSS.escape(qid)}"]`) : null;
  if (!tag) return false;
  const card = tag.closest(".question-item") ?? tag;
  openFolds(tag);
  card.scrollIntoView({ block: "center" });
  flash(card);
  return true;
}
