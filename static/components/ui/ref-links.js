// Item references (F63, D14, R7) in rendered prose, as links to the item's card on the Messages page.
// The linkifiers walk TEXT nodes only, so they compose with rendered markdown and never touch a
// link, code or a form control.

import { flash } from "/static/lib/landing.js";
import { loadRefTitles, onTitles, titleOf, titlesLoaded } from "/static/data/ref-titles.js";

// The digits are unbounded, and a letter suffix (`F557b`) is part of an id.
const REF_RE = /\b([FDR]\d+[a-z]?)\b/g;

/** The one address of an item's card; every link to one is built here. */
export const refHref = (id) => `#/messages?focus=${encodeURIComponent(id)}`;

const SUBJECT_MAX = 72;   // longer is a paragraph, not a label; the tooltip carries all of it

/** The link to item `id`: `R3361 — its one-line subject`, or the bare id where the subject is not
 *  known, so a reader is never handed an identifier alone if that can be helped. The id stays in the
 *  text, because items are named by it in answers. */
export function refLink(id) {
  const a = document.createElement("a");
  a.className = "ref-link";
  a.href = refHref(id);
  a.dataset.ref = id;
  paint(a, id);
  // the first reference on the page starts the one read; a link drawn before it lands fills in then
  if (!titlesLoaded()) { loadRefTitles(); onTitles(() => paint(a, id)); }
  return a;
}

function paint(a, id) {
  const subject = titleOf(id);
  if (!subject) {
    a.textContent = id;
    a.title = `jump to ${id} on the Messages page`;
    return;
  }
  const short = subject.length > SUBJECT_MAX
    ? `${subject.slice(0, SUBJECT_MAX).replace(/\s+\S*$/, "")}…` : subject;
  a.textContent = `${id} — ${short}`;
  a.title = `${id}: ${subject}\n(jump to it on the Messages page)`;
}

/** Link every id in `root` that `wanted(id)` accepts; returns `root`. */
function walkAndLink(root, wanted) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.parentElement?.closest("a, code, pre, button, select, textarea, summary")
      ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const hits = [];
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    REF_RE.lastIndex = 0;
    if (REF_RE.test(n.nodeValue)) hits.push(n);
  }
  for (const n of hits) {
    const frag = document.createDocumentFragment();
    let last = 0;
    REF_RE.lastIndex = 0;
    for (const m of n.nodeValue.matchAll(REF_RE)) {
      if (!wanted(m[1])) continue;
      frag.append(n.nodeValue.slice(last, m.index));
      frag.append(refLink(m[1]));
      last = m.index + m[1].length;
    }
    if (last === 0) continue;       // nothing here was wanted: the node stays as it is
    frag.append(n.nodeValue.slice(last));
    n.replaceWith(frag);
  }
  return root;
}

/** Link every token of the id shape. Only for prose that is the maintenance record's own voice:
 *  anywhere else a bare "D1" is ordinary text. */
export function linkifyRefs(root) {
  return walkAndLink(root, () => true);
}

/** Link the `R<n>` report ids alone — for a decision's own text, which cites reports by id but whose
 *  numbered lists and options look like the other two. */
export function linkifyReportRefs(root) {
  return walkAndLink(root, (id) => id.startsWith("R"));
}

/** Link the ids the item index carries, and leave the rest as text — safe on any prose. In two
 *  passes: what is known NOW, so a link arrives with its words, and the rest when the index lands. A
 *  linked id is inside an <a> by then, which the walk skips. */
export function linkifyKnownRefs(root) {
  const linkKnown = () => walkAndLink(root, (id) => Boolean(titleOf(id)));
  linkKnown();
  if (!titlesLoaded()) { loadRefTitles(); onTitles(linkKnown); }
  return root;
}

/** Scroll item `id`'s card (`#ref-<id>`) into view and flash it; false when the page has none. */
export function focusRef(id) {
  const target = document.getElementById(`ref-${id}`);
  if (!target) return false;
  target.scrollIntoView({ block: "center" });
  flash(target);
  return true;
}
