// A permission doc's `requires:` — the capabilities its instructions presume — as one line and as the
// panel that edits it. Actions and utils are all a doc may require: the approval dials, previous-run
// depth and the reminder layer are settings a routine's owner chooses.

import { el } from "/static/lib/util.js";

/** What a permission doc's `requires:` presumes, as one line — "needs write_util · util discord" —
 *  or "" when it requires nothing. */
export function requiresSummary(r) {
  const caps = [...(r?.actions || []), ...(r?.utils || []).map((u) => `util ${u}`)];
  return caps.length ? `needs ${caps.join(" · ")}` : "";
}

/** One labelled checkbox per name, each writing straight to `chosen`, so the boxes and what is
 *  saved cannot drift apart. */
function boxes(names, chosen) {
  return names.map((name) => {
    const box = el("input", { type: "checkbox", checked: chosen.has(name) });
    box.onchange = () => (box.checked ? chosen.add(name) : chosen.delete(name));
    return el("label", { class: "row", style: "gap:5px" }, box, name);
  });
}

/** `{ node, value() }`: the panel over a doc's `requires`, whose value replaces that key on save.
 *  `gatedActions` is the server's own list of what a doc may name, `utilNames` the library's utils. */
export function requiresPanel(requires, { gatedActions, utilNames }) {
  const actions = new Set(requires.actions || []);
  const utils = new Set(requires.utils || []);
  const allUtils = [...new Set([...utilNames, ...utils])].sort();
  const node = el("div", { class: "panel", style: "margin-bottom:10px" },
    el("div", { class: "lbl" }, "requires — the capabilities this doc's instructions presume"),
    el("div", { class: "muted small", style: "margin:4px 0 8px" },
      "activating the permission on a routine switches these on; switching one off there ",
      "deactivates the permission. This panel is authoritative for the requires: key on save."),
    el("div", { class: "row", style: "gap:16px;flex-wrap:wrap;align-items:flex-start" },
      el("div", {}, el("div", { class: "muted small" }, "gated actions"),
        boxes(gatedActions, actions)),
      el("div", {}, el("div", { class: "muted small" }, "reserved utils"),
        el("div", { style: "max-height:130px;overflow:auto" }, boxes(allUtils, utils)))));
  return { node, value: () => ({
    ...(actions.size ? { actions: [...actions] } : {}),
    ...(utils.size ? { utils: [...utils] } : {}) }) };
}
