// One routine's DEVELOPMENT view (#/changes/<slug>): what changed in it and whether its runs got
// better. Outcome leads, because every reading below it is about process; then what a run costs,
// the routine's own weeks, its measured changes, how each model served it, and its Recipe health.
// "≈" marks a reading drawn on runs rebuilt from history.
//
// The production page (#/routine/<slug>) carries one line pointing here and nothing else of it. The
// view re-reads on this routine's finished run only; whatever the reader opened stays open across it.

import { api } from "/static/data/api.js";
import { changesTable } from "/static/views/changes/changes-table.js";
import { mountCost } from "/static/views/changes/cost-panel.js";
import { none } from "/static/views/changes/folds.js";
import { modelFit } from "/static/views/changes/model-fit.js";
import { mountOutcome } from "/static/views/changes/outcome-panel.js";
import { mountHealth } from "/static/views/changes/routine-health.js";
import { onRunFinished } from "/static/views/changes/run-finished.js";
import { sparkStrip } from "/static/views/changes/sparkline.js";
import { ROUTINE_SERIES } from "/static/views/changes/week-series.js";
import { newestRead } from "/static/lib/latest.js";
import { el, emptyState, skeleton } from "/static/lib/util.js";

function pageHead(slug) {
  return el("div", { class: "page-head" },
    el("div", {},
      el("div", { class: "kicker dev" }, "development"),
      el("h1", { class: "mono" }, slug),
      el("div", { class: "sub" }, "What changed in this routine and whether its runs got better. ",
        el("a", { href: `#/routine/${encodeURIComponent(slug)}` }, "The routine itself →"))));
}

/** The view of `slug`; `query.rem` names the reminder a link asked to land on. */
export async function render(view, slug, query = {}) {
  view.classList.add("dev-view");
  const outcomeBox = el("div", { class: "outcome-panel" });
  const costBox = el("div", { class: "cost-panel" }, skeleton(["50%", "80%"]));
  const weeksHead = el("h2", { id: "sec-weeks", hidden: true }, "Weeks");
  const weeksBox = el("div", {});
  const changesHead = el("h2", { id: "sec-changes" }, "Changes");
  const changesBox = el("div", {}, skeleton(["100%", "100%", "70%"]));
  const fitBox = el("div", {}, skeleton(["100%", "60%"]));
  const healthBox = el("div", {}, skeleton(["60%", "90%"]));
  view.append(pageHead(slug),
    el("h2", { id: "sec-outcome" }, "Outcome"), outcomeBox,
    el("h2", { id: "sec-cost" }, "Per-run cost"), costBox,
    weeksHead, weeksBox, changesHead, changesBox,
    el("h2", { id: "sec-model-fit" }, "Model fit"), fitBox,
    el("h2", { id: "sec-recipe-health" }, "Recipe health"), healthBox);
  const panels = [mountHealth(healthBox, slug, { land: query.rem }),
                  mountOutcome(outcomeBox, slug), mountCost(costBox, slug)];

  const opened = new Set();   // the rows, groups and folds a reader opened
  const reads = newestRead();
  async function load() {
    const isNewest = reads.begin();
    let data;
    try { data = await api(`/api/changes/${encodeURIComponent(slug)}`); }
    catch (err) {
      if (isNewest()) {
        changesBox.replaceChildren(emptyState("✕", `Couldn't load ${slug}'s changes`, err.message));
        fitBox.replaceChildren();
      }
      return;
    }
    if (!isNewest()) return;
    const changes = data.changes || [];
    const strip = sparkStrip(data.timeline || [], ROUTINE_SERIES);
    weeksHead.hidden = !strip;
    weeksBox.replaceChildren(...(strip ? [strip] : []));
    changesHead.textContent = changes.length ? `Changes · ${changes.length}` : "Changes";
    changesBox.replaceChildren(changes.length ? changesTable(changes, opened)
      : none("no measured change yet — one is found once runs on both sides of it carry a fingerprint"));
    fitBox.replaceChildren(modelFit(data.model_fit || []));
  }

  await load();
  const stop = onRunFinished(() => {
    load().catch(() => {});
    for (const p of panels) p.reload();
  }, { slug });
  return () => { stop(); reads.dispose(); for (const p of panels) p.dispose(); };
}
