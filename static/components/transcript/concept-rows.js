// The rows of a turn that NAME a concept: its side fields, and the strip saying a general rule fired.
// Each builds DOM from one payload and links what it names from a field, never from prose.

import { reminderLink, ruleLink } from "/static/components/transcript/concept-links.js";
import { mdInline } from "/static/lib/md.js";
import { el } from "/static/lib/util.js";

const REMIND_TITLE = "consequence reminder written this turn";
const FEEDBACK_TITLE = "how a hold turned out";

const reminder = (id, slug) => id ? reminderLink(id, slug) : "?";

/** The `remind` side field: what this turn did to the routine's own reminders. */
function remindRow(r, slug) {
  if (r.op === "delete") {
    return el("div", { class: "note", title: REMIND_TITLE },
      "⚑ reminder ", reminder(r.id, slug), " deleted");
  }
  const shared = r.scope === "global" ? " (shared — needs approval)" : "";
  // The engine names an added reminder afterwards, so an `add` may carry no id to link.
  const head = r.op === "revise" ? ["revised ", reminder(r.id, slug)]
    : r.id ? ["new reminder ", reminder(r.id, slug)] : ["new reminder"];
  return el("div", { class: "note", title: REMIND_TITLE },
    "⚑ ", head, `${shared}: `,
    mdInline(`\`${r.regex || ""}\` → ${r.description || ""}`));
}

/** The `remind_feedback` side field: the label a run put on a hold it was given. */
function feedbackRow(f, slug) {
  return el("div", { class: "note", title: FEEDBACK_TITLE },
    "⚐ ", reminder(f.id, slug), " ", mdInline(`→ **${f.label || "?"}**`));
}

/** The side fields riding action `a`, as an array of rows — empty for an action carrying none.
 *  `slug` is the routine whose reminders they name. */
export function sideFieldRows(a, slug) {
  const rows = [];
  if (a.note) {
    rows.push(el("div", { class: "note", title: "captured to state/notes.md" },
      "📌 ", mdInline(a.note)));
  }
  if (a.remind) rows.push(remindRow(a.remind, slug));
  if (a.remind_feedback) rows.push(feedbackRow(a.remind_feedback, slug));
  return rows;
}

/** One fired assist, `<rule>/<id>`: the rule linked, the id beside it saying which of the rule's
 *  declarations fired. */
function fired(key) {
  const [rule, ...rest] = String(key ?? "").split("/");
  const id = rest.join("/");
  return el("span", { class: "rule-fire-one" },
    ruleLink(rule), id ? el("span", { class: "faint" }, `/${id}`) : null);
}

/** The strip of an action the engine performed for a rule, or did not: what it was, and which rule. */
function performedStrip(o, keys) {
  const ran = o.kind !== "hook_action";
  return el("div", { class: "rule-fire", "data-rule-fire": "", "data-performed": ran ? "ran" : "refused",
    title: "a general rule this routine practises had the engine do this — the run did not choose it "
      + "and spent no turn on it" },
    ran ? "⦿ the engine performed " : "⦿ the engine did NOT perform ",
    el("code", {}, o.hook_action.action), " for a rule this routine practises: ",
    ...keys.map((key) => fired(key)));
}

/** The strip saying a general rule the routine practises fired on this observation, or null when its
 *  payload names none. A hold stopped the action; an action the engine performed for the rule was no
 *  turn of the run's; every other moment only fired on a result the run was getting anyway. The strip
 *  tells the three apart. */
export function ruleFireStrip(o) {
  const keys = Array.isArray(o?.assists) ? o.assists.filter(Boolean) : [];
  if (!keys.length) return null;
  if (o.hook_action) return performedStrip(o, keys);
  const held = o.kind === "assist_hold";
  return el("div", {
    class: `rule-fire${held ? " held" : ""}`, "data-rule-fire": "",
    title: held
      ? "the action did NOT run — a general rule this routine practises governs this moment"
      : "a general rule this routine practises fired on this result",
  },
    "⦿ ",
    held ? "HELD by a rule this routine practises: " : "a rule this routine practises fired: ",
    ...keys.map((key, i) => [i ? ", " : "", fired(key)]));
}
