// What ONE run of this routine costs (GET /api/changes/<slug>/cost, readmodels/costs/per_run.py,
// D163) — the figure a budget is actually set in. It sits beside the Outcome panel in a routine's
// development view, because the two answer one question between them: what the routine produces,
// and what a run of it costs to produce it. The other cost readings on this instance answer
// neither: the Stats tab rolls spend up per calendar MONTH, and Recipe health reduces the trend
// to a flag with a median buried in a `reasons` string.
//
// HONESTY RULE, and it is the whole reason this panel is not three numbers: every figure here
// says what it rests on. The headline is a median over the routine's LAST `typical_window` runs
// — bounded, so it answers for how the routine behaves now rather than for every release it has
// ever had — and it names how many runs that is, how many were unmeasured and the dearest among
// them. The trend verdict is passed through from the flag, never re-derived here.

import { api } from "/static/data/api.js";
import { fmtNum, fmtUsd } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

const num = (v) => (v == null ? "—" : fmtNum(v));

/** The headline: what a run of it typically costs, over its most recent runs. */
function typical(p) {
  const t = p.typical;
  const parts = [`${num(t.volume_median)} volume`, `${num(t.turns_median)} turns`];
  if (t.notional_priced) parts.push(`${fmtUsd(t.notional_median)} notional`);
  return [
    el("div", { class: "cost-figure", "data-cost-typical": "" }, parts.join(" · "),
      el("span", { class: "faint" }, " per run")),
    el("div", { class: "sub" },
      `median over its last ${t.runs} run${t.runs === 1 ? "" : "s"}`
      + (p.runs > t.runs ? ` of ${p.runs}` : "")
      + (t.measured < t.runs ? ` · ${t.runs - t.measured} unmeasured` : "")
      + (t.notional_priced ? ` · ${t.notional_priced} priced` : " · none priced")
      + ` · dearest ${num(t.volume_max)} volume`),
  ];
}

function windowRow(label, side) {
  return el("tr", { "data-cost-window": label },
    el("td", {}, label),
    el("td", { class: "num inline", "data-label": "runs" }, String(side.runs || 0)),
    el("td", { class: "num inline", "data-label": "volume" },
      side.runs ? num(side.volume_median) : "—"),
    el("td", { class: "num inline", "data-label": "turns" },
      side.runs ? num(side.turns_median) : "—"));
}

/** The pair `recent_trend` judged — the same two windows, so the panel and the flag agree. */
function windows(p) {
  const th = (l, title = "", cls = "") => el("th", { title: title || null, class: cls || null }, l);
  return el("div", { class: "tablewrap" }, el("table", { class: "list stack" },
    el("thead", {}, el("tr", {}, th("window", `the last ${p.trend.window} runs against the `
      + `${p.trend.window} before them — the pair the trend flag judges`),
      th("runs", "", "num"), th("volume", "median per run", "num"),
      th("turns", "median per run", "num"))),
    el("tbody", {}, windowRow("baseline", p.baseline), windowRow("recent", p.recent))));
}

/** The trend verdict, passed through from the flag — never re-derived here. */
function trendLine(p) {
  const t = p.trend;
  if (!t.evaluated) {
    return el("div", { class: "faint small" },
      "too few runs on one side to compare windows — the figure above still stands");
  }
  if (!t.flagged) return el("div", { class: "faint small" }, "no cost regression flagged");
  return el("div", { class: "cost-flagged small" },
    `⚠ flagged: ${(t.reasons || []).join(" · ")}`);
}

/** Fill `box` with the routine's per-run cost; returns `{ reload }` like mountOutcome. */
export function mountCost(box, slug) {
  let seq = 0;
  async function reload() {
    const mine = ++seq;
    let p;
    try { p = await api(`/api/changes/${encodeURIComponent(slug)}/cost`); }
    catch (err) {
      if (mine === seq) {
        box.replaceChildren(el("div", { class: "faint small" }, `couldn't load: ${err.message}`));
      }
      return;
    }
    if (mine !== seq) return;
    if (!p.runs) {
      box.replaceChildren(el("div", { class: "dev-none faint small", "data-cost": "no-runs" },
        "no run in the usage stream yet — a per-run cost appears once it has run"));
      return;
    }
    box.replaceChildren(...typical(p), windows(p), trendLine(p));
  }
  reload().catch(() => {});
  return { reload };
}
