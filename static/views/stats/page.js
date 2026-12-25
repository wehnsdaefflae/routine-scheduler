// Stats: what every run of the routines and conversations cost, and how the fleet is doing. The
// roll-up is one read (GET /api/stats), recomputed on the server at every call; the four sections
// about the fleet's health have sources of their own, so one that cannot be read drops out alone.

import { api } from "/static/data/api.js";
import { hideTip } from "/static/components/ui/charts.js";
import { newestRead } from "/static/lib/latest.js";
import { el, emptyState, skeleton } from "/static/lib/util.js";
import { blockedSection } from "/static/views/stats/blocked.js";
import { cacheGapSection } from "/static/views/stats/cache-gap.js";
import { chartsSection } from "/static/views/stats/charts-panel.js";
import { compressionSection } from "/static/views/stats/compression.js";
import { costRegressionsSection } from "/static/views/stats/cost-regressions.js";
import { judgeEvalsSection } from "/static/views/stats/judge-evals.js";
import { monthlySection } from "/static/views/stats/monthly.js";
import { recipeSection } from "/static/views/stats/recipe-length.js";
import { tokenPaceChip } from "/static/views/stats/token-pace.js";
import { headlineTiles, outcomesSection, sliceTables } from "/static/views/stats/usage.js";
import { utilsSection } from "/static/views/stats/util-calls.js";
import { wrongTurnsSection } from "/static/views/stats/wrong-turns.js";

/** Every section in page order; one with nothing to show is null. */
async function sections(agg) {
  const kinds = Object.fromEntries(Object.entries(agg.by_routine).map(([slug, d]) => [slug, d.kind]));
  const health = await Promise.all([blockedSection(kinds), wrongTurnsSection(kinds),
                                    costRegressionsSection(), judgeEvalsSection()]);
  return [
    headlineTiles(agg.totals),
    chartsSection(agg.runs),
    recipeSection(agg.recipes),
    monthlySection(agg.monthly, kinds),
    cacheGapSection(agg.cache_gap, kinds),
    utilsSection(agg.utils),
    compressionSection(agg.compression, kinds),
    ...sliceTables(agg),
    outcomesSection(agg.by_state),
    ...health,
    el("div", { class: "stat-foot" },
      `generated ${agg.generated} · source: each run's status.json (no cache)`),
  ];
}

/** The page. Only its newest read paints, and none after its teardown. */
export async function render(view) {
  view.classList.add("dev-view");
  const body = el("div", {});
  const reads = newestRead();

  async function load() {
    const isNewest = reads.begin();
    body.replaceChildren(skeleton());
    let agg;
    try { agg = await api("/api/stats"); }
    catch (err) {
      if (isNewest()) body.replaceChildren(emptyState("✕", "stats unavailable", err.message));
      return;
    }
    if (!isNewest()) return;
    if (!agg.totals.runs) {
      body.replaceChildren(emptyState("◌", "no runs yet", "usage stats appear once routines have run"));
      return;
    }
    const parts = await sections(agg);
    if (isNewest()) body.replaceChildren(...parts.filter(Boolean));
  }

  view.append(
    el("div", { class: "page-head" },
      el("div", {},
        el("div", { class: "kicker dev" }, "development"),
        el("h1", {}, "Stats"),
        el("div", { class: "sub" }, "time, tokens & cost across every routine, conversation & endpoint")),
      el("div", { class: "row" }, tokenPaceChip(),
        el("button", { class: "btn small", onclick: () => load() }, "↻ refresh"))),
    body);
  await load();
  // the charts' tooltip is the page's own node, so it would outlive the view it points into
  return () => { reads.dispose(); hideTip(); };
}
