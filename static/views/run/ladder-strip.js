// The rail's OVERSIGHT strip: what the escalation ladder did to this run — what became of the last
// rung, the ruling still in force, and how far off the next escalation is.

import { plural } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

const VERDICT_CLASS = { on_track: "ok", off_track: "warn", stuck: "bad", failing: "bad" };

const ruling = (ladder) => `${ladder.verdict || "?"} · ${ladder.disposition || "?"}`;

/** What became of the last rung, as [tone, sentence]. A rung that broke is never worded as one that
 *  was skipped, and a skip is as loud as a verdict: a run nobody supervised must not look like a
 *  run nobody needed to. */
function lastRung(ladder) {
  const rung = `rung ${ladder.rung || "?"}`;
  const reason = ladder.last_reason;
  if (ladder.last === "failed") return ["bad", `${rung} BROKE — ${reason || "no error recorded"}`];
  if (ladder.last === "skipped") return ["warn", `${rung} did not run — ${reason || "no reason recorded"}`];
  if (ladder.last === "silent") {
    return ["warn", `${rung} handed back no directive${reason ? ` (${reason})` : ""}`];
  }
  if (ladder.last === "dispatched") return ["", `${rung} is reading the run now`];
  return [VERDICT_CLASS[ladder.verdict] || "", `${rung}: ${ruling(ladder)}`];
}

/** The strip for the run detail's `ladder` record. */
export function ladderStrip(ladder) {
  const line = (cls, text) => el("div", { class: cls }, text);
  const [tone, last] = lastRung(ladder);
  const rows = [line(`ls-last ${tone}`, last)];
  // the ruling stays in force when a later rung said nothing, so it stays on the strip
  if (ladder.verdict && ladder.last !== "ruled") {
    rows.push(line(`ls-ruling ${VERDICT_CLASS[ladder.verdict] || ""}`, `last ruling: ${ruling(ladder)}`));
  }
  if (ladder.turns_to_next != null) {
    rows.push(line("faint small", `next escalation in ${plural(ladder.turns_to_next, "turn")}`));
  }
  if (ladder.next_look) rows.push(line("faint small", `next look: ${ladder.next_look}`));
  const counts = [[ladder.dispatched, "dispatched"], [ladder.skipped, "skipped"],
                  [ladder.failed, "FAILED"]].filter(([n]) => n).map(([n, what]) => `${n} ${what}`);
  if (counts.length) rows.push(line("faint small", counts.join(" · ")));
  return el("div", { class: "ladderstrip", "data-ladder": ladder.last || "" }, rows);
}
