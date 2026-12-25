// "Test the gate now": what a fire WOULD do with the gate as shown, saved or not. The server asks
// the checks through the real admission path and starts no run.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";

const VERDICT = { run: "a fire now would START a run", skip: "a fire now would be SKIPPED",
                  error: "a fire now would RUN UNJUDGED" };
// A check that could not tell counts as WORK, and is marked apart from one that found some: the
// run would start either way, but a broken check must not look like a working one.
const ANSWER = { work: "would fire — ", idle: "wouldn't fire — ",
                 unknown: "would fire, but could not tell — " };

/** A check kind as the page says it. */
export const kindLabel = (kind) => kind.replaceAll("_", " ");

function chip(state, kind, ...words) {
  return el("div", { class: `small gate-check-result gate-chip gate-chip-${state}`,
    "data-gate-chip": state, "data-gate-chip-kind": kind || "" },
    el("span", { class: "ref-tag" }, kindLabel(kind)), ...words);
}

function answerChip(check) {
  const state = check.unknown ? "unknown" : (check.work ? "work" : "idle");
  // the reason opens with words the chip already says
  const reason = String(check.reason || "").replace(/^could not check — /, "");
  return chip(state, check.kind, " ", ANSWER[state], reason);
}

/** The kinds the gate never reached: it stops at the first check that finds work, and a check
 *  missing from the answers would read as one that passed. */
function notAsked(r) {
  const answered = new Set((r.checks || []).map((c) => c.kind));
  return [...new Set(r.asked_of || [])].filter((kind) => !answered.has(kind));
}

const verdict = (decision, words) =>
  el("div", { class: `gate-verdict gate-${decision}`, "data-gate-verdict": decision }, words);

/** gateTester(slug) → { result, run(button, gate) }. `result` is the node the verdict appears in.
 *  A check can be a mailbox login or a page fetch, so the button rests while its test is out; and
 *  an edit re-renders an enabled button, so only the newest test paints. */
export function gateTester(slug) {
  const result = el("div", { class: "gate-result", hidden: true });
  const reads = newestRead();

  async function run(button, gate) {
    const isNewest = reads.begin();
    button.disabled = true;
    result.hidden = false;
    result.replaceChildren(el("div", { class: "muted small" }, "asking the checks…"));
    try {
      const r = await api(`/api/routines/${slug}/gate/test`, { method: "POST",
        body: { run_gate: gate } });
      if (!isNewest()) return;
      result.replaceChildren(
        verdict(r.decision, VERDICT[r.decision] || r.decision),
        el("div", { class: "small" }, r.reason),
        ...(r.checks || []).map(answerChip),
        ...notAsked(r).map((kind) => chip("unasked", kind, " not asked — ",
          "an earlier check already found work, so the gate stopped there")),
        ...(r.stderr ? [el("pre", { class: "small gate-stderr" }, r.stderr)] : []));
    } catch (err) {
      if (!isNewest()) return;
      result.replaceChildren(verdict("error", "the test could not run"),
        el("div", { class: "small" }, String(err.message || err)));
    } finally { button.disabled = false; }
  }

  return { result, run };
}
