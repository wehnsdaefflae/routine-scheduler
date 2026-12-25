// What ONE run of a routine costs (GET /api/changes/<slug>/cost): the figure a budget is set in,
// beside the Outcome panel because together they say what the routine produces and what a run of it
// costs to produce it.
//
// Every figure says what it rests on: how many runs, how many of them unmeasured or unpriced. An
// unmeasured run is no reading, so a median over none is a dash and never a zero. The trend verdict
// is the server's flag passed through, never derived here a second time.

import { mountPanel } from "/static/views/changes/panel.js";
import { none } from "/static/views/changes/folds.js";
import { th } from "/static/components/ui/table.js";
import { fmtNum, fmtUsd, plural } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

/** A window's volume figure, "—" when none of its runs was measured: the server's median of nothing
 *  is 0. */
const volume = (side, value) => (side.measured ? fmtNum(value) : "—");

/** The headline: what a run typically costs, over the routine's most recent runs. */
function typical(p) {
  const t = p.typical;
  const figure = [`${volume(t, t.volume_median)} volume`, `${fmtNum(t.turns_median)} turns`];
  if (t.notional_priced) figure.push(`${fmtUsd(t.notional_median)} notional`);
  const basis = [`median over its last ${plural(t.runs, "run")}${p.runs > t.runs ? ` of ${p.runs}` : ""}`];
  if (t.runs < p.typical_window) basis.push(`fewer than the ${p.typical_window} it is read over`);
  if (t.measured < t.runs) basis.push(`${t.runs - t.measured} unmeasured`);
  basis.push(t.notional_priced ? `${t.notional_priced} priced` : "none priced",
    `dearest ${volume(t, t.volume_max)} volume`);
  return [
    el("div", { class: "cost-figure", "data-cost-typical": "" }, figure.join(" · "),
      el("span", { class: "faint" }, " per run")),
    el("div", { class: "sub" }, basis.join(" · ")),
  ];
}

function windowRow(label, side) {
  return el("tr", { "data-cost-window": label },
    el("td", {}, label),
    el("td", { class: "num inline", "data-label": "runs" }, String(side.runs)),
    el("td", { class: "num inline", "data-label": "volume" }, volume(side, side.volume_median)),
    el("td", { class: "num inline", "data-label": "turns" },
      side.runs ? fmtNum(side.turns_median) : "—"));
}

/** The pair of windows the trend flag judged, so the panel and the flag agree. */
function windows(p) {
  return el("div", { class: "tablewrap" }, el("table", { class: "list stack" },
    el("thead", {}, el("tr", {},
      th("window", `the last ${p.trend.window} runs against the ${p.trend.window} before them — `
        + "the pair the trend flag judges"),
      th("runs", "", "num"), th("volume", "median per run", "num"),
      th("turns", "median per run", "num"))),
    el("tbody", {}, windowRow("baseline", p.baseline), windowRow("recent", p.recent))));
}

function trendLine({ evaluated, flagged, reasons }) {
  if (!evaluated) {
    return el("div", { class: "faint small" },
      "too few runs on one side to compare windows — the figure above still stands");
  }
  if (!flagged) return el("div", { class: "faint small" }, "no cost regression flagged");
  return el("div", { class: "cost-flagged small" }, `⚠ flagged: ${reasons.join(" · ")}`);
}

function paint(p) {
  if (!p.runs) {
    return [none("no run in the usage stream yet — a per-run cost appears once it has run",
      { "data-cost": "no-runs" })];
  }
  return [...typical(p), windows(p), trendLine(p.trend)];
}

/** Fill `box` with the routine's per-run cost; returns mountPanel's `{ reload, dispose }`. */
export function mountCost(box, slug) {
  return mountPanel(box, `/api/changes/${encodeURIComponent(slug)}/cost`, paint);
}
