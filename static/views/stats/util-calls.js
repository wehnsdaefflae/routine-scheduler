// Every global util's life story: created and last revised, how often it ran, succeeded, was
// mis-called or refused, and when it first and last ran. An unknown is a dash or "never", never a
// zero. It answers "which util is unreliable?".

import { th } from "/static/components/ui/table.js";
import { fmtInt, fmtPct } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";
import { foldRows, statSection } from "/static/views/stats/parts.js";

const SHOWN = 25;

const day = (iso) => (iso ? String(iso).slice(0, 10) : "—");
const count = (n) => el("td", { class: "num" }, n ? fmtInt(n) : "—");
const dayCell = (iso) => el("td", { class: "muted" }, day(iso));

/** The name, and what sets it apart. Deleted is a fact about a util, not a failure, so it is quiet. */
function nameCell(r) {
  return el("td", { title: r.summary || "" }, r.name,
    r.in_library ? null : el("span", { class: "chip disabled", style: "margin-left:6px" }, "deleted"));
}

function rowFor(r) {
  return el("tr", {},
    nameCell(r),
    dayCell(r.created),
    dayCell(r.revised),
    el("td", { class: "num" }, r.executed ? fmtInt(r.executed) : "never"),
    el("td", { class: "num" }, r.executed ? `${fmtInt(r.ok)} (${fmtPct(r.ok / r.executed)})` : "—"),
    count(r.error), count(r.usage_error), count(r.denied), count(r.rejected), count(r.missing),
    dayCell(r.first_executed),
    dayCell(r.last_executed));
}

/** The util table for `/api/stats`' `utils`, null without one: busiest first, as served, and those
 *  the library no longer holds behind a reveal of their own. */
export function utilsSection(u) {
  if (!u?.utils?.length) return null;
  const head = el("tr", {}, th("util"), th("created"), th("last revised"),
    th("executed", "", "num"),
    th("ok", "exit 0", "num"),
    th("errors", "non-zero exit (util ran and failed)", "num"),
    th("syntax err", "exit 2 — called with bad arguments (argparse convention)", "num"),
    th("denied", "reserved util switched off / kind not permitted — rejected before running", "num"),
    th("rejected", "malformed action (schema/field problems) — rejected before running", "num"),
    th("missing", "called by a name that doesn't exist in the library", "num"),
    th("first executed"), th("last executed"));
  return statSection("Global utils",
    ["per-util reliability: dates from the library's git history; counts from each run's usage record ",
     `(durable) plus ${fmtInt(u.backfill_runs)} pre-stream runs backfilled from retained transcripts. `,
     "Denied/rejected calls never ran (caught at validation), so those counts begin with the stream."],
    head,
    [...foldRows(u.utils.filter((r) => r.in_library).map(rowFor), SHOWN, "utils"),
     ...foldRows(u.utils.filter((r) => !r.in_library).map(rowFor), 0, "deleted utils")]);
}
