// SVG charts of run records by day, and the colours the console tells routines and series apart by.
//
// The palette is tokens.css's --series-1..6 and --series-other, defined per theme, in a fixed order
// that is never cycled: what is past the sixth series folds into the gray "other". A colour follows
// the ENTITY — a filter that drops series never repaints the survivors — and is handed out as a
// `var()`, so a theme switch needs no re-render.

import { fmtNum, fmtUsd } from "/static/lib/format.js";
import { el, svgEl } from "/static/lib/util.js";

// spelled out, so the token check (tests/console/test_stylesheet_tokens.py) can see every one asked for
const SERIES_COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)",
                       "var(--series-4)", "var(--series-5)", "var(--series-6)"];
const OTHER_COLOR = "var(--series-other)";
const MAX_SERIES = SERIES_COLORS.length;

/** A routine's one colour, everywhere it appears: hashed from its slug, so adding or reordering
 *  routines moves nobody's. */
export function slugColor(slug) {
  let h = 0;
  for (const ch of String(slug)) h = (h * 31 + ch.codePointAt(0)) >>> 0;
  return SERIES_COLORS[h % SERIES_COLORS.length];
}

/** What a chart can count: `of` a run record, printed by `fmt`. */
export const METRICS = {
  runs: { label: "runs", of: () => 1, fmt: (v) => String(Math.round(v)) },
  volume: { label: "context volume", of: (r) => r.tokens_in + r.tokens_out + (r.tokens_cached || 0) + (r.tokens_cache_write || 0), fmt: fmtNum },
  notional: { label: "notional cost", of: (r) => r.notional || 0, fmt: fmtUsd },
  tokens: { label: "tokens", of: (r) => r.tokens_in + r.tokens_out, fmt: fmtNum },
  tokens_in: { label: "tokens in", of: (r) => r.tokens_in, fmt: fmtNum },
  tokens_out: { label: "tokens out", of: (r) => r.tokens_out, fmt: fmtNum },
  tokens_cached: { label: "cache reads", of: (r) => r.tokens_cached || 0, fmt: fmtNum },
  tokens_cache_write: { label: "cache writes", of: (r) => r.tokens_cache_write || 0, fmt: fmtNum },
  cost: { label: "cost", of: (r) => r.cost, fmt: fmtUsd },
  minutes: { label: "compute minutes", of: (r) => r.elapsed_s / 60, fmt: (v) => v.toFixed(v < 10 ? 1 : 0) + "m" },
};
/** What a chart can split by: a field of the run record, or `none`. */
export const GROUPS = {
  none: "total", routine: "by routine", kind: "by kind", model: "by model",
  endpoint: "by endpoint", state: "by outcome",
};
/** The day ranges on offer. */
export const RANGES = [7, 14, 30, 90];

function lastDays(n) {
  const out = [];
  const d = new Date();
  for (let i = n - 1; i >= 0; i--) {
    const t = new Date(d.getTime() - i * 86400_000);
    out.push(t.toISOString().slice(0, 10));
  }
  return out;
}

/** `(key) => colour` for a group dimension, ranked over the WHOLE dataset rather than the range
 *  shown. */
export function colorMap(runs, group) {
  if (group === "none") return () => SERIES_COLORS[0];
  const totals = {};
  for (const r of runs) {
    const k = r[group] || "unknown";
    totals[k] = (totals[k] || 0) + r.tokens_in + r.tokens_out + 1;
  }
  const ranked = Object.keys(totals).sort((a, b) => totals[b] - totals[a]);
  const m = new Map(ranked.slice(0, MAX_SERIES).map((k, i) => [k, SERIES_COLORS[i]]));
  return (key) => (key === "other" ? OTHER_COLOR : m.get(key) || OTHER_COLOR);
}

let tip = null;   // one tooltip for every chart on the page

function showTip(evt, lines) {
  if (!tip) {
    tip = el("div", { class: "chart-tip" });
    document.body.append(tip);
  }
  tip.replaceChildren(...lines.map((l) => el("div", {}, l)));
  tip.hidden = false;
  const pad = 12;
  const w = tip.offsetWidth || 120;
  tip.style.left = Math.min(evt.clientX + pad, window.innerWidth - w - pad) + "px";
  tip.style.top = (evt.clientY + pad) + "px";
}

/** Take the tooltip away; a view that unmounts its charts calls it, for the node is the page's. */
export function hideTip() { if (tip) tip.hidden = true; }

// The plot area, in viewBox units: the chart scales as one picture.
const W = 720, H = 200, L = 46, R = 8, T = 8, B = 22;
const PLOT_W = W - L - R, PLOT_H = H - T - B;
const MAX_X_LABELS = 8;

/** Sum `rows` per day and series: `{ keys, buckets }`, keys by total and at most MAX_SERIES of them
 *  plus "other". */
function bucketed(rows, days, group, of) {
  const totals = {};
  const buckets = new Map(days.map((d) => [d, {}]));
  for (const r of rows) {
    const key = group === "none" ? "total" : (r[group] || "unknown");
    const v = of(r);
    const b = buckets.get(r.day);
    b[key] = (b[key] || 0) + v;
    totals[key] = (totals[key] || 0) + v;
  }
  const ranked = Object.keys(totals).sort((a, b) => totals[b] - totals[a]);
  if (ranked.length <= MAX_SERIES) return { keys: ranked, buckets };
  for (const b of buckets.values()) {
    for (const k of ranked.slice(MAX_SERIES)) {
      if (k in b) { b.other = (b.other || 0) + b[k]; delete b[k]; }
    }
  }
  return { keys: [...ranked.slice(0, MAX_SERIES), "other"], buckets };
}

function text(attrs, value) {
  const node = svgEl("text", attrs);
  node.textContent = value;
  return node;
}

function axes({ days, x, y, xw, yMax, fmt }) {
  const nodes = [];
  for (const f of [0, 0.5, 1]) {
    const gy = y(yMax * f);
    nodes.push(svgEl("line", { x1: L, x2: W - R, y1: gy, y2: gy, class: "chart-grid" }),
      text({ x: L - 6, y: gy + 3, class: "chart-ylabel", "text-anchor": "end" }, fmt(yMax * f)));
  }
  const step = Math.ceil(days.length / MAX_X_LABELS);
  days.forEach((d, i) => {
    if (i % step) return;
    nodes.push(text({ x: x(i) + xw / 2, y: H - 6, class: "chart-xlabel", "text-anchor": "middle" },
      d.slice(5)));
  });
  return nodes;
}

function dayBar(bucket, i, { keys, x, y, xw, rounded, colorOf }) {
  const rects = [];
  let below = 0;
  for (const k of [...keys].reverse()) {            // the biggest series ends on top
    const v = bucket[k] || 0;
    if (v <= 0) continue;
    const top = y(below + v), bottom = y(below);
    rects.push(svgEl("rect", {
      x: x(i) + 1, y: top, width: Math.max(2, xw - 2), height: Math.max(1, bottom - top),
      fill: colorOf(k), stroke: "var(--plate)", "stroke-width": 1,
      ...(below === 0 && rounded ? { rx: 2 } : {}),
    }));
    below += v;
  }
  return rects;
}

function seriesLine(key, { days, buckets, x, y, xw, colorOf }) {
  const points = days.map((d, i) => `${x(i) + xw / 2},${y(buckets.get(d)[key] || 0)}`).join(" ");
  return svgEl("polyline", { points, fill: "none", stroke: colorOf(key), "stroke-width": 2,
                             "stroke-linejoin": "round" });
}

/** The invisible column that raises a day's tooltip from anywhere above or below its mark. */
function hoverColumn(i, { x, xw }, lines) {
  const hit = svgEl("rect", { x: x(i), y: T, width: xw, height: PLOT_H, fill: "transparent" });
  hit.addEventListener("mousemove", (e) => showTip(e, lines()));
  hit.addEventListener("mouseleave", hideTip);
  return hit;
}

/** A chart of `runs` (one record per run, with its `day`) as `spec` asks — `{ metric, group, range,
 *  type }`, stacked bars unless `type` is "line" — coloured by `colorOf` (colorMap). */
export function chartNode(spec, runs, colorOf) {
  const metric = METRICS[spec.metric] || METRICS.volume;
  const days = lastDays(spec.range || 30);
  const inRange = new Set(days);
  const rows = runs.filter((r) => inRange.has(r.day));
  if (!rows.length) {
    return el("div", { class: "faint small", style: "padding:18px 4px" }, "no runs in this range");
  }
  const { keys, buckets } = bucketed(rows, days, spec.group, metric.of);
  const stacked = spec.type !== "line";
  const dayPeak = (d) => {
    const vals = keys.map((k) => buckets.get(d)[k] || 0);
    return stacked ? vals.reduce((a, v) => a + v, 0) : Math.max(0, ...vals);
  };
  const yMax = niceCeil(Math.max(...days.map(dayPeak), 1e-9));
  const xw = PLOT_W / days.length;
  const plot = { days, keys, buckets, colorOf, xw, yMax, fmt: metric.fmt,
                 x: (i) => L + i * xw, y: (v) => T + PLOT_H - (v / yMax) * PLOT_H,
                 rounded: spec.group === "none" };
  const tipLines = (d) => {
    const b = buckets.get(d);
    const present = keys.filter((k) => b[k]);
    const total = present.reduce((a, k) => a + b[k], 0);
    return [d, ...present.map((k) => `${k}: ${metric.fmt(b[k])}`),
            ...(present.length > 1 && stacked ? [`total: ${metric.fmt(total)}`] : [])];
  };

  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart-svg", role: "img" });
  svg.append(...axes(plot));
  if (!stacked) svg.append(...keys.map((k) => seriesLine(k, plot)));
  days.forEach((d, i) => {
    if (stacked) svg.append(...dayBar(buckets.get(d), i, plot));
    svg.append(hoverColumn(i, plot, () => tipLines(d)));
  });

  const node = el("div", {}, svg);
  if (keys.length > 1) {
    node.append(el("div", { class: "chart-legend" },
      ...keys.map((k) => el("span", { class: "chart-key" },
        el("span", { class: "chart-swatch", style: `background:${colorOf(k)}` }), k))));
  }
  return node;
}

/** The first of 1, 2, 2.5, 5, 10 × 10ⁿ that holds `v`: an axis ends on a number one reads. */
function niceCeil(v) {
  const mag = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) {
    if (v <= m * mag) return m * mag;
  }
  return 10 * mag;
}
