// How each model served one routine: its runs grouped by model, effort and deliberation, comparable
// once it has run on more than one. A rebuilt run's catalog name and effort are unknown, so its
// provider id stands in for the name.

import { th } from "/static/components/ui/table.js";
import { none, rebuiltMark } from "/static/views/changes/folds.js";
import { fmtNum, fmtPct } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

const decimal = (v) => (v == null ? "—" : String(Math.round(v * 100) / 100));

function groupRow(g) {
  const num = (label, ...value) => el("td", { class: "num inline", "data-label": label }, ...value);
  const served = [g.model_id ? `provider id ${g.model_id}` : "", g.last ? `last run ${g.last}` : ""];
  return el("tr", { "data-model": g.model || g.model_id || "" },
    el("td", { class: "mono inline", title: served.filter(Boolean).join(" · ") },
      g.model || g.model_id || "—"),
    el("td", { class: "mono inline", "data-label": "effort" }, g.effort || "—"),
    el("td", { class: "mono inline", "data-label": "delib." }, g.deliberation || "—"),
    num("runs", String(g.runs), g.rebuilt ? rebuiltMark(g.rebuilt) : null),
    num("met", fmtPct(g.met_rate)),
    num("failed", fmtPct(g.failed)),
    num("disputed", decimal(g.disputed)),
    num("interv.", decimal(g.interventions)),
    num("volume", g.volume == null ? "—" : fmtNum(g.volume)),
    num("turns", decimal(g.turns)),
    num("min", g.elapsed_s == null ? "—" : (g.elapsed_s / 60).toFixed(1)));
}

/** The model-fit table of a routine's `groups`, or the line saying there is none yet. */
export function modelFit(groups) {
  if (!groups.length) return none("no fingerprinted run yet");
  return el("div", { class: "tablewrap" }, el("table", {
    class: "list stack fit-table",
    title: "runs grouped by what served them — comparable once the routine has run on more than one" },
  el("thead", {}, el("tr", {}, th("model"), th("effort"), th("deliberation"),
    th("runs", "", "num"), th("met", "share of owed lines met", "num"),
    th("failed", "share of runs failed or aborted", "num"),
    th("disputed", "claims disputed per run", "num"),
    th("interventions", "your interventions per run", "num"),
    th("volume", "median context volume per run", "num"), th("turns", "median per run", "num"),
    th("minutes", "median per run", "num"))),
  el("tbody", {}, ...groups.map(groupRow))));
}
