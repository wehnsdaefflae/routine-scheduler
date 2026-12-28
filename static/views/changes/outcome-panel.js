// What a routine exists to PRODUCE, against what it cost (GET /api/changes/<slug>/outcome). It leads
// the development view because every other reading there is about process, and a routine can be
// healthy on all of them while it produces nothing. Nothing the routine says about itself is shown.

import { mountPanel } from "/static/views/changes/panel.js";
import { th } from "/static/components/ui/table.js";
import { fmtNum, fmtUsd } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

/** How a measure moved over the window: a count by its change, a level from first to last. */
function moved(m) {
  if (m.readings < 2) return el("span", { class: "faint" }, m.readings ? "one reading" : "no reading");
  const better = m.better === "higher" ? m.change > 0 : m.change < 0;
  const cls = m.change === 0 ? "faint" : better ? "ok" : "bad";
  const text = m.kind === "level" ? `${fmtNum(m.first)} → ${fmtNum(m.last)}`
    : `${m.change > 0 ? "+" : ""}${fmtNum(m.change)}`;
  return el("span", { class: `outcome-move ${cls}` }, text);
}

/** Whether any run of the window has a volume; the server sums none of them to 0. */
const volumeKnown = (cost) => cost.runs === 0 || cost.unmeasured_runs < cost.runs;

/** The volume one unit of progress cost. "no progress" is a verdict and needs the two readings a
 *  change is made of; without them nothing is known. */
function perUnit(m, cost) {
  if (m.kind !== "count" || m.readings < 2) return "—";
  if (m.per_unit == null) return el("span", { class: "bad" }, "no progress");
  return volumeKnown(cost) ? fmtNum(m.per_unit) : "—";
}

function measureTable(data) {
  return el("div", { class: "tablewrap" }, el("table", { class: "list stack outcome-table" },
    el("thead", {}, el("tr", {}, th("measure"), th("moved", `over the last ${data.weeks} weeks`),
      th("volume per unit", "the window's context volume for each unit of progress — none when it made none"))),
    el("tbody", {}, ...data.measures.map((m) => el("tr", { "data-measure": m.id },
      el("td", {}, m.label, el("span", { class: "mono faint small" }, ` ${m.id}`),
        ...(m.absent ? [el("span", { class: "faint small", "data-absent": String(m.absent) },
          ` · ${m.absent} ${m.absent === 1 ? "run" : "runs"} could not compute it`)] : [])),
      el("td", { class: "num inline", "data-label": "moved" }, moved(m)),
      el("td", { class: "num inline", "data-label": "per unit" }, perUnit(m, data.cost)))))));
}

function costLine(data) {
  const c = data.cost;
  const parts = [`${c.runs} runs`, `${volumeKnown(c) ? fmtNum(c.volume) : "—"} volume`];
  if (c.notional_runs) parts.push(`${fmtUsd(c.notional)} notional (${c.notional_runs} priced)`);
  if (c.unmeasured_runs) parts.push(`${c.unmeasured_runs} unmeasured`);
  if (data.unreadable_runs) parts.push(`${data.unreadable_runs} without an outcome reading`);
  return el("div", { class: "sub" }, `last ${data.weeks} weeks: ${parts.join(" · ")}`);
}

function paint(data) {
  if (!data.declared) {
    return [el("div", { class: "dev-none summons small", "data-outcome": "undeclared" },
      "it declares no outcome — nothing says, as a number, what it exists to produce for its principal")];
  }
  return [el("div", { class: "sub" }, `for ${data.principal}`), measureTable(data), costLine(data)];
}

/** Fill `box` with the routine's outcome; returns mountPanel's `{ reload, dispose }`. */
export function mountOutcome(box, slug) {
  return mountPanel(box, `/api/changes/${encodeURIComponent(slug)}/outcome`, paint);
}
