// The conversation rail's GOALS card: what the person ASKED FOR, and whether the newest reply
// delivered it.
//
// A conversation keeps what was asked as goals (`b1`, `b2`, …, engine/goals/goals.py) and every reply
// declares itself final or not. Both were readable only inside the work folds and in the run's
// status file — so the one question a person actually has about a thread, "is what I asked for
// done?", had no view in the side panel at all.
//
// RENDER ONLY, by decision: a person changes a goal by SAYING so, which is what keeps the run the
// scribe of the goal list and never its author (goals.py refuses a goal whose words the person
// never wrote). There is deliberately no control on this card.
//
// It makes no request of its own, for the reason the branches section states: the conversation
// detail read already carries `goals` and the newest reply's `final`, so a fetch here would ask
// a second time for an answer the view is holding.
//
// A goal record's fields are goals.blank(): `id`, `text`, `quote` (the person's own words),
// `status`, `evidence` (what a met claim rests on), `disputed` (the verifier's objection, kept
// even when the run's word stood), `remains` and `dropped_by`. The line renders those; nothing
// is invented for it.

import { el } from "/static/lib/util.js";

const MARK = { open: "○", met: "✓", dropped: "✗" };
const WORD = { open: "open", met: "met", dropped: "dropped" };

/** The one line at the card's head: what the NEWEST reply declared about the whole list.
 *
 * `final` is the reply's own declaration (null for a conversation whose replies predate it, and
 * for every routine run) — never derived from the marks, because a reply that handed back with
 * everything met is still a hand-back and says so.
 */
export function headline(goals, final) {
  const open = goals.filter((g) => g.status === "open").length;
  if (final === true) return "final reply";
  if (final === false) return open ? `handed back — ${open} open` : "handed back";
  return open ? `${open} open` : "no reply has declared itself final yet";
}

/** Everything about one goal that does not fit on its line, as its hover title. */
export function hover(goal) {
  const bits = [];
  if (goal.status === "met" && goal.evidence) bits.push(`met: ${goal.evidence}`);
  if (goal.status === "open" && goal.remains) bits.push(`last left unmet: ${goal.remains}`);
  if (goal.status === "dropped" && goal.dropped_by) bits.push(`dropped on: “${goal.dropped_by}”`);
  if (goal.quote) bits.push(`your words: “${goal.quote}”`);
  return bits.join("\n");
}

/** One goal: its mark, its id, what it asks for, and the verifier's objection if there is one. */
function row(goal) {
  const status = MARK[goal.status] ? goal.status : "open";
  return el("div", { class: `goal-row g-${status}`, "data-goal": goal.id || "" },
    el("div", { class: "goal-line", title: hover(goal) },
      el("span", { class: "goal-mark" }, MARK[status]),
      el("span", { class: "goal-id" }, goal.id || ""),
      el("span", { class: "goal-text" }, goal.text || ""),
      el("span", { class: "goal-verdict" }, WORD[status])),
    // The objection is kept FAINT on purpose: the claim check gets one objection per line and
    // the run's word stands if it insists, so this is a recorded disagreement, not a verdict.
    goal.disputed ? el("div", { class: "goal-dispute faint small" },
                       `disputed: ${goal.disputed}`) : null);
}

/** The card for one conversation detail read, as `{ node, count }`. */
export function goalsCard(detail) {
  const goals = Array.isArray(detail?.goals) ? detail.goals : [];
  const final = typeof detail?.final === "boolean" ? detail.final : null;
  const node = el("div", { class: "goals-card", "data-goals-card": "" },
    el("div", { class: "goals-final", "data-goals-final": String(final ?? "none") },
       headline(goals, final)),
    ...goals.map(row));
  return { node, count: goals.length };
}

/** Put the card on the rail — only when this conversation HAS goals.
 *
 * Empty-means-absent, rather than the background section's add-then-hide: this card leads the
 * rail, and a hidden caption still occupies the rail's FIRST slot, so `.rail-cap").first` — how
 * three older tests reach for the rail's own first caption — resolved to a hidden `goals` cap on
 * every thread that never transcribed a goal. The rail is built once per view and nothing
 * repaints this card, so there is no later moment that would need the section to already exist;
 * `background` adds-then-hides precisely because a task can arrive while the view is open.
 */
export function mountGoalsSection(rail, detail) {
  const card = goalsCard(detail);
  if (card.count) rail.add("goals", card.node);
  return card;
}
