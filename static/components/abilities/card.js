// One conduct doc in the panel: a card with its whole requirement stack while the routine holds it, a
// compact catalogue row while it does not.

import { el } from "/static/lib/util.js";
import { plural } from "/static/lib/format.js";
import {
  ABSENT_UTIL, ACTION_HELP, CONFIRM_OPTIONS, KIND_LABEL, RULE_CONFIRM_OPTIONS, UTIL_HELP,
} from "/static/components/abilities/data.js";
import { availableEntry } from "/static/components/abilities/catalogue.js";
import { docExpander } from "/static/components/abilities/doc-expand.js";
import { effectLine } from "/static/components/abilities/effect-line.js";
import { entityOf, requirements } from "/static/components/abilities/model.js";
import { dialRow, stackRow } from "/static/components/abilities/row.js";

//: The approval dial that rides on the card of the doc requiring its action.
const APPROVALS = [
  { action: "write_util", key: "confirm", label: "who approves a util change",
    options: CONFIRM_OPTIONS },
  { action: "write_rule", key: "rule_confirm", label: "who approves a rule change",
    options: RULE_CONFIRM_OPTIONS },
];

const VERDICTS = { blocks: "will fail", interrupts: "needs a decision" };

/** The doc's checkbox. A `routine_only` doc shows what is held and cannot be switched. */
function docBox(doc, draft, changed) {
  const box = el("input", { type: "checkbox", disabled: !!doc.routine_only });
  box.onchange = () => { draft.toggle(doc, box.checked); changed(); };
  return box;
}

const boxTitle = (doc) => (doc.routine_only ? "only meaningful for scheduled routines" : "");

/** A doc the routine does NOT hold, as `{node, box}`. No stack: nothing is outstanding for something
 *  it is not doing. */
export function availableRow(doc, { draft, changed }) {
  const box = docBox(doc, draft, changed);
  const node = availableEntry(doc, box, { "data-ability": doc.slug, title: boxTitle(doc) });
  return { node, box };
}

/** The states and rows of the stack: what the doc requires, then what the surface resolved for it. */
function stackOf(doc, { draft, surface }) {
  const required = requirements(doc).map((need) => {
    const absent = surface.isAbsent(need);
    const help = need.cls === "action" ? ACTION_HELP[need.name]
      : UTIL_HELP[need.name.split(":")[0]];
    return { state: !absent && draft.isOn(need) ? "ok" : "blocks", kind: need.cls,
             entity: need.name, note: absent ? ABSENT_UTIL : help };
  });
  const resolved = surface.broughtBy(doc).map((node) => {
    const { cls, name } = entityOf(node.id);
    return { state: node.severity, kind: KIND_LABEL[cls] || cls, entity: name || node.id,
             note: node.effect || node.why };
  });
  return [...required, ...resolved];
}

/** The one press that closes a held doc's gap: it switches on what the doc requires and is off. A
 *  util the library lacks stays out of reach, because only a run writes one. */
function switchOnButton(doc, { draft, surface, rebuild }) {
  const missing = requirements(doc)
    .filter((need) => !draft.isOn(need) && !surface.isAbsent(need)).map((need) => need.name);
  if (!missing.length) return null;
  return el("button", { type: "button", class: "btn small", "data-switch-on": doc.slug,
    title: `switch on what ${doc.slug} requires — ${missing.join(", ")}`,
    onclick: () => { draft.raiseFor(doc); rebuild(); } }, `switch on ${missing.join(", ")}`);
}

/** A doc the routine holds, as `{node, box}`. Its badge is the worst state in its stack, which folds
 *  only while everything in it is met. */
export function abilityCard(doc, panel) {
  const { draft, changed } = panel;
  const stack = stackOf(doc, panel);
  const states = new Set(stack.map((row) => row.state));
  const bad = ["blocks", "interrupts"].find((state) => states.has(state)) || "";
  const rows = stack.map(stackRow);
  const approval = APPROVALS.find(({ action }) =>
    requirements(doc).some((need) => need.cls === "action" && need.name === action));
  if (approval) {
    rows.push(dialRow({ kind: "approval", entity: "policy", settings: draft.settings, changed,
                        ...approval }));
  }
  const list = el("ul", { class: "ability-stack" }, rows);
  const box = docBox(doc, draft, changed);
  const text = docExpander("permissions", doc.slug);
  const node = el("div", { class: `ability${bad ? ` ${bad}` : ""}`, "data-ability": doc.slug },
    el("label", { class: "ability-head", title: boxTitle(doc) },
      box,
      el("div", {},
        el("div", { class: "ability-name" }, doc.slug, doc.routine_only ? " (routines only)" : ""),
        effectLine(doc, true)),
      el("span", { class: `pill ${bad || "ok"}` }, VERDICTS[bad] || "ready")),
    !rows.length ? null
      : bad ? list
      : el("details", { class: "ability-more" },
          el("summary", {}, `${plural(rows.length, "requirement")} · all met`), list),
    el("div", { class: "ability-foot row", style: "gap:10px" },
      switchOnButton(doc, panel), text.btn),
    text.body);
  return { node, box };
}
