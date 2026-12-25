// The routine's run history: when each run was, whether it finished, and what it did — the newest
// ten, the rest one click away. A gated routine's rows also carry the GATE's verdict on the fire
// each one is: a skipped fire leaves a run too, so this table is the gate's history as well.

import { chip, el, when } from "/static/lib/util.js";
import { fmtDur, fmtTokens } from "/static/lib/format.js";
import { outcomeLine } from "/static/lib/md.js";
import { WORKING } from "/static/lib/states.js";
import { th } from "/static/components/ui/table.js";

const PREVIEW = 10;
const FINISHED = new Set(["finished", "ok"]);
const GATE_WORD = { run: "fired", skip: "skipped", bypass: "fired (bypass)", error: "gate error" };
const GATE_CLS = { run: "ok", skip: "idle", bypass: "ok", error: "failed" };
const CLIP = "overflow:hidden;text-overflow:ellipsis;white-space:nowrap";

/** A run's turn count, and for a RESUMED run the window it was budgeted against: the count runs
 *  across every leg while the turn budget restarts at each resume, so it can pass the maximum. */
function turnCell(r) {
  if (r.turn == null) return null;
  const w = r.window;
  return w ? `${r.turn} (window ${w.turns}/${w.max_turns}, resumed at ${w.base_turn})`
    : String(r.turn);
}

/** Why the fire happened, whose checks were asked, and each check's own answer. */
function gateTitle(g) {
  return [`fire reason: ${g.fire_reason || "unrecorded"}`,
    ...(g.source === "run" ? ["checks: the gate the last run wrote for this fire"] : []),
    ...(g.rejected ? [`the last run's own gate was set aside: ${g.rejected}`] : []),
    ...(g.checks || []).map((c) => `${c.id}${c.kind && c.kind !== c.id ? ` (${c.kind})` : ""}: `
      + `${c.work ? "work" : "no work"}${c.reason ? ` — ${c.reason}` : ""}`)].join("\n");
}

/** The gate's verdict on one fire; a dash where no gate judged it, which is not "found nothing". */
function gateCell(g) {
  if (!g) return el("span", { class: "faint" }, "—");
  return el("span", { class: "gate-cell", title: gateTitle(g) },
    chip(GATE_WORD[g.decision] || g.decision, GATE_CLS[g.decision] || "idle"),
    g.reason ? el("span", { class: "muted gate-why",
      style: `margin-left:6px;display:inline-block;max-width:260px;${CLIP};vertical-align:bottom` },
      g.reason) : null);
}

function gateTally(runs) {
  const judged = runs.filter((r) => r.gate);
  const count = (...decisions) => judged.filter((r) => decisions.includes(r.gate.decision)).length;
  const parts = [[count("run", "bypass"), "fired"], [count("skip"), "skipped"],
    [count("error"), "gate error"]].filter(([n]) => n);
  return el("div", { class: "muted gate-tally", style: "padding:6px 10px" },
    `gate history · ${judged.length} of the last ${runs.length} fires judged · `
    + parts.map(([n, word]) => `${n} ${word}`).join(" · "));
}

/** One run. Turns, duration and tokens ride the date's tooltip; a state is said only for a run
 *  that did not finish. */
function runRow(r, gated) {
  const turns = turnCell(r);
  const facts = [turns != null ? `${turns} turns` : null,
    r.elapsed_s != null ? fmtDur(r.elapsed_s) : null, fmtTokens(r.usage)].filter(Boolean).join(", ");
  const tone = r.state === "failed" ? "err" : WORKING.has(r.state) ? "live" : "warn";
  return el("tr", {},
    el("td", { class: "inline", style: "white-space:nowrap" },
      el("a", { href: `#/run/${r.run_id}`, title: facts }, when(r.ts, { mode: "rel" }))),
    el("td", { class: "inline" },
      FINISHED.has(r.state) ? null : el("span", { class: `word ${tone}` }, r.state)),
    gated ? el("td", { class: "inline", "data-label": "gate" }, gateCell(r.gate)) : null,
    el("td", { class: "prose", style: `max-width:640px;${CLIP}` }, outcomeLine(r.summary)));
}

/** Paint `runs` (newest first) into `box`. Whether the list is expanded is kept on `box` itself, so
 *  a live repaint does not fold it. */
export function runsTable(box, runs) {
  const gated = runs.some((r) => r.gate);      // most routines have no gate: no empty column
  const expanded = box.dataset.expanded === "1";
  const heads = ["When", "", ...(gated ? ["Gate"] : []), "What it did"];
  const rows = (expanded ? runs : runs.slice(0, PREVIEW)).map((r) => runRow(r, gated));
  box.replaceChildren(el("div", {},
    gated ? gateTally(runs) : null,
    el("div", { class: "tablewrap" },
      el("table", { class: "list stack runs-list" },
        el("thead", {}, el("tr", {}, heads.map((h) => th(h)))),
        el("tbody", {}, rows.length ? rows
          : el("tr", {}, el("td", { class: "muted", colspan: heads.length },
              "No runs yet — start one with Run now.")))))));
  if (runs.length > PREVIEW) {
    box.append(el("div", { class: "row", style: "justify-content:center;padding:6px 0" },
      el("button", { class: "btn small", onclick: () => {
        box.dataset.expanded = expanded ? "" : "1";
        runsTable(box, runs);
      } }, expanded ? "show fewer" : `show all ${runs.length} runs`)));
  }
}
