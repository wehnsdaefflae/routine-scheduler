// What the fleet OWED and did not deliver (GET /api/health/blocked): a refused fire, a stopped
// chain, a stale backup. None of them produces a run, so nothing built over runs can show them. Zero
// is the good reading, and the section says it: an absent one would look the same.
//
// The label, the unit and the "waiting on you" line of a row are the server's, so an event name this
// page has never heard of still reads right. A row counts in ONE of two units — an incident by how
// often it happened, a standing condition by how long it has stood — and the two are never added.

import { th } from "/static/components/ui/table.js";
import { fmtInt, fmtStamp, plural } from "/static/lib/format.js";
import { el, emptyState } from "/static/lib/util.js";
import { emptySection, foldRows, readOrNull, routineHref, statSection } from "/static/views/stats/parts.js";

const TITLE = "Blocked work";
const WINDOW_DAYS = 7;   // a week covers every routine's cadence

/** The events whose subject is a lane. A lane id is opaque and can look like a slug, so the event
 *  says which one it is, never the id's characters. */
const LANE_EVENTS = new Set(["lane_fire_refused", "lane_fire_paused", "lane_fire_missed",
                             "lane_chain_stopped"]);
/** The events whose subject may be anything — a lane, a connection, the daemon, the library's repo —
 *  so it is a routine only when it is a known one. */
const ANY_SUBJECT = new Set(["scheduler_tick_error", "commit_failed"]);

function magnitudeCell(r) {
  if (r.kind !== "standing") {
    return el("td", { class: "num", title: "times it happened" }, fmtInt(r.count));
  }
  const h = r.standing_hours;
  const span = h < 48 ? `${Math.round(h)} h` : `${Math.round(h / 24)} d`;
  return el("td", { class: "num faint", title: "how long this one condition has stood — its "
    + "watcher files a row a day while it holds, so there is nothing here to count" },
  `${span} standing`);
}

/** Whose it was, with the link it can have: a lane leads to the page the lanes live on, a routine or
 *  conversation to its own, and an instance-wide event names the instance. */
function subjectCell({ event, subject }, kinds) {
  if (!subject) return el("td", { class: "faint" }, "the instance");
  if (LANE_EVENTS.has(event)) {
    return el("td", {}, el("a", { href: "#/routines", title: `lane ${subject}` }, "a lane"),
      el("span", { class: "faint small" }, ` ${subject}`));
  }
  // a routine no run of which is kept is not in `kinds`, and is exactly what a refused fire names
  const href = routineHref(subject, kinds[subject] ?? (ANY_SUBJECT.has(event) ? "" : "routine"));
  return el("td", {}, href ? el("a", { href }, subject) : subject);
}

function rowFor(r, kinds) {
  return el("tr", {},
    el("td", {}, el("div", {}, r.event),
      // the row stays: what the run held up really did not happen, only its verdict changed
      r.corrected ? el("div", { class: "faint small" }, "corrected — the run behind this was "
        + "resumed and finished ok") : null,
      r.operator ? el("div", { class: "small" }, `waiting on you — ${r.waiting_on_you}`) : null,
      el("div", { class: "faint small" }, r.means)),
    subjectCell(r, kinds),
    magnitudeCell(r),
    el("td", { class: "faint small" }, fmtStamp(r.first_ts)),
    el("td", { class: "faint small" }, fmtStamp(r.last_ts)),
    el("td", { class: "small" }, r.detail));
}

/** What is known to be over, in one line: a table of history is how the one live row is missed. */
function resolvedLine(over) {
  if (!over.length) return null;
  return el("div", { class: "faint small" }, `${fmtInt(over.length)} resolved since — `
    + over.map((r) => `${r.event}${r.subject ? ` (${r.subject})` : ""}: ${r.resolved_note}`).join(" · "));
}

/** The blocked-work section, or null when it cannot be read. `kinds` maps a slug to its kind. */
export async function blockedSection(kinds) {
  const d = await readOrNull(`/api/health/blocked?days=${WINDOW_DAYS}`);
  if (!d) return null;
  const rows = d.rows.filter((r) => !r.resolved);
  const over = d.rows.filter((r) => r.resolved);
  const sub = [`what the fleet owed and did not do in the last ${d.window_days} `
    + "days — refused fires, stopped lane chains, capped triggers, commits that did not land, "
    + "a stale backup. None of these produces a run, so no other surface on this page can "
    + "carry them.", resolvedLine(over)];
  if (!rows.length) {
    return emptySection(TITLE, sub, emptyState("✓", "nothing blocked",
      over.length ? "everything that was blocked this week has been resolved"
        : `no work was owed and skipped in the last ${d.window_days} days`));
  }
  const incidents = rows.filter((r) => r.kind !== "standing").reduce((n, r) => n + r.count, 0);
  const times = `${fmtInt(incidents)} ${incidents === 1 ? "time" : "times"} something due did not happen`;
  const standing = d.standing_rows ? ` · ${plural(d.standing_rows, "condition")} standing` : "";
  const head = el("tr", {}, th("what did not happen"), th("whose"), th("how much", "", "num"),
    th("first"), th("newest"), th("newest detail"));
  return statSection(TITLE,
    [...sub, el("div", {}, `${times}${standing} · zero is the good reading`)],
    head, foldRows(rows.map((r) => rowFor(r, kinds)), 8, "rows"));
}
