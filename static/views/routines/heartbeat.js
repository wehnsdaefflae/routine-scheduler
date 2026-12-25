// Heartbeat strip — one routine's last runs as a compact SVG bar row (the symmetric PAST
// view to the week grid's future fires): oldest left, newest at the RIGHT edge, one bar
// per run. Color = outcome bucket (ok green / partial amber / failed red / aborted grey /
// still-active teal — partial comes from status.json `outcome`, since `state` folds it
// into finished); bar height tracks the run's context volume (fresh, output and cache tokens), sqrt-scaled against the
// strip's own max so one huge run doesn't flatline the rest. Hover shows
// ts · outcome · turns · volume · notional $ · duration; click opens that run. Missing history
// pads with faint stubs so every strip spans the same width across cards.

import { fmtAbs, fmtDur, fmtNum, fmtUsd } from "/static/lib/format.js";
import { svgEl } from "/static/lib/util.js";

const SLOTS = 15, BAR_W = 7, GAP = 3, H = 24, MIN_H = 5, MAX_H = 20;
const W = SLOTS * (BAR_W + GAP) - GAP;

const s = svgEl;   // this file builds an SVG node on nearly every line; one letter earns its keep

function bucket(run) {
  if (run.state === "failed") return "failed";
  if (run.state === "aborted") return "aborted";
  if (run.state === "finished") return run.outcome === "partial" ? "partial" : "ok";
  return "active";   // WORKING states + waiting_user/paused — the in-flight slot
}

const LABEL = {
  ok: "ok", partial: "partial — stopped early", failed: "failed", aborted: "aborted",
  active: "still running",
};

// runs: the card's recent_runs (newest first, ≤15) — see routines/cards HEARTBEAT_RUNS_N.
export function heartbeat(runs) {
  const shown = (runs || []).slice(0, SLOTS).reverse();   // render oldest → newest
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "heartbeat", role: "img",
                         "aria-label": "recent run history — newest right, click a bar to open that run" });
  const maxVol = Math.max(...shown.map((r) => r.volume || 0), 0);
  const pad = SLOTS - shown.length;
  for (let i = 0; i < pad; i++)
    svg.append(s("rect", { x: i * (BAR_W + GAP), y: H - 2, width: BAR_W, height: 2,
                           rx: 1, class: "hb-empty" }));
  shown.forEach((r, j) => {
    const x = (pad + j) * (BAR_W + GAP);
    const h = maxVol > 0 ? MIN_H + (MAX_H - MIN_H) * Math.sqrt((r.volume || 0) / maxVol)
                         : (MIN_H + MAX_H) / 2;
    const b = bucket(r);
    const parts = [fmtAbs(r.ts), LABEL[b]];
    if (r.turns) parts.push(`${r.turns} turns`);
    if (r.volume) parts.push(`${fmtNum(r.volume)} vol`);
    // the list-price figure (endpoints/catalog/prices.py); an unpriced run shows none, never $0
    if (r.notional != null) parts.push(`${fmtUsd(r.notional)} notional`);
    if (r.elapsed_s != null) parts.push(fmtDur(r.elapsed_s));
    const a = s("a", { href: `#/run/${r.run_id}`, class: "hb-bar" }, parts.join(" · "));
    a.append(s("rect", { x, y: 0, width: BAR_W, height: H, fill: "transparent" }));
    a.append(s("rect", { x, y: H - h, width: BAR_W, height: h, rx: 1.5, class: `hb-${b}` }));
    svg.append(a);
  });
  return svg;
}
