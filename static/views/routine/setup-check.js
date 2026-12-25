// The SETUP CHECK: what this routine's setup leaves unsettled, at the head of its settings. Each
// row says what is missing, what that costs, and the act that closes it (remedies.js), worst first.
// A routine with nothing outstanding shows nothing: a strip that is always there is not read.

import { api } from "/static/data/api.js";
import { fixLine, severityMark } from "/static/views/routine/remedies.js";
import { plural } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

// An unsatisfied row the server names no fix for states how the routine is SET. Up here every row
// reads as a complaint, so it says so.
const NO_ACT = "nothing to do — this states how the routine is set, not something missing";

function row(node) {
  return el("div", { class: `setup-row sev-${node.severity}`, "data-entity": node.id },
    severityMark(node),
    el("div", {},
      el("div", { class: "setup-id" }, node.id),
      el("div", { class: "muted small prose" },
        node.why, node.effect ? ` — ${node.effect}` : ""),
      fixLine(node)
        || (node.fix?.kind ? null : el("div", { class: "faint small" }, NO_ACT))));
}

/** The strip, weighted by its worst row: error where a call will be rejected, summons where a run
 *  will stop to ask, and a plain fold where every row is a note. */
function strip(rows, { blocks = 0, interrupts = 0, notes = 0 }) {
  const counts = [blocks ? `${blocks} will fail` : "",
    interrupts ? `${interrupts} will interrupt` : "",
    notes ? plural(notes, "note") : ""].filter(Boolean).join(" · ");
  const head = [el("span", {}, "⚑"), el("b", {}, "Setup check"),
    el("span", { class: "muted" }, counts)];
  if (!blocks && !interrupts) {
    return el("details", { class: "setup-check tone-note", "data-setup-check": "" },
      el("summary", { class: "setup-head" }, ...head), ...rows.map(row));
  }
  return el("div", { class: `setup-check tone-${blocks ? "blocks" : "interrupts"}`,
    "data-setup-check": "" },
    el("div", { class: "setup-head" }, ...head), ...rows.map(row));
}

/** Repaint the strip in `host`, which it owns, and resolve to the surface it painted. `surface` is a
 *  payload already read; without one the strip reads it. A failed read clears the strip and resolves
 *  to null: a diagnostic does not report its own absence. */
export async function setupCheck(host, slug, surface = null) {
  let data = surface;
  try { data ||= await api(`/api/routines/${slug}/surface`); }
  catch { host.replaceChildren(); return null; }
  const unsatisfied = (data.nodes || []).filter((n) => n.severity !== "ok");
  host.replaceChildren(...(unsatisfied.length ? [strip(unsatisfied, data.verdict || {})] : []));
  return data;
}
