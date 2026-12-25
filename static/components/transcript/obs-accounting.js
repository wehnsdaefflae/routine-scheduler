// The two sentences a transcript says about a finish's ACCOUNTING (engine/finish/accounting.py): why a
// finish was deferred for it, and what a finish that stood recorded.

/** What the accounting of a deferred finish left open. One clause per key of the engine's
 *  `accounting.problems`: a key without a clause here would be a deferral whose reason the operator
 *  cannot see. */
export function accountingGaps(found) {
  const parts = [];
  // No field arrived at all: these ids are what the finish owed, not what it got wrong.
  if ((found.absent || []).length) {
    parts.push(`no accounting field arrived — nothing received for ${found.absent.join(", ")}`);
  }
  if ((found.missing || []).length) parts.push(`no verdict for ${found.missing.join(", ")}`);
  if ((found.bare || []).length) parts.push(`no note behind ${found.bare.join(", ")}`);
  if ((found.placeholder || []).length) {
    parts.push(`a placeholder account: ${found.placeholder.join(", ")}`);
  }
  if ((found.refused || []).length) parts.push(found.refused.join("; "));
  return parts.join(" · ") || "an entry did not parse";
}

/** What a finish recorded: the verdict on each line, the outcomes it newly proved, where a check of
 *  its transcript disagreed — or that the finish line is reached. */
export function accountingLine(p) {
  if (p.goal_reached) {
    return "— the finish line is reached: scheduling stops; a Decisions card asks to "
      + "confirm retiring the routine —";
  }
  // The run was asked about its recipe and named no revision: an answer, not an empty accounting.
  if (p.revisions === "none") {
    return "— the run found its own recipe sound — no revision proposed —";
  }
  const judged = Object.entries(p.judged || {}).map(([id, v]) => `${id} ${v}`).join(" · ");
  const met = (p.met || []).length ? ` · proved ${p.met.join(", ")}` : "";
  const disputed = (p.disputed || []).length
    ? ` · a check of the transcript disagreed on ${p.disputed.join(", ")}` : "";
  return `— accounting: ${judged || "nothing owed"}${met}${disputed} —`;
}
