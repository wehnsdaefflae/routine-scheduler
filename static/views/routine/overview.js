// A routine's state as sentences under its name — running, idle, off or done; when it fires
// next; how its last run went; the lane it fires with — and its month's spend for the Settings
// tab. Words, not tiles: silence means fine, so only a failed or stopped run or a live one wears
// a colour (quiet.css `.word`).

import { api } from "/static/data/api.js";
import { fmtNum, fmtUsd } from "/static/lib/format.js";
import { el, when } from "/static/lib/util.js";

const QUIET = new Set(["finished", "ok"]);

/** The lane sentence, filled once the lanes are read (`data-status-lane="read"` then); empty for
 *  a routine in no lane. It READS the lane and links to the Routines page, which edits lanes. */
function laneSentence(slug) {
  const node = el("span", { "data-status-lane": "" });
  api("/api/lanes").then((data) => {
    const mine = (data.lanes || []).find((l) => (l.members || []).some((m) => m.slug === slug));
    if (!mine) return;
    const lane = el("a", { href: "#/routines", title: "lanes are edited on the Routines page" }, mine.name);
    node.replaceChildren(...(mine.cron ? [" Fires in the lane ", lane, "'s chain; its own cron is suppressed."]
      : [" In the lane ", lane, ", which has no schedule, so its own cron applies."]));
  }).catch(() => {}).finally(() => { node.dataset.statusLane = "read"; });
  return node;
}

/** The status sentences for routine detail `d`; repainted on every head refresh. */
export function routineStatus(d, slug) {
  const parts = [];
  const live = Boolean(d.active_run);
  if (live) parts.push(el("a", { class: "word live", href: `#/run/${d.active_run}` }, "Running now."));
  else if (d.retired) parts.push("Done: its finish line is reached.");
  else parts.push(d.enabled ? "Idle." : "Off.");
  if (d.enabled && !d.retired) {
    if (d.next_fire) parts.push(" Next run ", when(d.next_fire, { mode: "rel" }), ".");
    else if (!live) parts.push(" Runs when you start it.");
  }
  const lr = d.last_run;
  if (lr && !live) {
    const word = QUIET.has(lr.state) ? "finished"
      : el("span", { class: `word ${lr.state === "failed" ? "err" : "warn"}` }, lr.state);
    parts.push(" Last run ", el("a", { href: `#/run/${lr.run_id}` }, word), " ",
      when(lr.ts, { mode: "rel" }), ".");
  } else if (!lr) parts.push(" Never run.");
  return el("p", { class: "status-line" }, ...parts, laneSentence(slug));
}

/** This month's spend, for the Settings tab; null before the first priced run. */
export function spendLine(d) {
  const c = d.spend?.current;
  if (!c) return null;
  return el("p", { class: "muted" }, `This month (${d.spend.month || "so far"}): `
    + `${fmtUsd(c.cost || 0)}, ${fmtNum(c.tokens || 0)} tokens over ${c.runs || 0} runs.`);
}
