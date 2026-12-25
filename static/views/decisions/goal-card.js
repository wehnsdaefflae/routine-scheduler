// A routine whose FINISH LINE is reached. It has already stopped running, so neither button is
// what stops it: "retire it" makes that permanent, "not yet" reopens the outcomes that were met.
// Leaving the card alone is a real third choice, not a delay.

import { api } from "/static/data/api.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { bandAction, cardFold, cardHead } from "/static/views/decisions/band-card.js";
import { el, toast, when } from "/static/lib/util.js";

export const GOAL = "goal-reached";

const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-`
  + String(d.getDate()).padStart(2, "0");

/** Does this finish line stay reached whoever reopens it: its end date has passed, or every
 *  outcome is a date whose day has come? The server refuses "not yet" on such a line; asking first
 *  spares the reader a button that can only fail. */
function reachedByCalendar(f) {
  const today = isoDay(new Date());
  if (f.until && f.until < today) return true;
  const outcomes = f.outcomes || [];
  return outcomes.length > 0 && outcomes.every((o) => o.judge === "date" && o.date
    && o.date <= today);
}

/** Who decided one outcome, in the words of the routine page's finish line. */
function decidedBy(o) {
  if (o.judge === "date") return `its date: ${o.date || "none set"}`;
  if (o.status !== "met") return "still open";
  return o.judge === "you" ? "you judged it reached" : "a run proved it";
}

/** One outcome with its evidence. An objection from the transcript check is the most important
 *  thing on the card when there is one, so it is never folded away. */
const outcome = (o) => el("div", { class: "mt", "data-goal-outcome": o.id || "" },
  el("code", {}, `[${o.id}]`), " ", o.text || "",
  el("span", { class: "faint" }, ` · ${decidedBy(o)}`),
  o.evidence ? el("div", { class: "faint" }, `the run said: ${o.evidence}`) : null,
  o.met_run ? el("div", { class: "faint" }, "proved in ",
    el("a", { href: `#/run/${o.met_run}` }, o.met_run)) : null,
  o.disputed ? el("div", { class: "fl-disputed" },
    `⚠ a check of the transcript objected: ${o.disputed}`) : null);

export function goalCard(rec, band) {
  const f = rec.fields || {};
  const outcomes = f.outcomes || [];
  const byCalendar = reachedByCalendar(f);
  const retire = el("button", { class: "btn small primary" }, "retire it");
  const back = byCalendar
    ? el("a", { class: "btn small", "data-goal-date": "",
        href: `#/routine/${rec.routine}?section=goal`,
        title: "the calendar reached this finish line, so reopening it changes nothing — "
          + "move its date in the routine's Goal settings to keep it going" }, "change its date")
    : el("button", { class: "btn small" }, "not yet");
  const run = (fn) => bandAction(byCalendar ? [retire] : [retire, back], fn,
                                 { ...band, gone: "that finish line" });
  retire.onclick = async () => {
    if (!(await confirmDialog(
      `Retire ${rec.routine}? It has already stopped running; this writes enabled: false so it `
      + "stays off even if its finish line is reopened later. Its runs, its finish line and "
      + "its history all stay readable; you can switch it back on any time.",
      { confirmLabel: "retire it" }))) return;
    await run(async () => {
      await api(`/api/pending-creations/${rec.id}/materialize`, { method: "POST" });
      toast(`${rec.routine} retired — switched off, nothing deleted`, 5000);
    });
  };
  if (!byCalendar) {
    back.onclick = () => run(async () => {
      const r = await api(`/api/pending-creations/${rec.id}/discard`,
        { method: "POST", body: { reason: "the finish line is not reached" } });
      toast((r.reopened || []).length
        ? `finish line reopened (${r.reopened.join(", ")}) — ${rec.routine} is scheduled again`
        : "discarded", 5000);
    });
  }
  return el("div", { class: "card mt", "data-goal": rec.id },
    cardHead([el("strong", {}, rec.routine || "?"), " reached its finish line",
              f.why ? ` — ${f.why}` : ""],
      el("a", { class: "btn small", href: `#/routine/${rec.routine}` }, "open"), retire, back),
    el("div", { class: "faint small" },
      "it has already stopped running · ",
      rec.run_id
        ? el("span", {}, "reached in ", el("a", { href: `#/run/${rec.run_id}` }, rec.run_id))
        : "no run involved",
      " · ", when(rec.created_at)),
    cardFold("the evidence", true, ...outcomes.map(outcome),
      f.until ? el("div", { class: "mt faint" }, `stop scheduling after ${f.until}`) : null,
      outcomes.length || f.until ? null : el("div", { class: "faint" }, "no outcomes")));
}
