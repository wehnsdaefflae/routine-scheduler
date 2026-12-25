// The run page's GOAL section: what this run reported, at its end, for each line it answered for — a
// line of its recipe's `## Done when`, an open outcome of the routine's finish line, or a goal: what a
// person asked of this run. It is read from the run's status, never from its summary's prose.
//
// The Done-when and finish-line texts are the routine's NOW, the goals the run's own. A line the
// recipe has since dropped shows its id and the run's note, never a guessed text.

import { api } from "/static/data/api.js";
import { TERMINAL } from "/static/lib/states.js";
import { el } from "/static/lib/util.js";

const ENTRY = /^\s*([dgb]\d+)\s+(met|unmet|not due|distance)\s*:\s*([\s\S]*)$/i;
const MARK = { met: "✓", unmet: "✗", "not due": "–", distance: "→" };
const WORD = { met: "met", unmet: "unmet", "not due": "not due", distance: "distance left" };
// the groups in the order shown; `other` has no caption
const CAPTION = { goals: "what was asked of this run", delivers: "what a finished run delivers",
                  "finish line": "finish line", other: "" };

/** `"d1 met: …"` as `{ id, verdict, note }`; a line that does not parse is kept as it was written. */
function parseEntry(raw) {
  const m = ENTRY.exec(String(raw));
  return m ? { id: m[1].toLowerCase(), verdict: m[2].toLowerCase(), note: m[3].trim() }
           : { id: "", verdict: "", note: String(raw) };
}

function entryRow({ id, verdict, note }, label) {
  return el("div", { class: `acct-row v-${(verdict || "raw").replace(" ", "-")}`,
                     "data-acct": id || "raw" },
    el("span", { class: "acct-mark", title: WORD[verdict] || "" }, MARK[verdict] || "·"),
    el("div", { class: "acct-main" },
      el("div", { class: "acct-line" },
        id ? el("span", { class: "acct-id" }, id) : null,
        el("span", { class: "acct-text" }, label?.text || (id ? "a line no longer in the routine" : "")),
        verdict ? el("span", { class: "acct-verdict" }, WORD[verdict]) : null),
      note ? el("div", { class: "acct-note prose" }, note) : null));
}

/** The section's rows for a run detail; `lines` is what each id of the routine stands for. */
function accountingRows({ accounting, goals, state }, lines) {
  const entries = (Array.isArray(accounting) ? accounting : []).map(parseEntry);
  if (!entries.length) {
    return [el("div", { class: "faint small" }, TERMINAL.has(state)
      ? "this run reported no accounting — it answered for no goal, no Done when and no "
        + "open finish-line outcome"
      : "a run reports its accounting once, at its end")];
  }
  const labels = { ...lines,
    ...Object.fromEntries((goals || []).map((g) => [g.id, { text: g.text, kind: "goals" }])) };
  return Object.entries(CAPTION).flatMap(([kind, caption]) => {
    const rows = entries.filter((e) => (labels[e.id]?.kind || "other") === kind)
      .map((e) => entryRow(e, labels[e.id]));
    return rows.length && caption ? [el("div", { class: "acct-cap" }, caption), ...rows] : rows;
  });
}

/** Fill `mount` for a ROUTINE's run from its `detail`; `runEnded()` reads the accounting once a run
 *  that was live has ended, because it is written with the finish. */
export function mountRunAccounting(mount, { slug, runId, detail }) {
  const body = el("div", { class: "acct", "data-run-accounting": "" });
  mount.append(body);
  let read = TERMINAL.has(detail.state);
  const lines = api(`/api/routines/${slug}/finish-line`).then((fl) => Object.fromEntries([
    ...(fl.done_when || []).map((d) => [d.id, { text: d.text, kind: "delivers" }]),
    ...(fl.outcomes || []).map((o) => [o.id, { text: o.text, kind: "finish line" }])]))
    .catch(() => ({}));
  const paint = async (of) => { body.replaceChildren(...accountingRows(of, await lines)); };
  paint(detail);
  return {
    runEnded() {
      if (read) return;
      read = true;
      api(`/api/runs/${runId}`).then(paint)
        .catch(() => { read = false; });   // the next word that it ended asks again
    },
  };
}
