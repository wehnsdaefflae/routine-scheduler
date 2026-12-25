// The engine's neutral RECORDS about a run, one line each: what happened TO it — context compacted,
// an oversight rung firing, a call a person stopped — rather than what the model did.
//
// Payload in, string out. Every field is optional, so every one has a fallback: a missing field must
// never read as a confident "undefined".

/** The compaction line: which pass ran, with only the numbers its payload has. */
export function compactionText(payload) {
  const p = payload || {};
  // A failed archive is a designed degrade (the digest took the pass), so it is a note here and
  // never an error card.
  const degraded = p.archival_degraded ? ` (history archival degraded: ${p.archival_degraded})` : "";
  return `— ${compactionPass(p)} —${degraded}`;
}

function compactionPass(p) {
  const span = (o) => o.before_estimated_tokens != null
    ? `${o.before_estimated_tokens} → ${o.after_estimated_tokens} estimated tokens`
    : `${o.before_chars} → ${o.after_chars} chars`;
  const files = `${p.history_files} files, browsable in the rail's files card`;
  const clamp = p.clamp || p.window_guard?.clamp || null;
  if (p.window_guard) {
    const g = p.window_guard;
    const held = g.corrected_tokens != null ? `${g.corrected_tokens} tokens`
      : `${g.corrected_chars} chars`;
    return `window corrected: ${g.model} really holds ${held}`
      + (clamp ? `; clamped ${clamp.clamped_messages} oversized, ${span(clamp)}` : "");
  }
  if (clamp) {
    return `window clamp: ${clamp.clamped_messages} oversized `
      + `${clamp.clamped_messages === 1 ? "body" : "bodies"} trimmed in place, ${span(clamp)}`;
  }
  if (p.archival_abandoned) {
    return `background archive abandoned: the run ended before the ${p.elided_messages} `
      + "elided messages finished archiving; the digest and the full transcript stand";
  }
  // An archive off the hot path carries no span: the digest already took the pass.
  if (p.background) {
    return p.archival_degraded ? "background archive did not land"
      : `background archive landed: ${p.elided_messages} messages → history/ (${files})`;
  }
  if (p.mode === "llm-history") {
    return `context archived: ${p.elided_messages} messages → history/ (${files}), ${span(p)}`;
  }
  if (p.before_estimated_tokens != null || p.before_chars != null) {
    return `context compacted: `
      + `${p.elided_messages ? `${p.elided_messages} messages digested, ` : ""}${span(p)}`;
  }
  return "compaction: nothing elided this pass";
}

/** A finish that STOOD while declared stages went unentered: a notice, not a refusal. */
export function stagesSkippedText(p) {
  return `— stages skipped: ${(p?.skipped || []).join(", ")} `
    + `(entered: ${(p?.entered || []).join(", ") || "none"}) —`;
}

/** The escalation ladder's records (engine/oversight/ladder.py), by what became of the rung. `failed`
 *  is the mechanism raising, `skipped` a rung declining to run: the two must never read alike. */
export const OVERSIGHT_TEXT = {
  // Why it fired, the turns it judges and the budget it was given: supervision costs turns.
  dispatch: (p) => `— ↑ rung ${p?.rung ?? "?"} fired at turn ${p?.turn ?? "?"}`
    + ` (${p?.reason || "interval"}), judging turns `
    + `${p?.since_turn ?? "?"}–${p?.turn ?? "?"}`
    + ` on ${p?.oversight_turns ?? "?"} turns of its own —`,
  // The verdict alone; the directive's prose arrives as a `user_injection`.
  directive: (p) => `— ↑ rung ${p?.rung ?? "?"}: ${p?.verdict ?? "?"}`
    + ` · ${p?.disposition ?? "?"} · next rung in ${p?.next_rung_in ?? "?"} turns`
    + `${p?.next_look ? ` · next look: ${p.next_look}` : ""} —`,
  skipped: (p) => `— ↑ oversight${p?.rung ? ` rung ${p.rung}` : ""} skipped: `
    + `${p?.reason || "no reason recorded"} —`,
  failed: (p) => `— ↑ oversight${p?.rung ? ` rung ${p.rung}` : ""} FAILED: `
    + `${p?.error || "no error recorded"} —`,
  // Turns spent and nothing said, which is not the same as "continue".
  none: (p) => `— ↑ rung ${p?.rung ?? "?"} handed back no directive`
    + `${p?.status ? ` (child ${p.status})` : ""} —`,
};

/** A person stopped one call — said, so a reader can tell it from a call that died on its own. */
export function actionCancelledText(p) {
  return `— ✕ cancelled by the user: ${p?.kind ?? "?"}`
    + `${p?.brief ? ` · ${p.brief}` : ""} —`;
}

/** The run's header line. */
export function headerText(ev) {
  return `run ${ev.run_id} · ${ev.orchestrator?.endpoint || "?"}:${ev.orchestrator?.model || "?"}`
    + ` · workflow ${ev.workflow?.slug || "?"}`;
}
