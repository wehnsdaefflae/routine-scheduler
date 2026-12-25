// One row of an ability card's requirement stack, and the dial a row may carry.

import { el } from "/static/lib/util.js";

/** A stack row: its `state` (a surface severity, or "ok"), its `kind`, and either the `entity`'s name
 *  or a `control` in its place, over an explaining `note`. `attrs` go on the row. */
export function stackRow({ state, kind, entity, note, control, attrs = {} }) {
  return el("li", { class: `ab-row st-${state}${control ? " has-control" : ""}`,
                    "data-entity": entity, ...attrs },
    el("span", { class: "dot" }),
    el("span", { class: "kind" }, kind),
    el("div", { class: "ent" },
      control || el("span", { class: "ent-id" }, entity),
      note ? el("div", { class: "muted small prose" }, note) : null));
}

/** A row whose control is a <select> over `options` for `settings[key]`, which it writes before it
 *  calls `changed`. `label` says what the dial decides, to a reader who cannot see the row. An option
 *  marked `heldOnly` is offered only while it is the value held: a dial must be able to show where
 *  the mapping stands. */
export function dialRow({ kind, key, entity = key, label, options, settings, changed }) {
  const current = settings[key];
  const dial = el("select", { "data-setting": key, "aria-label": label }, options
    .filter(([value, , flags]) => !flags?.heldOnly || value === current)
    .map(([value, text]) => el("option", { value, selected: value === current }, text)));
  dial.onchange = () => { settings[key] = dial.value; changed(); };
  return stackRow({ state: "ok", kind, entity, control: dial });
}
