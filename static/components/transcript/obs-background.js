// What a BACKGROUND call's rows say (engine/background/calls.py), and the kill confirmation that ends
// one. A backgrounded call has endings no other kind has:
//
//   started    the turn came back at once; no exit code, no output, no verdict yet
//   landed     its real observation — an ordinary one of its kind, so obs-text.js words it
//   unread     it landed after the run's last turn, so nothing acted on it
//   abandoned  it was still running when the run ended
//   cancelled  the run stopped it on purpose
//
// A command's process group is terminated by a cancel (`stopped_work`); for a call without one only
// the delivery stops. Every sentence keeps the two apart, because only one of them ended the work.

/** What a cancelled call's own observation says: which call, and whether its work really stopped. */
function cancelledText(o) {
  const ending = o.had_landed ? "it had already finished, so its result existed and was dropped"
    : o.stopped_work ? "its command's process group was terminated, so the work really stopped"
    : "only its delivery stopped; the work runs to its own end unread";
  return `CANCELLED — ${o.kind} ${o.handle}: ${ending}`
    + (o.note ? `\n${o.note}` : "")
    + (o.started_turn ? `\nstarted at turn ${o.started_turn}; its result was never delivered` : "");
}

/** The words of a background call's row, or null when `o` is not one — a landed result included.
 *  `resultText(o)` words a result of its kind, for one that is not a command's output. */
export function backgroundText(o, resultText) {
  if (!o?.background) return null;
  if (o.started) {
    return `⏳ ${o.kind} running in the background as ${o.handle} — ${o.brief || ""}\n`
      + "its result arrives as its own row at a later turn";
  }
  if (o.cancelled) return cancelledText(o);
  if (o.abandoned) {
    return `${o.kind} ${o.handle} was still running when the run ended — its result is lost`
      + (o.llm_calls_abandoned ? ` (${o.llm_calls_abandoned} model call(s) closed)` : "");
  }
  if (o.unread) {
    // The FIRST line says it: a reader scans the folds' summaries, where the result alone would
    // read as an ordinary success.
    return `NEVER READ BY THE RUN — ${o.kind} ${o.handle} finished after the last turn, so `
      + "nothing acted on this result:\n"
      + (o.exit == null || o.jail_refused ? o.error || resultText(o)
        : (o.name ? `${o.name} → exit ${o.exit}\n` : "")
          + (o.stdout || "") + (o.stderr ? `\n[stderr] ${o.stderr}` : ""));
  }
  return null;
}

/** The state word of a background call's row: `running`, `lost` (nobody read the result),
 *  `cancelled` (stopped on purpose, so nothing was mislaid) — "" for any other row. */
export function backgroundState(o) {
  if (!o) return "";
  if (o.cancelled && (o.background || o.kind === "kill")) return "cancelled";
  if (!o.background) return "";
  if (o.started) return "running";
  if (o.unread || o.abandoned) return "lost";
  return "";
}

/** What a `kill` did. One action, two namespaces: `n` addresses a child run, `handle` a background
 *  call, and each is confirmed in its own words. */
export function killText(o) {
  if (o.error) return o.error;
  if (!o.handle) {
    return `child run #${o.n} ${o.already_finished ? "had already finished"
      : o.status === "stopping" ? "was told to stop and is still winding down" : "terminated"}`;
  }
  const what = o.background_kind
    ? `${o.background_kind}${o.brief ? `: ${o.brief}` : ""}` : "background call";
  const ending = o.had_landed ? "it had already finished, so its result was dropped"
    : o.stopped_work ? "the work is being stopped: its whole process group is terminated"
    : "the work is NOT stopped — only its delivery; it runs to its own end unread";
  return `background call ${o.handle} cancelled (${what}) — ${ending}`
    + "\nits observation will not be delivered; what it spent is booked against this run either way."
    + (Array.isArray(o.in_flight) ? `\nstill in flight: ${o.in_flight.join(", ") || "nothing"}` : "");
}
