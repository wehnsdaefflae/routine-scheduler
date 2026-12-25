// The rail's GOALS card: what the person ASKED FOR, and whether the newest reply delivered it. Render
// only, on purpose: a person changes a goal by saying so, and the run is the scribe of the list, never
// its author. It asks nothing of the server: the conversation detail carries the goals
// (rsched/engine/goals/goals.py) and the newest reply's `final`.

import { el } from "/static/lib/util.js";

const MARK = { open: "○", met: "✓", dropped: "✗" };

/** What the NEWEST reply declared about the whole list. `final` is its own declaration, null when it
 *  made none — never derived from the marks: a reply can hand back with every goal met. */
function headline(goals, final) {
  const open = goals.filter((g) => g.status === "open").length;
  if (final === true) return "final reply";
  if (final === false) return open ? `handed back — ${open} open` : "handed back";
  return open ? `${open} open` : "no reply has declared itself final yet";
}

/** What does not fit on a goal's line, as its tooltip. */
function details(goal) {
  return [
    goal.status === "met" && goal.evidence && `met: ${goal.evidence}`,
    goal.status === "open" && goal.remains && `last left unmet: ${goal.remains}`,
    goal.status === "dropped" && goal.dropped_by && `dropped on: “${goal.dropped_by}”`,
    goal.quote && `your words: “${goal.quote}”`,
  ].filter(Boolean).join("\n");
}

function row(goal) {
  const status = MARK[goal.status] ? goal.status : "open";
  return el("div", { class: `goal-row g-${status}`, "data-goal": goal.id || "" },
    el("div", { class: "goal-line", title: details(goal) },
      el("span", { class: "goal-mark" }, MARK[status]),
      el("span", { class: "goal-id" }, goal.id || ""),
      el("span", { class: "goal-text" }, goal.text || ""),
      el("span", { class: "goal-verdict" }, status)),
    // faint: the check's objection is on record, but the run's word stood
    goal.disputed ? el("div", { class: "goal-dispute faint small" },
      `disputed: ${goal.disputed}`) : null);
}

/** Put the card on the rail when the conversation HAS goals. Absent otherwise, not hidden: it leads the
 *  rail, and a hidden caption would still be the rail's first. */
export function mountGoalsSection(rail, detail) {
  const goals = Array.isArray(detail.goals) ? detail.goals : [];
  if (!goals.length) return;
  const final = typeof detail.final === "boolean" ? detail.final : null;
  rail.add("goals", el("div", { class: "goals-card", "data-goals-card": "" },
    el("div", { class: "goals-final", "data-goals-final": String(final ?? "none") },
      headline(goals, final)),
    ...goals.map(row)));
}
