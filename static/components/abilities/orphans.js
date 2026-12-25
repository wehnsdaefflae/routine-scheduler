// The uncovered card: the capabilities switched on that no held conduct doc requires, and the one
// place a capability comes off. Without it a save would floor them away with nothing on screen
// saying so. A util MISSING from the library is here too, because dropping its name is the same act.

import { el } from "/static/lib/util.js";
import { KIND_LABEL } from "/static/components/abilities/data.js";
import { entityOf } from "/static/components/abilities/model.js";
import { stackRow } from "/static/components/abilities/row.js";

/** What a row offers: a drop, the way back from a staged one, or nothing to press where a doc ticked
 *  since requires the capability, because saving then settles the row the other way. */
function offer(node, entity, draft, rebuild) {
  const why = node.state === "uncovered" ? node.why
    : [node.why, node.effect].filter(Boolean).join(" — ");
  if (draft.isRequired(entity)) {
    return { note: `${why}. A doc ticked on above requires it, so saving covers this row `
      + "instead: the capability stays, with the conduct prose behind it." };
  }
  const { name } = entity;
  const button = (label, title, wanted) => el("button", { type: "button",
    class: "btn small ghost", "data-drop": node.id, title,
    onclick: () => { draft.turn(entity, wanted); rebuild(); } }, label);
  if (!draft.isOn(entity)) {
    return {
      control: el("div", { class: "row" }, el("s", { class: "ent-id" }, name),
        button("keep", `put ${name} back — nothing is saved yet`, true)),
      note: "staged: the save below switches it off, after which the routine cannot do this at all.",
    };
  }
  return {
    control: el("div", { class: "row" }, el("span", { class: "ent-id" }, name),
      button("drop", `switch ${name} off — the routine loses it entirely. Ticking on a doc above `
        + "that requires it is the other way to settle this row.", false)),
    note: why,
  };
}

/** The card, or null when nothing is loose. The surface is the page's snapshot, so a row whose
 *  capability a later save already dropped is left out; so is a missing util a held doc requires,
 *  whose way out is that doc's own card. */
export function uncoveredCard({ surface, draft, rebuild }) {
  const rows = surface.loose.map((node) => ({ node, entity: entityOf(node.id) }))
    .filter(({ node, entity }) => draft.wasOn(entity)
      && !(node.state === "absent" && draft.isRequired(entity)));
  if (!rows.length) return null;
  return el("div", { class: "ability orphan", "data-ability": "(uncovered)" },
    el("div", { class: "ability-head" },
      el("span", {}, "⚑"),
      el("div", {},
        el("div", { class: "ability-name" }, "Switched on by nothing here"),
        el("div", { class: "muted small prose" },
          "The routine may use these, but no conduct doc above asked for them — so it acts "
          + "without the prose that normally comes with them. Two ways out of a row: tick on "
          + "a doc above that requires it, which brings that prose with it, or drop the "
          + "capability, after which the routine can no longer do the thing at all.")),
      el("span", { class: "pill soft" }, rows.length)),
    el("ul", { class: "ability-stack" }, rows.map(({ node, entity }) => stackRow({
      state: node.severity, kind: KIND_LABEL[entity.cls] || entity.cls, entity: entity.name,
      attrs: { "data-orphan": node.id }, ...offer(node, entity, draft, rebuild) }))));
}
