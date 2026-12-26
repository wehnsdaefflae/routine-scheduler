// What each routine spent per calendar month, off the durable usage stream: the series that outlives
// the run directories, and says whether a routine is growing.

import { th } from "/static/components/ui/table.js";
import { fmtNum } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";
import { NBSP, fmtNotional, foldRows, linked, routineHref, statSection, unpricedNote }
  from "/static/views/stats/parts.js";

const SHOWN_MONTHS = 6;
const MOVED = 0.2;   // a month within 20% of the one before is steady

const spend = (c) => (c ? `${fmtNum(c.volume)} · ${fmtNotional(c)}` : NBSP);

function trendChip(now, before) {
  if (!now || !before) return NBSP;
  const [cls, word] = now.volume > before.volume * (1 + MOVED) ? ["partial", "↑ growing"]
    : now.volume < before.volume * (1 - MOVED) ? ["ok", "↓ shrinking"] : ["bare", "→ steady"];
  return el("span", { class: `chip ${cls}` }, word);
}

function monthTotals(rows, months) {
  const totals = {};
  for (const [, cells] of rows) {
    for (const m of months.filter((month) => cells[month])) {
      totals[m] ??= { volume: 0, notional: 0, unpriced_runs: 0 };
      totals[m].volume += cells[m].volume;
      totals[m].notional += cells[m].notional;
      totals[m].unpriced_runs += cells[m].unpriced_runs;
    }
  }
  return totals;
}

/** One row per routine, one column per month: context volume and notional cost. `kinds` maps a slug
 *  to `routine` or `conversation`. The conversations, one-offs with a timestamp for a name, subtotal
 *  into one row that opens onto them. */
export function monthlySection(monthly, kinds) {
  const months = (monthly?.months || []).slice(-SHOWN_MONTHS);
  const rows = Object.entries(monthly?.by_routine || {});
  if (!months.length || !rows.length) return null;
  const [latest, previous] = [months.at(-1), months.at(-2)];
  const monthCells = (cells) => months.map((m) => el("td",
    { class: "num", title: cells[m] ? unpricedNote(cells[m]) : "" }, spend(cells[m])));
  const rowFor = ([slug, cells]) => el("tr", {},
    el("td", {}, linked(slug, routineHref(slug, kinds[slug]))),
    ...monthCells(cells),
    el("td", {}, trendChip(cells[latest], cells[previous])));

  const isConversation = ([slug]) => kinds[slug] === "conversation";
  const conversations = rows.filter(isConversation);
  const body = rows.filter((r) => !isConversation(r)).map(rowFor);
  if (conversations.length) {
    const subtotal = el("tr", { class: "subtotal" },
      el("td", {}, `conversations · ${conversations.length}`),
      ...monthCells(monthTotals(conversations, months)), el("td", {}, NBSP));
    body.push(...foldRows([subtotal, ...conversations.map(rowFor)], 1, "conversations"));
  }
  return statSection("Monthly spend by routine",
    "context volume · notional cost per calendar month, from the durable usage stream — unlike the tables above, this survives run retention",
    el("tr", {}, th("routine"), ...months.map((m) => th(m, "", "num")), th("trend")), body);
}
