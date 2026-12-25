// A rail row that leads to the turn it is about (components/transcript/turn-link.js lands it).

import { el } from "/static/lib/util.js";

/** The row as a link to `turn`, titled `linkTitle` — or a plain block when there is no turn, or no
 *  `turnHref` to address one with: a link that lands nowhere is worse than none. The class and the
 *  children are the same either way. */
export function turnRow(attrs, { turn, turnHref, linkTitle }, ...children) {
  if (turn === null || turn === undefined || !turnHref) return el("div", attrs, ...children);
  return el("a", { ...attrs, href: turnHref(turn), "data-turn-link": String(turn),
                   title: linkTitle }, ...children);
}
