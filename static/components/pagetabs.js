// A page's TABS: a row of buttons over panes, one pane shown at a time, the choice kept in the URL
// (?tab=<key>; the first tab is the bare URL) so a reload and a deep link land on the same one.
// A pane hidden under another tab shows itself when something inside it is revealed — landing.js
// `openFolds` sends it `tab-show` — so a fix link or the accept bar's "show" still lands.

import { setQuery } from "/static/router.js";
import { el } from "/static/util.js";

/** Append the tab row and one pane per `[key, label]` of `defs` to `host`, showing `initial`.
 *  Returns `{ panes, show(key), count(key, n) }`; `count` puts a number beside a tab's label.
 *  The pane keyed `indexed` carries `data-toc`: the rail's section index is built from it. */
export function pageTabs(host, defs, initial, { indexed = null } = {}) {
  const bar = el("div", { class: "page-tabs", role: "tablist" });
  const buttons = new Map();
  const panes = defs.map(([key, label]) => {
    const pane = el("div", { class: "tab-pane", role: "tabpanel", "data-tab-pane": key,
      ...(key === indexed ? { "data-toc": "" } : {}) });
    pane.addEventListener("tab-show", () => show(key));
    const b = el("button", { type: "button", role: "tab", class: "page-tab",
      onclick: () => { show(key); setQuery({ tab: key === defs[0][0] ? "" : key }); } },
      label, el("span", { class: "tab-count" }));
    buttons.set(key, b);
    bar.append(b);
    return pane;
  });
  function show(key) {
    for (const pane of panes) pane.hidden = pane.dataset.tabPane !== key;
    for (const [k, b] of buttons) b.setAttribute("aria-selected", String(k === key));
  }
  host.append(bar, ...panes);
  show(defs.some(([k]) => k === initial) ? initial : defs[0][0]);
  return {
    panes, show,
    count: (key, n) => { buttons.get(key).querySelector(".tab-count").textContent = n ? String(n) : ""; },
  };
}
