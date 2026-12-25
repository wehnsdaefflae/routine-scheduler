// The watch ribbon: one band of the last 24 hours and the next 6 at the head of the Routines page —
// every run, marked by how it ended, and every fire to come, hollow. A glance, not a tool: changing
// when something fires is the week strip's.

import { slugColor } from "/static/components/ui/charts.js";
import { api } from "/static/data/api.js";
import { fmtAbs, plural, toDate } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { WORKING } from "/static/lib/states.js";
import { el, storage, svgEl } from "/static/lib/util.js";

const HOUR_MS = 3_600_000;
const BACK_H = 24, AHEAD_H = 6, RULE_H = 6;
const H = 26, BAND_Y = 7, BAND_H = 9, MIN_W = 3, MIN_TRACK_W = 240;
const COLLAPSED_KEY = "rsched_ribbon_collapsed";
const RUNS_MIN_MS = 20_000;       // the least time between two run reads the bus asks for
const WEEK_EVERY_MS = 120_000;

// The only bus events that move a run on the band.
const RUN_EVENTS = new Set(["run_started", "run_state", "run_finished", "reconnect"]);

const isLive = (state) => WORKING.has(state) || state === "waiting_user";
function ending(state) {
  if (isLive(state)) return "live";
  if (state === "ok" || state === "finished") return "ok";
  return state === "failed" ? "failed" : "partial";
}

/** The runs in view, each with its start and end cut to the band. */
function runSpans(runs, { from, now, to }) {
  return runs.flatMap((run) => {
    const start = toDate(run.ts || run.started)?.getTime();
    if (start == null) return [];
    const end = isLive(run.state) ? now
      : Math.min(to, start + Math.max(60, run.elapsed_s || 60) * 1000);
    return end < from ? [] : [{ run, slug: run.routine || run.slug || "", kind: ending(run.state),
                                start: Math.max(from, start), end }];
  });
}

/** The fires to come in view, a lane's under the lane's name. */
function fireTimes(week, { now, to }) {
  return [...(week.routines || []), ...(week.lanes || [])].flatMap((row) =>
    [...(row.fires || []), ...(row.one_shots || [])]
      .map((iso) => ({ at: toDate(iso)?.getTime(), label: row.slug || row.name }))
      .filter(({ at }) => at >= now && at <= to));
}

function drawBand(spans, fires, { from, now, to }, width) {
  const x = (t) => ((t - from) / (to - from)) * width;
  const svg = svgEl("svg", { viewBox: `0 0 ${width} ${H}`, preserveAspectRatio: "none",
                             role: "img", "aria-label": "runs in the last day" });
  const ruleMs = RULE_H * HOUR_MS;
  for (let t = Math.ceil(from / ruleMs) * ruleMs; t < to; t += ruleMs) {
    const hour = svgEl("text", { class: "rb-tick", x: x(t) + 3, y: H - 1 });
    hour.textContent = `${String(new Date(t).getHours()).padStart(2, "0")}:00`;
    svg.append(svgEl("line", { class: "rb-hour", x1: x(t), x2: x(t), y1: 0, y2: H - 9 }), hour);
  }
  for (const { at, label } of fires) {
    svg.append(svgEl("rect", { class: "rb-fire", x: x(at) - 1.5, y: BAND_Y, width: 3, height: BAND_H },
      `${label} · scheduled ${fmtAbs(new Date(at).toISOString())}`));
  }
  for (const { run, slug, kind, start, end } of spans) {
    const link = svgEl("a", { class: "rb-mark", href: `#/run/${run.run_id}` });
    link.append(svgEl("rect", { class: `rb-run ${kind}`, x: x(start), y: BAND_Y,
      width: Math.max(MIN_W, x(end) - x(start)), height: BAND_H,
      ...(kind === "ok" ? { fill: slugColor(slug) } : {}) },
    `${slug} · ${run.state} · ${fmtAbs(run.ts || run.started)}`));
    svg.append(link);
  }
  svg.append(svgEl("line", { class: "rb-now", x1: x(now), x2: x(now), y1: 1, y2: H - 8 }));
  return svg;
}

/** The band in words. A count that names runs links to the newest of them: a mark a few pixels wide
 *  is a poor way in. */
function summaryParts(spans) {
  const count = (kind, word, title) => {
    const some = spans.filter((s) => s.kind === kind);
    if (!some.length) return [];
    const newest = some.reduce((a, b) => (b.start > a.start ? b : a));
    return [el("span", { class: "faint" }, " · "),
            el("a", { href: `#/run/${newest.run.run_id}`, title }, `${some.length} ${word}`)];
  };
  return [el("span", {}, `${plural(spans.length, "run")} in 24h`),
    ...count("failed", "failed", "open the most recent failed run"),
    ...count("live", "running", "open the run that started most recently")];
}

/** Mount the ribbon in `host`; returns its teardown. Folded away — remembered per browser — it asks
 *  the server for nothing. */
export function mountRibbon(host) {
  let collapsed = storage.get(COLLAPSED_KEY) === "1";
  let mounted = true;
  let week = {};              // the schedule last read
  let runs = null;            // the run list last read
  let runsAskedAt = 0, queued = null;
  const reads = newestRead();

  const summary = el("span", { class: "ribbon-summary" });
  const track = el("div", { class: "ribbon-track" });
  const toggle = el("button", { class: "ribbon-toggle", type: "button",
    title: "show or hide the watch ribbon (remembered on this browser)" }, collapsed ? "show" : "hide");
  const bar = el("div", { class: `ribbon${collapsed ? " collapsed" : ""}` },
    el("span", { class: "ribbon-label", title: `the last ${BACK_H} hours and the next ${AHEAD_H}` },
      "Last 24 hours"),
    track, summary, toggle);
  host.replaceChildren(bar);

  function paint() {
    if (collapsed || !runs) return;
    const now = Date.now();
    const view = { from: now - BACK_H * HOUR_MS, now, to: now + AHEAD_H * HOUR_MS };
    const spans = runSpans(runs, view);
    track.replaceChildren(drawBand(spans, fireTimes(week, view), view,
      Math.max(MIN_TRACK_W, track.clientWidth)));
    summary.replaceChildren(...summaryParts(spans));
  }

  // A failed read keeps what is painted: the daemon lamp says the link is down.
  async function readRuns() {
    if (collapsed) return;
    const isNewest = reads.begin();
    runsAskedAt = Date.now();
    try {
      const fresh = await api("/api/runs?limit=200");
      if (!isNewest()) return;
      runs = fresh;
      paint();
    } catch { /* see above */ }
  }

  // The schedule moves when a person edits it, which no bus event announces, and it is dear to
  // compute: it keeps to the slow timer, and run events repaint from the one last read.
  async function readWeek() {
    if (collapsed) return;
    try { week = await api("/api/schedule/week?days=1"); } catch { /* the last fires stand */ }
    if (mounted) await readRuns();
  }

  const onBus = ({ detail }) => {
    if (!RUN_EVENTS.has(detail?.event) || queued) return;
    queued = setTimeout(() => { queued = null; readRuns(); },
      Math.max(0, RUNS_MIN_MS - (Date.now() - runsAskedAt)));
  };
  toggle.onclick = () => {
    collapsed = !collapsed;
    storage.set(COLLAPSED_KEY, collapsed ? "1" : "0");
    bar.classList.toggle("collapsed", collapsed);
    toggle.textContent = collapsed ? "show" : "hide";
    readWeek();
  };

  window.addEventListener("rsched-bus", onBus);
  window.addEventListener("resize", paint);
  const timer = setInterval(readWeek, WEEK_EVERY_MS);
  readWeek();
  return () => {
    mounted = false;
    reads.dispose();
    window.removeEventListener("rsched-bus", onBus);
    window.removeEventListener("resize", paint);
    clearInterval(timer);
    clearTimeout(queued);
  };
}
