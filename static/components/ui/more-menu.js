// A screen's "⋯" menu: the controls it keeps but rarely needs, one click away.

import { el } from "/static/lib/util.js";

/** The menu named `label` (tooltip and screen reader), over `children`, behind a button showing
 *  `face`. A <details>, so it opens without script and is a button to a keyboard; it closes on
 *  Escape or a press outside it. A dialog one of its controls opened is not outside: the menu stays
 *  open under it, so the dialog can hand focus back. The element's `note` is a span beside the face
 *  for a word such as "filtered", its `pop` the panel, for contents built later. */
export function moreMenu(label, children = [], { face = "⋯" } = {}) {
  const note = el("span", { class: "more-note" });
  const pop = el("div", { class: "more-pop" }, ...children);
  const menu = el("details", { class: "more-menu" },
    el("summary", { title: label, "aria-label": label }, note, face), pop);
  const away = (e) => {
    if (e.defaultPrevented || document.querySelector(".modal-overlay")) return;
    if (e.type === "keydown" ? e.key === "Escape" : !menu.contains(e.target)) menu.open = false;
  };
  menu.addEventListener("toggle", () => {
    const op = menu.open ? "addEventListener" : "removeEventListener";
    document[op]("pointerdown", away, true);
    document[op]("keydown", away);
  });
  Object.assign(menu, { note, pop });
  return menu;
}
