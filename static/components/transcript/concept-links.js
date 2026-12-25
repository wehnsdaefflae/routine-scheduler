// The util, rule or reminder an action NAMES, as a link to the page that holds it.
//
// Links are made from structured fields only, never by scanning prose: a util called `job` or a rule
// called `work-order` would match ordinary English in every line a run narrates. (Item ids have a
// shape of their own; components/ui/ref-links.js links those.)

import { el } from "/static/lib/util.js";

function conceptLink(text, href, title) {
  return el("a", { class: "concept-link", href, title }, text);
}

/** A util's name as a link to its library entry. */
export function utilLink(name) {
  const text = String(name ?? "");
  if (!text) return text;
  return conceptLink(text, `#/library/util/${encodeURIComponent(text)}`,
                     `open the ${text} util in the library`);
}

/** A general rule's slug as a link to its prose. */
export function ruleLink(slug) {
  const text = String(slug ?? "");
  if (!text) return text;
  return conceptLink(text, `#/library/rule/${encodeURIComponent(text)}`, `read the ${text} rule`);
}

/** A reminder id as a link to its row in the Recipe health of the routine `slug`, where its pattern
 *  and tally are. Without a slug there is nowhere to send the reader, so the id stays plain code. */
export function reminderLink(rid, slug) {
  const text = String(rid ?? "");
  if (!text) return text;
  const code = el("code", { class: "rem-id" }, text);
  if (!slug) return code;
  return conceptLink(code,
    `#/changes/${encodeURIComponent(String(slug))}?rem=${encodeURIComponent(text)}`,
    `${text} — see its pattern and tally in ${slug}'s Recipe health`);
}
