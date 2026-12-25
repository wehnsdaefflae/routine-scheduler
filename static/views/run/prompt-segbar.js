// The rail's PROMPT section: what this run's context window is being spent on. One stacked bar of the
// segments the engine measured (`prompt_segments` in the run's status), in prompt order, and a legend
// whose rows open a segment's text. A run nothing was measured for has no section.
//
// A colour only points from the bar into the legend beside it; the figures are the legend's.

import { api } from "/static/data/api.js";
import { openModal } from "/static/components/ui/dialog.js";
import { fmtNum } from "/static/lib/format.js";
import { pollWhileLive } from "/static/lib/poll.js";
import { el, svgEl } from "/static/lib/util.js";

const COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)",
                "var(--series-4)", "var(--series-5)", "var(--series-6)"];
const BAR_H = 14;
const POLL_MS = 3000;
const MIN_DRAWN_PCT = 0.5;   // a thinner sliver is read off the legend alone

//: the two segments that grow with the run, which are the ones it can do something about
const GROWN = { history: "what this run said", observations: "what it was handed back" };

/** The bar and its legend, or null when nothing was measured. `onPick(name)` opens a segment: from
 *  the legend, because a sliver of the bar is no target for a thumb. */
function segmentBar(segments, onPick) {
  const rows = Object.entries(segments || {})
    .map(([name, tokens]) => [name, Number(tokens) || 0])
    .filter(([, tokens]) => tokens > 0);
  const total = rows.reduce((sum, [, tokens]) => sum + tokens, 0);
  if (!total) return null;
  const said = `${fmtNum(total)} estimated tokens`;
  const svg = svgEl("svg", { viewBox: `0 0 100 ${BAR_H}`, width: "100%",
                             height: String(BAR_H), preserveAspectRatio: "none", role: "img",
                             "aria-label": `this turn's prompt by segment, ${said} in total` });
  const legend = el("div", { class: "faint small" });
  let x = 0;
  rows.forEach(([name, tokens], i) => {
    const share = (tokens / total) * 100;
    const color = COLORS[i % COLORS.length];
    const pct = share >= 1 ? Math.round(share) : share.toFixed(1);
    if (share >= MIN_DRAWN_PCT) {
      const what = GROWN[name] ? ` — ${GROWN[name]}` : "";
      svg.append(svgEl("rect", { x, y: 0, width: share, height: BAR_H, fill: color },
        `${name}${what}: ${fmtNum(tokens)} tokens · ${pct}%`));
    }
    x += share;
    legend.append(el("div", {},
      el("span", { style: `color:${color}`, "aria-hidden": "true" }, "■ "),
      el("button", { class: "btn", "data-segment": name, onclick: () => onPick(name) },
        `${name} · ${fmtNum(tokens)} · ${pct}%`)));
  });
  return el("div", { "data-prompt-segments": String(rows.length) }, svg,
    el("div", { class: "faint small" }, `${said}, in prompt order`), legend);
}

/** One recorded message of a segment: its turn and size, its text read when asked for. */
function messageRow(row, segmentUrl) {
  const text = el("pre", { class: "doc", hidden: true });
  const toggle = el("button", { class: "btn", onclick: async () => {
    if (!text.hidden) { text.hidden = true; return; }
    if (!text.textContent) {
      try { text.textContent = (await api(`${segmentUrl}&i=${row.i}`)).text || ""; }
      catch { text.textContent = "could not be read"; }
    }
    text.hidden = false;
  } }, `turn ${row.turn} · ${fmtNum(row.tokens)} tokens`);
  return el("div", { class: "mt" }, toggle, el("div", { class: "faint small" }, row.preview), text);
}

/** Open the text of segment `name` in a dialog; returns its close(). The server says which segments
 *  have recorded text. Their messages are listed first and read one by one: a long run's history is
 *  hundreds of thousands of tokens. */
function openSegment(runId, name) {
  const segmentUrl = `/api/runs/${runId}/prompt-segment?name=${encodeURIComponent(name)}`;
  const faint = (text) => el("div", { class: "faint small" }, text);
  const head = el("div", {}, el("b", {}, name));
  const body = el("div", { class: "faint small" }, "loading…");
  const closeBtn = el("button", { class: "btn" }, "close");
  const close = openModal(el("div", { class: "panel", style: "max-width:46rem" }, head, body,
    el("div", { class: "row mt", style: "justify-content:flex-end" }, closeBtn)),
  { label: head, focus: closeBtn, onCancel: () => close() });
  closeBtn.onclick = close;
  api(segmentUrl).then((page) => {
    body.replaceChildren(faint(page.note || ""));
    if (!page.recorded) return;
    body.append(
      el("div", { class: "faint small mt" },
        `${page.total} messages · ${fmtNum(page.tokens)} estimated tokens, newest first`),
      el("div", {}, (page.rows || []).map((row) => messageRow(row, segmentUrl))));
  }, () => body.replaceChildren(faint("could not be read")));
  return close;
}

/** Add the section once a breakdown exists, and keep it current while the run is live. `stop()` also
 *  closes an open segment: its dialog is on the document's body, where leaving the page would
 *  leave it. */
export function mountPromptSegments(rail, { runId, isLive, host }) {
  // Parked in the rail's host, hidden, until there is data (`rail.add` moves it under its caption):
  // a body outside the document would leave the poller nothing to tell it the page is gone.
  const body = el("div", { hidden: true });
  host.append(body);
  let added = false;
  let closeOpen = () => {};
  const pick = (name) => {
    closeOpen();
    closeOpen = openSegment(runId, name);
  };
  const poll = pollWhileLive(body, async (mayPaint) => {
    const detail = await api(`/api/runs/${runId}`);
    const bar = mayPaint() && segmentBar(detail.prompt_segments, pick);
    if (!bar) return;
    body.replaceChildren(bar);
    if (!added) rail.add("prompt", body);
    added = true;
  }, { isLive, everyMs: POLL_MS, wantsLast: () => false });
  return { stop() { poll.stop(); closeOpen(); } };
}
