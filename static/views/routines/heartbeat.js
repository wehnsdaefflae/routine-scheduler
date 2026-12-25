// The heartbeat strip: a routine's last runs, oldest left, one bar each — coloured by how the run
// ended, as tall as its context volume. A bar opens its run.

import { fmtAbs, fmtDur, fmtNum, fmtUsd } from "/static/lib/format.js";
import { svgEl } from "/static/lib/util.js";

const SLOTS = 15, BAR_W = 7, GAP = 3, H = 24, MIN_H = 5, MAX_H = 20;
const W = SLOTS * (BAR_W + GAP) - GAP;

const LABEL = {
  ok: "ok", partial: "partial — stopped early", failed: "failed", aborted: "aborted",
  active: "still running",
};

/** How a run ended, as a key of LABEL. `state` calls a partial run finished; `outcome` tells. */
function ending(run) {
  if (run.state === "failed" || run.state === "aborted") return run.state;
  if (run.state === "finished") return run.outcome === "partial" ? "partial" : "ok";
  return "active";
}

function runTitle(run) {
  return [fmtAbs(run.ts), LABEL[ending(run)],
    run.turns ? `${run.turns} turns` : "",
    run.volume ? `${fmtNum(run.volume)} vol` : "",
    // an unpriced run shows no price, never $0
    run.notional != null ? `${fmtUsd(run.notional)} notional` : "",
    run.elapsed_s != null ? fmtDur(run.elapsed_s) : ""].filter(Boolean).join(" · ");
}

/** The strip for a routine's `recent_runs`, which come newest first. Missing history is padded, so
 *  every strip has the same width. */
export function heartbeat(runs) {
  const shown = runs.slice(0, SLOTS).reverse();
  const pad = SLOTS - shown.length;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "heartbeat", role: "img",
    "aria-label": "recent run history — newest right, click a bar to open that run" });
  for (let i = 0; i < pad; i++) {
    svg.append(svgEl("rect", { x: i * (BAR_W + GAP), y: H - 2, width: BAR_W, height: 2,
                               rx: 1, class: "hb-empty" }));
  }
  // square root, against the strip's own largest: one huge run must not flatten the rest
  const largest = Math.max(...shown.map((r) => r.volume || 0), 0);
  shown.forEach((run, i) => {
    const x = (pad + i) * (BAR_W + GAP);
    const h = largest ? MIN_H + (MAX_H - MIN_H) * Math.sqrt((run.volume || 0) / largest)
                      : (MIN_H + MAX_H) / 2;
    const link = svgEl("a", { href: `#/run/${run.run_id}`, class: "hb-bar" }, runTitle(run));
    link.append(svgEl("rect", { x, y: 0, width: BAR_W, height: H, fill: "transparent" }),
      svgEl("rect", { x, y: H - h, width: BAR_W, height: h, rx: 1.5, class: `hb-${ending(run)}` }));
    svg.append(link);
  });
  return svg;
}
