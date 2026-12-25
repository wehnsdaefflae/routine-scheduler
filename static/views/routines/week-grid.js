// The week strip: seven days from today on one timeline, a row per scheduled routine or lane
// (week-rows.js), every fire a bar as wide as the routine's recent runs take. Drawn to scale at two
// days per visible width; the rest of the week scrolls, the names beside it do not. Times are the
// browser's.
//
// A bar's colour is its routine's identity, not an outcome; the stripes that open each row's name, in
// fire order, are the key to it. Bars can be dragged (week-grid-drag.js).

import { slugColor } from "/static/components/ui/charts.js";
import { fmtDur, fmtWeekdayTime, plural } from "/static/lib/format.js";
import { el, svgEl } from "/static/lib/util.js";
import { nameOf } from "/static/views/routines/fleet.js";
import { weekDrag } from "/static/views/routines/week-grid-drag.js";
import { averageRuntime, weekRows } from "/static/views/routines/week-rows.js";

const DAY_MS = 86_400_000, DAY_S = 86_400;
const DAYS = 7, VISIBLE_DAYS = 2, MIN_DAY_W = 160;   // the least width serves a folded panel
const HEAD_H = 22, ROW_H = 22, FOOT_H = 8, BAR_H = 8, MIN_BAR_W = 2;
const NOW_EVERY_MS = 30_000;

// The name column's width is the stylesheet's (`--wg-names-w`), so the strip begins where it ends.
const NAMES_W_FALLBACK = 120;
const namesWidth = (node) =>
  parseFloat(getComputedStyle(node).getPropertyValue("--wg-names-w")) || NAMES_W_FALLBACK;

const DAY_LABEL = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric" });

/** The strip's geometry for a node `width` wide: seven days from this midnight. */
function weekScale(width) {
  const midnight = new Date();
  midnight.setHours(0, 0, 0, 0);
  const from = midnight.getTime(), span = DAYS * DAY_MS;
  const dayW = Math.max(MIN_DAY_W, width / VISIBLE_DAYS);
  const W = DAYS * dayW;
  const x = (t) => ((t - from) / span) * W;
  return { from, to: from + span, span, now: Date.now(), dayW, W, x,
    // true to scale, but never too thin to see nor past the strip's end
    barW: (secs, at) => Math.min(Math.max(MIN_BAR_W, (secs / DAY_S) * dayW), W - x(at)),
    minBarMs: (MIN_BAR_W / dayW) * DAY_MS };
}

function drawDays(svg, scale, bottom) {
  const line = (at) => svgEl("line", { x1: at, y1: HEAD_H, x2: at, y2: bottom, class: "wg-grid" });
  svg.append(svgEl("rect", { x: 0, y: HEAD_H, width: scale.dayW, height: bottom - HEAD_H,
                             class: "wg-today" }));
  for (let d = 0; d < DAYS; d++) {
    const label = svgEl("text", { x: d * scale.dayW + 6, y: 14, class: "wg-day", "text-anchor": "start" });
    label.textContent = d === 0 ? "TODAY"
      : DAY_LABEL.format(new Date(scale.from + d * DAY_MS)).toUpperCase();
    svg.append(line(d * scale.dayW), label);
  }
  svg.append(line(scale.W - 0.5));
}

/** A row's name, opened by its key: one stripe of colour per member. */
function rowName({ lane, members }) {
  const key = el("span", { class: "wg-key" }, members.map(({ routine }) =>
    el("span", { class: "id-swatch", style: `background:${slugColor(routine.slug)}`,
                 title: `${nameOf(routine)} — its colour on this strip` })));
  const name = (text) => el("span", { class: "wg-name" }, text);
  if (lane) {
    return el("span", { class: "wg-lane-label chained", title: lane.schedule_desc || lane.name },
      key, name(`⛓ ${lane.name}`));
  }
  const { routine } = members[0];
  return el("a", { class: "wg-lane-label", href: `#/routine/${routine.slug}` },
    key, name(nameOf(routine)));
}

/** The bars of a row: each member's own fires and one-shots, then the lane's chains. */
function rowBars({ lane, members, laneFires }, minBarMs) {
  const bars = [];
  const laneNote = lane ? ` · lane ${lane.name}` : "";
  const runtimes = members.map(({ routine }) => {
    const avg = averageRuntime(routine);
    return { secs: avg?.secs ?? 0,
             note: avg ? ` · runs ~${fmtDur(avg.secs)} over ${plural(avg.n, "run")}` : " · never run" };
  });
  members.forEach(({ routine, fires, oneShots }, i) => {
    const { secs, note } = runtimes[i];
    const title = (what, t) => `${nameOf(routine)}${laneNote}${what} · ${fmtWeekdayTime(t)}${note}`;
    bars.push(...fires.map((t) => ({ routine, secs, start: t, title: title("", t) })),
      ...oneShots.map((t) => ({ routine, secs, start: t, oneShot: true, title: title(" · one-shot", t) })));
  });
  // At each fire of the lane its members run back to back. Every start after the first is an estimate,
  // since a member starts when the one before it ends: its time is marked ~.
  for (const fire of laneFires) {
    let start = fire;
    members.forEach(({ routine }, i) => {
      const { secs, note } = runtimes[i];
      bars.push({ routine, secs, start, laneFire: fire,
        title: `${nameOf(routine)}${laneNote} · ${i ? "~" : ""}${fmtWeekdayTime(start)}${note}` });
      start += Math.max(secs * 1000, minBarMs);
    });
  }
  return bars;
}

function drawBar(bar, scale, middle) {
  const color = slugColor(bar.routine.slug);
  const cls = ["wg-bar", bar.oneShot ? "one-shot" : "", bar.start < scale.now ? "past" : ""]
    .filter(Boolean).join(" ");
  return svgEl("rect", { x: scale.x(bar.start), y: middle - BAR_H / 2,
    width: scale.barW(bar.secs, bar.start), height: BAR_H, rx: BAR_H / 2, class: cls,
    ...(bar.oneShot ? { fill: "none", stroke: color, "stroke-width": 1.4 } : { fill: color }) },
  bar.title);
}

/** Draw `rows`; returns `{ svg, names, layout }`, where `layout` is what a drag needs to know. */
function drawStrip(rows, scale) {
  const bottom = HEAD_H + rows.length * ROW_H;
  const height = bottom + FOOT_H;
  const svg = svgEl("svg", { width: scale.W, height, viewBox: `0 0 ${scale.W} ${height}`, class: "wg",
    role: "img", "aria-label": "scheduled fire times over the coming week" });
  drawDays(svg, scale, bottom);
  const placed = [], hits = [];
  rows.forEach((row, i) => {
    const y = HEAD_H + i * ROW_H;
    const rowbg = svgEl("rect", { x: 0, y, width: scale.W, height: ROW_H, class: "wg-rowbg" });
    const group = svgEl("g", { class: "wg-row" });
    group.append(rowbg);
    placed.push({ row, y, rowbg });
    for (const bar of rowBars(row, scale.minBarMs)) {
      if (bar.start >= scale.to) continue;   // the tail of a chain that runs off the strip
      const rect = drawBar(bar, scale, y + ROW_H / 2);
      const link = svgEl("a", { href: `#/routine/${bar.routine.slug}` });
      link.append(rect);
      group.append(link);
      // a one-shot is re-armed on the routine's page, not dragged
      if (!bar.oneShot) {
        hits.push({ rect, rowIdx: i, slug: bar.routine.slug, name: nameOf(bar.routine),
                    start: bar.laneFire ?? bar.start });
      }
    }
    svg.append(group);
  });
  const nowX = scale.x(scale.now);
  svg.append(svgEl("line", { x1: nowX, y1: HEAD_H - 4, x2: nowX, y2: bottom, class: "wg-now" }, "now"));
  return { svg,
    names: el("div", { class: "wg-names" }, el("div", { class: "wg-names-head" }), rows.map(rowName)),
    layout: { svg, rows: placed, hits, span: scale.span, W: scale.W, headH: HEAD_H, rowH: ROW_H } };
}

/** The strip: `{ node, update(routines, fleet) }`, with week-grid-drag.js's `handlers`. It keeps its
 *  "now" line and its fit to the panel's width current by itself, until its node leaves the page. */
export function weekGrid(handlers) {
  const node = el("div", { class: "weekgrid" });
  let shown = null;        // the arguments of the last update
  let measuredW = 0;
  let held = false;        // an update came during a gesture and is not drawn yet
  const drag = weekDrag(node, handlers, () => { if (held) draw(); });

  function draw() {
    // A redraw would take the pressed bar, and the row it came from, from under the pointer.
    held = drag.active();
    if (held || !shown) return;
    measuredW = node.clientWidth;
    const scale = weekScale(measuredW - namesWidth(node));
    const rows = weekRows(shown.routines, shown.fleet, scale);
    const scrolled = node.querySelector(".wg-scroll")?.scrollLeft || 0;
    if (!rows.length) {
      node.replaceChildren(el("div", { class: "faint small", style: "padding:4px 2px" },
        "nothing scheduled among the routines in view"));
      return;
    }
    const { svg, names, layout } = drawStrip(rows, scale);
    const scroll = el("div", { class: "wg-scroll" }, svg);
    node.replaceChildren(el("div", { class: "wg-wrap" }, names, scroll));
    scroll.scrollLeft = scrolled;
    drag.setLayout(layout);
  }

  const resized = new ResizeObserver(() => {
    if (Math.abs(node.clientWidth - measuredW) >= 2) draw();
  });
  resized.observe(node);
  const clock = setInterval(() => {
    if (node.isConnected) { draw(); return; }
    clearInterval(clock);
    resized.disconnect();
  }, NOW_EVERY_MS);

  return { node, update(routines, fleet) { shown = { routines, fleet }; draw(); } };
}
