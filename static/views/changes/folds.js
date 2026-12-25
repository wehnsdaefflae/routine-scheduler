// What both development views need to show months of history without spending the page on it: the
// mark of a rebuilt reading, the line that stands where nothing was measured, and folding. What a
// reader opened is a key in the view's own Set, so a live re-read paints it open again.

import { el } from "/static/lib/util.js";

const REBUILT = "rebuilt from history — what could not be recovered is left out";

/** "≈": a reading drawn on runs rebuilt from history; with a `count`, how many of a group were. */
export function rebuiltMark(count = 0) {
  return el("span", { class: "rebuilt-mark", "data-rebuilt": count || "",
                      title: count ? `${count} of these runs ${REBUILT}` : REBUILT },
    count ? `≈ ${count}` : "≈");
}

/** The quiet line in place of a reading there is none of. */
export function none(text, attrs = {}) {
  return el("div", { class: "dev-none faint small", ...attrs }, text);
}

/** One thing a reader can open: `paint` calls `apply(open)` with whether `key` is in `opened`, and
 *  `toggle` flips it there first. */
export function disclosure(opened, key, apply) {
  const paint = () => apply(opened.has(key));
  const toggle = () => {
    if (!opened.delete(key)) opened.add(key);
    paint();
  };
  return { paint, toggle };
}

/** The rows of a table's first `keep` entries, and ONE row that reveals the rest. An entry is the
 *  array of rows that belong together, so a fold never splits one. Folding is a CLASS: `hidden` is
 *  an entry's own disclosure, and unfolding must hand back exactly what the reader had opened. */
export function foldEntries(entries, { keep, key, state, closed, opened = "show fewer" }) {
  const rows = entries.flat();
  if (entries.length <= keep) return rows;
  const rest = entries.slice(keep).flat();
  const btn = el("button", { type: "button", class: "btn small ghost", "data-fold": key });
  const { paint, toggle } = disclosure(state, key, (open) => {
    for (const r of rest) r.classList.toggle("folded", !open);
    btn.textContent = open ? opened : closed;
    btn.setAttribute("aria-expanded", String(open));
  });
  btn.addEventListener("click", toggle);
  paint();
  return [...rows, el("tr", { class: "fold-row" }, el("td", { colspan: 99 }, btn))];
}
