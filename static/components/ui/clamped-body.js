// A model- or operator-written body inside a LIST row, clamped to two lines so a long one does not
// push the rest of the list off the screen.

import { mdInline } from "/static/lib/md.js";
import { el } from "/static/lib/util.js";

const CLAMP_OVER_CHARS = 180;

/** `{ node, toggle }`: the clamped body, and the button that opens and closes it — null when the
 *  body is short enough to need none. Two pieces, because each row places its button itself. */
export function clampedBody(text, cls = "p-text") {
  const s = String(text || "");
  const node = el("span", { class: `${cls} clamped` }, mdInline(s));
  if (s.length <= CLAMP_OVER_CHARS && !s.includes("\n")) return { node, toggle: null };
  const toggle = el("button", { class: "btn small ghost", type: "button", onclick: () => {
    toggle.textContent = node.classList.toggle("clamped") ? "expand" : "collapse";
  } }, "expand");
  return { node, toggle };
}
