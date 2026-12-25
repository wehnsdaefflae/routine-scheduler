// Week strip for the dashboard: one row per scheduled routine, seven day columns starting
// today, every cron fire in view as a duration BAR on a shared timeline. The strip renders at
// TRUE PIXEL SCALE with TWO days filling the visible width and the rest of the week reachable
// by horizontal scroll (the scroll position survives live re-renders); row names live in a
// fixed column LEFT of the scroll area, so they never overlap the timeline and stay put while
// it scrolls. A bar starts at its fire time; its width is the routine's average runtime drawn
// true to scale against a day's width, with a small minimum so a short run still shows and the
// exact value (with its N-run provenance) in the hover tooltip. There is no legend BLOCK: a
// bar's color is the routine's stable identity color (charts.slugColor), and the key is the
// stripe (or, on a lane row, the stripes in fire order) that opens each row's name — the same
// swatch the routine's table row and card carry, put where the colour it explains is.
// Times are in the browser's timezone; fires already behind us render dimmed; a live cursor
// marks now. Rows follow the dashboard's own filters, ordered by next upcoming fire.
//
// Lanes (rsched/fleet/lanes.py) are the only grouping this strip draws: a lane decides WHEN its
// members fire and in what ORDER — nothing else; what they may do and which stores they share
// is each routine's own config, invisible here. An UNSCHEDULED lane merges its members'
// own fires onto one shared row (F271). A SCHEDULED lane (one with a cron, D71) goes further —
// its members' own crons are daemon-suppressed (the server sends them no fires, R313), so the
// row draws the LANE's fires: at each one the visible members chain END-TO-END in fire order,
// once each, every segment sized by that member's average runtime. Segment starts after the
// first are estimates (a member starts when its predecessor finishes) and are marked ~ in the
// tooltip.
//
// Two senses of "lane" meet in this file. The GEOMETRY one is this component's own — a strip
// row, `.wg-row` / `.wg-lane-label` — and it names every row, whether or not a routine lane
// stands behind it; the other is the routine lane above. The class names carry the geometry
// sense alone, so a row's LABEL TEXT (a routine lane's is prefixed ⛓) is what tells the two
// apart, here and in the tests.
//
// Construction takes optional drag HANDLERS (see week-grid-drag.js): with them, bars become
// draggable — onto a sibling bar to reorder the lane, onto another lane's row to join it,
// onto the remove strip to leave the lane, or along their own row to reschedule. Every one of
// those is a TIMING change and nothing else: moving a member between lanes leaves its config,
// its stores and its permissions alone — those are its own.

import { fmtDur } from "/static/lib/format.js";
import { el, svgEl } from "/static/lib/util.js";
import { slugColor } from "/static/components/ui/charts.js";
import { weekDrag } from "/static/views/routines/week-grid-drag.js";

const DAY_MS = 86_400_000, DAY_SECONDS = 86_400;
const DAYS = 7, HEAD_H = 22, ROW_H = 22, PAD_B = 8;
// The zoom: how many day columns share the visible strip width — the other days scroll.
// A day is never narrower than MIN_DAY_W (a collapsed/unmeasured panel falls back to it).
const VISIBLE_DAYS = 2, MIN_DAY_W = 160;
// The name column's width. ONE definition, and it is the stylesheet's: `--wg-names-w` on
// `.weekgrid` (views.css), read here so the SVG is laid out beside exactly the column the page
// draws. It used to be a constant here with a comment asking the next person to keep the two
// equal, which is the shape that drifts — and widening the column is what stopped four of the
// fleet's eleven lane names truncating to their shared prefix.
const NAMES_W_FALLBACK = 120;
const namesWidth = (node) =>
  parseFloat(getComputedStyle(node).getPropertyValue("--wg-names-w")) || NAMES_W_FALLBACK;
// A fire's bar width = its average runtime as a fraction of a day × the day width (true to
// scale), floored at MIN_BAR_W so a short run is still a visible mark.
const BAR_H = 8, MIN_BAR_W = 2;

// The row's KEY. A bar's colour is its routine's identity (slugColor) and not an outcome, but
// the only thing saying so was the swatch on that routine's table row — which a lane row does
// not carry and which 31 of the fleet's 35 routines never showed, because the lane rows below
// the strip are collapsed by default. So the mapping rides the strip's own name column: one
// stripe per member, in fire order, exactly the order the chain draws them in. No legend block,
// and nothing about the lane-collapse decision changes.
function rowKey(row) {
  return el("span", { class: "wg-key" }, ...row.members.map((m) =>
    el("span", { class: "id-swatch", style: `background:${slugColor(m.c.slug)}`,
      title: `${m.c.name || m.c.slug} — its colour on this strip` })));
}

const fmtDay = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric" });
const fmtAt = new Intl.DateTimeFormat(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" });

const s = svgEl;   // this file builds an SVG node on nearly every line; one letter earns its keep

function text(x, y, str, cls, anchor = "start") {
  const n = s("text", { x, y, class: cls, "text-anchor": anchor });
  n.textContent = str;
  return n;
}

// A 5-run MOVING AVERAGE of wall-clock runtime (F210): mean elapsed_s over the routine's most
// recent runs that recorded a real elapsed_s, capped to MOVING_AVG_RUNS — so the bar tracks
// RECENT runtime and isn't dragged by stale runs still in the heartbeat window. recent_runs is
// NEWEST-FIRST (routines/cards: info.runs[:HEARTBEAT_RUNS_N]), so the most recent are the HEAD.
// null when none recorded a real elapsed_s — the bar is then a nub.
const MOVING_AVG_RUNS = 5;
function avgRuntime(card) {
  const durs = (card.recent_runs || [])
    .map((r) => r.elapsed_s)
    .filter((v) => typeof v === "number" && v >= 0)
    .slice(0, MOVING_AVG_RUNS);
  if (!durs.length) return null;
  return { secs: durs.reduce((a, b) => a + b, 0) / durs.length, n: durs.length };
}

// How often the live "now" cursor (and the past/future bar dimming) re-positions itself between
// data refreshes, so the green line tracks real time on an idle dashboard (F230). Cheap: it
// re-runs the last update() with the SAME data — only Date.now() moves. The interval self-clears
// once the grid leaves the DOM (the transcript.js live-poll pattern), so it never leaks.
const NOW_REFRESH_MS = 30_000;

export function weekGrid(dragHandlers = null) {
  const node = el("div", { class: "weekgrid" });
  let lastArgs = null;
  let lastMeasuredW = 0;
  let held = false;   // an update arrived mid-gesture and has not been drawn yet
  const drag = dragHandlers
    ? weekDrag(node, dragHandlers, () => { if (held) update(...lastArgs); })
    : null;

  // cards: the dashboard's currently visible routines; firesBySlug: Map slug → [ms, …] of
  // recurring cron fires; oneShotsBySlug: Map slug → [ms, …] of armed one-shot fires (rendered
  // as distinct hollow bars); lanes: the ordered lane records (id, name, members, schedule_desc,
  // cron, paused, fires — the LANE's cron fires, D71).
  function update(cards, firesBySlug, oneShotsBySlug = new Map(), lanes = []) {
    lastArgs = [cards, firesBySlug, oneShotsBySlug, lanes];
    // A refresh mid-gesture would tear the pressed bar, and the row it was grabbed from, out
    // from under the pointer — hold it until the gesture settles (a drop's own reload then
    // redraws from fresh truth as well).
    held = !!drag?.active();
    if (held) return;
    // Pixel-true geometry: two day columns fill the strip beside the name column; the SVG is
    // laid out at the full seven-day width inside the scroll container.
    lastMeasuredW = node.clientWidth;
    const DAY_W = Math.max(MIN_DAY_W,
                           (lastMeasuredW - namesWidth(node)) / VISIBLE_DAYS);
    const W = DAYS * DAY_W;
    const MIN_STEP_S = (MIN_BAR_W / DAY_W) * DAY_SECONDS;
    const start = new Date();
    start.setHours(0, 0, 0, 0);
    const t0 = start.getTime(), span = DAYS * DAY_MS;
    const now = Date.now();
    const inWin = (t) => t >= t0 && t < t0 + span;
    // One MEMBER record per routine in view. A scheduled-lane member has no own fires (the
    // server withholds its suppressed cron) but must still resolve here — its row draws it.
    const members = cards
      .map((c) => ({ c,
        fires: (firesBySlug.get(c.slug) || []).filter(inWin),
        oneShots: (oneShotsBySlug.get(c.slug) || []).filter(inWin) }));
    const bySlug = new Map(members.map((m) => [m.c.slug, m]));

    // Rows. A routine belongs to at most one lane — the daemon enforces that, so the first
    // lane that lists it is also the only one (F271); a routine in no lane gets its own
    // single-member row. A scheduled lane's row shows when the LANE fires this week (or a
    // member has a one-shot); an unscheduled lane's row shows when a member's own cron or
    // one-shot lands in view.
    const placed = new Set();
    const rows = [];
    for (const l of lanes) {
      const scheduled = !!l.cron;
      const rowMembers = (l.members || [])
        .map((slug) => bySlug.get(slug))
        .filter((m) => m && !placed.has(m.c.slug)
                         && (scheduled || m.fires.length || m.oneShots.length));
      const laneFires = scheduled ? (l.fires || []).filter(inWin) : [];
      if (!rowMembers.length) continue;
      if (!laneFires.length && !rowMembers.some((m) => m.fires.length || m.oneShots.length))
        continue;
      for (const m of rowMembers) placed.add(m.c.slug);
      rows.push({ lane: l, members: rowMembers, laneFires });
    }
    for (const m of members) {
      if (placed.has(m.c.slug) || (!m.fires.length && !m.oneShots.length)) continue;
      placed.add(m.c.slug);
      rows.push({ lane: null, members: [m], laneFires: [] });
    }
    const nextOf = (ts) => ts.find((t) => t >= now) ?? Infinity;
    const rowUpcoming = (row) => Math.min(nextOf(row.laneFires),
      ...row.members.map((m) => Math.min(nextOf(m.fires), nextOf(m.oneShots))));
    rows.sort((a, b) => rowUpcoming(a) - rowUpcoming(b));
    const prevScroll = node.querySelector(".wg-scroll")?.scrollLeft || 0;
    node.replaceChildren();
    if (!rows.length) {
      node.append(el("div", { class: "faint small", style: "padding:4px 2px" },
        "nothing scheduled among the routines in view"));
      return;
    }
    const H = HEAD_H + rows.length * ROW_H + PAD_B;
    const svg = s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: "wg",
                           role: "img",
                           "aria-label": "scheduled fire times over the coming week" });
    const x = (t) => ((t - t0) / span) * W;

    for (let d = 0; d < DAYS; d++) {
      const dx = d * DAY_W;
      if (d === 0) svg.append(s("rect", { x: dx, y: HEAD_H, width: DAY_W, height: H - HEAD_H - PAD_B, class: "wg-today" }));
      svg.append(s("line", { x1: dx, y1: HEAD_H, x2: dx, y2: H - PAD_B, class: "wg-grid" }));
      svg.append(text(dx + 6, 14, d === 0 ? "TODAY" : fmtDay.format(new Date(t0 + d * DAY_MS)).toUpperCase(), "wg-day"));
    }
    svg.append(s("line", { x1: W - 0.5, y1: HEAD_H, x2: W - 0.5, y2: H - PAD_B, class: "wg-grid" }));

    // Bar width to scale against a day's width, floored; clamped so it never runs off the strip.
    const barWidth = (secs, xt) => Math.min(Math.max(MIN_BAR_W, (secs / DAY_SECONDS) * DAY_W), W - xt);
    // The tooltip's runtime note: the average AND its provenance (F210's 5-run moving window)
    // — with the legend gone, the bar itself carries what its hover title used to.
    const runNoteOf = (avg) => avg
      ? ` · runs ~${fmtDur(avg.secs)} over ${avg.n} run${avg.n > 1 ? "s" : ""}`
      : " · never run";
    const rowsMeta = [];   // per-row geometry for the drag controller
    const hits = [];       // per-bar geometry: what a pointer can pick up
    // The name column: one entry per row, row-aligned with the strip (HEAD_H spacer, then
    // ROW_H per row) — outside the scroll area, so names never overlap bars or scroll away.
    const names = el("div", { class: "wg-names" }, el("div", { class: "wg-names-head" }));
    rows.forEach((row, i) => {
      const y = HEAD_H + i * ROW_H, cy = y + ROW_H / 2;
      const g = s("g", { class: "wg-row" });
      const rowbg = s("rect", { x: 0, y, width: W, height: ROW_H, class: "wg-rowbg" });
      g.append(rowbg);
      rowsMeta.push({ row, y, rowbg });
      const chained = row.lane != null;
      const laneNote = chained ? ` · lane ${row.lane.name}` : "";
      names.append(chained
        ? el("span", { class: "wg-lane-label chained",
            title: row.lane.schedule_desc || row.lane.name },
            rowKey(row), el("span", { class: "wg-name" }, `⛓ ${row.lane.name}`))
        : el("a", { class: "wg-lane-label", href: `#/routine/${row.members[0].c.slug}` },
            rowKey(row), el("span", { class: "wg-name" },
              row.members[0].c.name || row.members[0].c.slug)));
      // Every member's OWN bars (individual cron fires — none on scheduled-lane rows — plus
      // one-shots as hollow bars, not draggable: re-arming is the Schedule-once card's job).
      for (const m of row.members) {
        const color = slugColor(m.c.slug);
        const name = m.c.name || m.c.slug;
        const avg = avgRuntime(m.c);
        const runNote = runNoteOf(avg);
        const a = s("a", { href: `#/routine/${m.c.slug}` });   // a bar opens its routine
        for (const t of m.fires) {
          const r = s("rect", { x: x(t), y: cy - BAR_H / 2, width: barWidth(avg?.secs ?? 0, x(t)), height: BAR_H,
            rx: BAR_H / 2, fill: color, class: t < now ? "wg-bar past" : "wg-bar" },
            `${name}${laneNote} · ${fmtAt.format(new Date(t))}${runNote}`);
          a.append(r);
          hits.push({ rect: r, rowIdx: i, slug: m.c.slug, name, kind: "fire", start: t });
        }
        for (const t of m.oneShots)
          a.append(s("rect", { x: x(t), y: cy - BAR_H / 2, width: barWidth(avg?.secs ?? 0, x(t)), height: BAR_H,
            rx: BAR_H / 2, fill: "none", stroke: color, "stroke-width": 1.4,
            class: t < now ? "wg-bar one-shot past" : "wg-bar one-shot" },
            `${name}${laneNote} · one-shot · ${fmtAt.format(new Date(t))}${runNote}`));
        g.append(a);
      }
      // The chain (D71): at each LANE fire the visible members run back-to-back, once each,
      // in the lane's fire order.
      if (row.laneFires.length) {
        for (const t of row.laneFires) {
          let cur = t;
          row.members.forEach((m, si) => {
            const xt = x(cur);
            if (xt >= W) return;   // this chain's tail runs off the strip
            const avg = avgRuntime(m.c);
            const name = m.c.name || m.c.slug;
            const runNote = runNoteOf(avg);
            const at = (si ? "~" : "") + fmtAt.format(new Date(cur));
            const a = s("a", { href: `#/routine/${m.c.slug}` });
            const r = s("rect", { x: xt, y: cy - BAR_H / 2, width: barWidth(avg?.secs ?? 0, xt),
              height: BAR_H, rx: BAR_H / 2, fill: slugColor(m.c.slug),
              class: cur < now ? "wg-bar past" : "wg-bar" },
              `${name} · lane ${row.lane.name} · ${at}${runNote}`);
            a.append(r);
            g.append(a);
            hits.push({ rect: r, rowIdx: i, slug: m.c.slug, name, kind: "seg",
                        start: cur, fireT: t });
            cur += Math.max(avg?.secs ?? 0, MIN_STEP_S) * 1000;
          });
        }
      }
      svg.append(g);
    });

    if (now >= t0 && now < t0 + span)
      svg.append(s("line", { x1: x(now), y1: HEAD_H - 4, x2: x(now), y2: H - PAD_B, class: "wg-now" }, "now"));

    const scroll = el("div", { class: "wg-scroll" });
    scroll.append(svg);
    node.append(el("div", { class: "wg-wrap" }, names, scroll));
    scroll.scrollLeft = prevScroll;   // a live re-render must not yank the strip back to today
    drag?.setLayout({ svg, rows: rowsMeta, hits, t0, span, W, headH: HEAD_H, rowH: ROW_H });
  }

  // Advance the live "now" cursor between data refreshes; self-clears when the grid unmounts.
  const tick = setInterval(() => {
    if (!document.body.contains(node)) {
      clearInterval(tick);
      ro.disconnect();
      return;
    }
    if (lastArgs) update(...lastArgs);
  }, NOW_REFRESH_MS);
  // Re-fit the day width when the panel's width actually changes (open/close, viewport
  // resize) — the pixel-true strip cannot rely on SVG's own scaling any more. Mid-gesture the
  // re-fit is held like any other update and drawn when the gesture settles.
  const ro = new ResizeObserver(() => {
    if (!lastArgs) return;
    if (Math.abs(node.clientWidth - lastMeasuredW) < 2) return;
    update(...lastArgs);
  });
  ro.observe(node);

  return { node, update };
}
