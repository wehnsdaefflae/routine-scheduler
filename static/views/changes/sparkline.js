// Week-by-week SPARKLINES: one reading of the change timeline per small multiple, the weeks oldest
// left, all multiples on one shared x so a column reads across the strip.
//
// A sparkline shows SHAPE: no axes, the newest reading in the head and each week's value in its
// hover title. A week with no reading is a GAP, never a zero; a value past a fixed domain sits on
// the edge under a caret, its true value in the title. Each is one image to a screen reader
// (`role="img"` with a summary), and its colours are stylesheet classes, so a theme switch needs no
// re-render.

import { plural } from "/static/lib/format.js";
import { el, svgEl } from "/static/lib/util.js";

// viewBox units; FOOT is the release-tick band under the plot, PLOT the plot's lowest y
const W = 160, H = 40, TOP = 4, FOOT = 7;
const PLOT = H - FOOT - 2;
const MOSTLY_REBUILT = 0.5;

const releaseCount = (w) => (w.releases || []).length;
const mostlyRebuilt = (w) => Boolean(w.runs) && w.rebuilt / w.runs > MOSTLY_REBUILT;

function weekTitle(w, value, format) {
  const parts = [`${w.week} (from ${w.start})`, value == null ? "no reading" : format(value),
                 plural(w.runs, "run")];
  if (releaseCount(w)) parts.push(`${plural(releaseCount(w), "release")} first run`);
  if (w.rebuilt) parts.push(w.rebuilt === w.runs ? "all rebuilt" : `${w.rebuilt} rebuilt`);
  return parts.join(" · ");
}

/** The vertical scale for the readings: `{ low, high, y(value) }`. A missing `lo` or `hi` is the
 *  data's own end, and a range narrower than `minSpan` widens away from the fixed one. */
function scaleFor(known, { log, lo, hi, minSpan }) {
  let low = lo ?? (known.length ? Math.min(...known) : 0);
  let high = hi ?? (known.length ? Math.max(...known) : 1);
  if (high - low < minSpan) {
    if (hi != null && lo == null) low = high - minSpan; else high = low + minSpan;
  }
  if (high <= low) high = low + (log ? low : 1) || 1;
  const t = log ? Math.log : (v) => v;
  const y = (v) => {
    const share = (t(Math.min(Math.max(v, low), high)) - t(low)) / (t(high) - t(low));
    return PLOT - share * (PLOT - TOP);
  };
  return { low, high, y };
}

function summaryOf(weeks, values, newest, { label, format }) {
  const known = values.filter((v) => v != null);
  if (!known.length) return `${label}: no reading in ${weeks.length} weeks`;
  const gaps = values.length - known.length;
  return `${label}, ${weeks.length} weeks ${weeks[0].week} to ${weeks.at(-1).week}: newest `
    + `${format(values[newest])} (${weeks[newest].week}), low ${format(Math.min(...known))}, `
    + `high ${format(Math.max(...known))}${gaps ? `, ${plural(gaps, "week")} without a reading` : ""}`;
}

/** Under everything: a shade on each mostly rebuilt week, a tick for its releases, taller for more. */
function weekMarks(weeks, { band, x }) {
  const most = Math.max(1, ...weeks.map(releaseCount));
  return weeks.flatMap((w, i) => {
    const marks = [];
    if (mostlyRebuilt(w)) {
      marks.push(svgEl("rect", { x: band * i, y: 0, width: band, height: H - FOOT,
                                 class: "spark-rebuilt", "data-rebuilt-week": w.week }));
    }
    if (releaseCount(w)) {
      const h = 2 + (FOOT - 2) * Math.sqrt(releaseCount(w) / most);
      marks.push(svgEl("line", { x1: x(i), x2: x(i), y1: H, y2: H - h, class: "spark-rel" }));
    }
    return marks;
  });
}

/** The line, broken at every gap; a reading with no neighbour is a dot (the newest has its own). */
function lineMarks(values, newest, x, y) {
  const marks = [];
  let d = "", segments = 0;
  values.forEach((v, i) => {
    if (v == null) return;
    const joined = i > 0 && values[i - 1] != null;
    if (!joined) segments += 1;
    d += `${joined ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    if (!joined && values[i + 1] == null && i !== newest) {
      marks.push(svgEl("circle", { cx: x(i), cy: y(v), r: 1.6, class: "spark-dot" }));
    }
  });
  if (d) marks.push(svgEl("path", { d, class: "spark-line", "data-segments": segments }));
  return marks;
}

function clampMarks(values, x, { low, high }) {
  return values.flatMap((v, i) => {
    if (v == null || (v <= high && v >= low)) return [];
    const up = v > high, edge = up ? TOP : PLOT, tip = edge + (up ? -3 : 3);
    return [svgEl("path", { d: `M${x(i) - 2.5},${edge} L${x(i)},${tip} L${x(i) + 2.5},${edge} Z`,
                            class: "spark-clamp" })];
  });
}

/** One series as `{ svg, newest }`: the drawing, and its newest reading as text. */
function sparkline(weeks, { key, label, pick, format, log = false, lo = null, hi = null,
                            minSpan = 0, ref = null }) {
  const values = weeks.map((w) => {
    const v = pick(w);
    return v == null || Number.isNaN(v) || (log && v <= 0) ? null : v;
  });
  const newest = values.findLastIndex((v) => v != null);
  const scale = scaleFor(values.filter((v) => v != null), { log, lo, hi, minSpan });
  const { low, high, y } = scale;
  const band = W / weeks.length;
  const x = (i) => band * i + band / 2;

  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "spark", role: "img", "data-spark": key,
                             "aria-label": summaryOf(weeks, values, newest, { label, format }) });
  svg.append(...weekMarks(weeks, { band, x }));
  if (ref != null && ref > low && ref < high) {
    svg.append(svgEl("line", { x1: 0, x2: W, y1: y(ref), y2: y(ref), class: "spark-ref" }));
  }
  svg.append(...lineMarks(values, newest, x, y), ...clampMarks(values, x, scale));
  if (newest >= 0) {
    svg.append(svgEl("circle", { cx: x(newest), cy: y(values[newest]), r: 2.4, class: "spark-now" }));
  }
  // the hover layer last, over the marks it reads out
  svg.append(...weeks.map((w, i) => svgEl("rect",
    { x: band * i, y: 0, width: band, height: H, class: "spark-hit", "data-week": w.week,
      ...(values[i] == null ? { "data-gap": "" } : {}) },
    weekTitle(w, values[i], format))));
  return { svg, newest: newest >= 0 ? format(values[newest]) : "—" };
}

function sparkCell(weeks, spec) {
  const { svg, newest } = sparkline(weeks, spec);
  return el("figure", { class: "spark-cell", "data-series": spec.key },
    el("figcaption", { class: "spark-head", title: spec.title },
      el("span", { class: "spark-label" }, spec.label),
      el("span", { class: "spark-value", title: "the newest week with a reading" }, newest)),
    svg);
}

/** The strip: one small multiple per series over the same weeks, and a one-line key; null without
 *  a week. A series is `{ key, label, title, pick(week), format }` — `pick` answers null for no
 *  reading — and its scale: `lo`/`hi` fix an end of the domain, `minSpan` keeps a near-flat series
 *  from magnifying noise, `log` reads on a log scale, `ref` draws the dashed "usual". */
export function sparkStrip(weeks, series) {
  if (!weeks.length) return null;
  const keyItem = (swatch, text) => el("span", { class: "spark-key-item" },
    el("span", { class: `spark-swatch ${swatch}`, "aria-hidden": "true" }), text);
  return el("div", { class: "spark-strip", "data-weeks": weeks.length },
    el("div", { class: "spark-grid" }, ...series.map((spec) => sparkCell(weeks, spec))),
    el("div", { class: "spark-key faint" },
      el("span", { class: "mono" }, `${weeks[0].week} → ${weeks.at(-1).week}`),
      weeks.some(mostlyRebuilt) ? keyItem("rebuilt", "mostly rebuilt") : null,
      weeks.some(releaseCount) ? keyItem("rel", "releases") : null));
}
