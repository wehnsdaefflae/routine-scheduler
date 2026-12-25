// The chain of a run's PHASES: one node per stage module of the recipe, the current one lit, those
// before it done — or skipped, when the run recorded no turn in them. A phase the run names that is no
// stage module is appended as its own node, so the chain never lies about where the run says it is.
// With a `statsUrl` each visited node carries what the phase took, and leads to its first turn.

import { api } from "/static/data/api.js";
import { fmtCost, fmtDur, fmtNum, plural } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";
import { turnRow } from "/static/components/rail/turn-row.js";

/** A phase's name for comparing: the recipe's spelling of one and the run's may differ in case and
 *  punctuation. */
const norm = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");

const STATS_TITLE = "this phase so far: turns · tokens · wall-clock · cost";
const DOT = { current: "●", done: "✓", skipped: "»", todo: "○" };

function statsLine(st) {
  return [plural(st.turns, "turn"), st.tokens && `${fmtNum(st.tokens)} tok`,
          st.elapsed_s && fmtDur(st.elapsed_s), fmtCost({ cost: st.cost })]
    .filter(Boolean).join(" · ");
}

/** The chain's rows, `{ name, desc, stats, status }`, for the run being in `phase`. `stats` maps a
 *  normalised name to its figures, and is empty when none were recorded or read. */
function chainOf(phases, phase, stats) {
  const rows = [...phases];
  let at = phase ? rows.findIndex((p) => norm(p.name) === norm(phase)) : -1;
  if (phase && at < 0) {
    at = rows.length;
    rows.push({ name: phase, desc: "(recorded phase — not one of the stage modules)" });
  }
  // only a run that stamps its phases proves one was skipped; a conversation's reply cycle does not
  const stamped = Object.keys(stats).length > 0;
  return rows.map(({ name, desc }, i) => {
    const st = stats[norm(name)];
    let status = "todo";
    if (i === at) status = "current";
    else if (i < at) status = stamped && !st ? "skipped" : "done";
    return { name, desc, stats: st, status };
  });
}

function phaseNode({ name, desc, stats, status }, turnHref) {
  const skipped = status === "skipped";
  const title = skipped ? "skipped — the run recorded no turns in this phase" : desc || name;
  const turn = stats?.first_turn;
  let took = null;
  if (stats) took = el("span", { class: "pg-stats", title: STATS_TITLE }, statsLine(stats));
  else if (skipped) took = el("span", { class: "pg-stats" }, "skipped");
  return turnRow({ class: `pg-node ${skipped ? "done skipped" : status}`, title },
    { turn, turnHref, linkTitle: `${title} — go to turn ${turn}, where this phase begins` },
    el("span", { class: "pg-dot" }, DOT[status]),
    el("span", { class: "pg-name" }, name), took);
}

/** The graph in `container`, read once from `graphUrl`; `setPhase(name)` follows the run live and
 *  re-reads the figures. */
export function createPhaseGraph(container, { graphUrl, statsUrl, turnHref }) {
  const box = el("div", { class: "phasegraph" });
  container.append(box);
  const statsReads = newestRead();
  let phases = [];
  let phase = "";
  let told = false;      // the run itself has said where it is
  let loadError = "";
  let stats = {};        // norm(phase) → { turns, tokens, cost, elapsed_s, first_turn }
  let unphased = null;   // the turns from before the run entered any phase

  function render() {
    if (!phases.length && !phase) {
      box.replaceChildren(el("div", { class: "faint small" }, loadError
        ? `phase graph unavailable — ${loadError}`
        : "no phase graph — this routine has no stage modules"));
      return;
    }
    const nodes = [];
    for (const row of chainOf(phases, phase, stats)) {
      const passed = row.status === "done" || row.status === "skipped";
      nodes.push(phaseNode(row, turnHref), el("div", { class: `pg-link ${passed ? "done" : ""}` }));
    }
    nodes.pop();   // the last node links to nothing
    if (unphased?.turns) {
      nodes.push(el("div", { class: "pg-foot" }, `before any phase: ${statsLine(unphased)}`));
    }
    box.replaceChildren(...nodes);
  }

  async function readStats() {
    if (!statsUrl) return;
    const isNewest = statsReads.begin();
    let rows;
    try { rows = (await api(statsUrl)).phases || []; }
    catch { return; }   // the figures are decoration: the chain stands without them
    if (!isNewest()) return;
    stats = Object.fromEntries(rows.filter((p) => p.phase).map((p) => [norm(p.phase), p]));
    unphased = rows.findLast((p) => !p.phase) || null;
    render();
  }

  async function load() {
    try {
      const graph = await api(graphUrl);
      phases = graph.phases || [];
      // the graph knows the routine's LATEST run; what this one said of itself stands
      if (!told) phase = graph.current || "";
    } catch (err) { loadError = err.message || "fetch failed"; }
    render();
    readStats();
  }

  load();
  return {
    setPhase(p) {
      if (p === null || p === undefined) return;
      told = true;
      if (p === phase) return;
      phase = p;
      render();
      readStats();
    },
  };
}
