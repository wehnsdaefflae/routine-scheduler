// The FINISH LINE editor: when this routine is done for good — zero or more OUTCOMES, all of which
// must be reached, and an optional date after which scheduling stops either way.
//
// Every outcome names its JUDGE: the calendar (a date), the run (its claim is checked against its
// own transcript), or the operator. The day a date is judged against is the SCHEDULER's, served
// as `today`, never this browser's: near midnight in another zone the two disagree about "reached".

import { el, when } from "/static/lib/util.js";

const JUDGE_OPTIONS = [["run", "the run proves it"], ["you", "you decide"], ["date", "on its date"]];
const MAX_OUTCOMES = 12;                  // the most the server accepts (runs/finishline.py)
const EMPTY = "This routine runs until you switch it off. Add a finish line if its job ends: a "
  + "date, an outcome the run can prove, or an outcome only you can judge. When it is reached, "
  + "scheduling stops and a Decisions card asks you to confirm retiring it.";

const term = (word) => el("b", {}, `${word}: `);

function reachedWhen(o) {
  if (o.judge === "date") return o.date ? `${o.date} arrives` : "its date arrives (set one)";
  if (o.judge === "run") return "a run proves it — the claim is checked against that run's own transcript";
  return "you judge it reached";
}

/** What reaching `o` means and does; `several` when it is not the only outcome. */
function consequence(o, several) {
  return el("div", { class: "fl-then" },
    term("Reached when"), reachedWhen(o), ". ",
    term("Then"), several
      ? "once every outcome here is reached, scheduling stops and you get a card. "
      : "scheduling stops and you get a card. ",
    term("Until then"), o.judge === "date"
      ? "the calendar decides; no run reports on it."
      : "every run reports the remaining distance here.");
}

/** What the RUNS said about an outcome: the proof once it is met, else the latest distance. */
function runReport(o, reported) {
  if (!reported) return null;
  if (o.status === "met") {
    if (!reported.met_run) return null;
    return el("div", { class: "fl-report" }, "proved by ",
      el("a", { href: `#/run/${reported.met_run}` }, "this run"), reported.met_ts ? " · " : "",
      reported.met_ts ? when(reported.met_ts, { mode: "rel" }) : null,
      reported.evidence ? el("span", { class: "prose" }, ` — ${reported.evidence}`) : null,
      reported.disputed ? el("span", { class: "fl-disputed", title: reported.disputed },
        " · a check of that run's transcript disagreed") : null);
  }
  if (!reported.distance) return null;
  return el("div", { class: "fl-report", "data-distance": o.id }, "latest distance · ",
    reported.distance_run ? el("a", { href: `#/run/${reported.distance_run}` }, "run") : "run",
    reported.distance_ts ? " " : "",
    reported.distance_ts ? when(reported.distance_ts, { mode: "rel" }) : null,
    el("span", { class: "prose" }, ` — ${reported.distance}`));
}

/** Where an outcome stands, with the operator's own verdict on it where he is the judge.
 *  `setStatus("met" | "open")` records that verdict in the draft. */
function statusCell(o, { today, setStatus }) {
  if (o.judge === "date") {
    return today && o.date && o.date <= today
      ? el("span", { class: "fl-reached" }, "reached") : null;
  }
  if (o.status === "met") {
    return el("span", { class: "fl-status" },
      el("span", { class: "fl-reached" }, o.judge === "you" ? "you judged it reached" : "reached"),
      el("button", { type: "button", class: "btn small ghost", "data-reopen": "",
        title: "not reached after all — every run reports on it again",
        onclick: () => setStatus("open") }, "reopen"));
  }
  if (o.judge !== "you") return null;
  return el("button", { type: "button", class: "btn small", "data-judge-reached": "",
    title: "you are the judge of this one — marking it reached takes effect when you accept",
    onclick: () => setStatus("met") }, "I judge this reached");
}

/**
 * finishLineEditor({ value, info, set }) → node
 * `value` is the draft `finish_line` ({outcomes, until}); `set(doc)` reports an edit; `info` is the
 * GET …/finish-line read — what the runs reported, joined by outcome id, and the scheduler's
 * `today` — or null until it lands: then the editor says nothing about either.
 */
export function finishLineEditor({ value, info, set }) {
  const doc = { outcomes: (value?.outcomes || []).map((o) => ({ ...o })), until: value?.until || "" };
  const reported = new Map((info?.outcomes || []).filter((o) => o.id).map((o) => [o.id, o]));
  const host = el("div", { class: "fl", "data-finish-line": "" });
  const commit = () => set(structuredClone(doc));
  const change = (edit) => { edit(); render(); commit(); };

  /** A new outcome reaches the draft with its first words: an empty one is no setting yet. */
  function add(judge) {
    doc.outcomes.push({ id: "", text: "", judge, date: "", status: "open" });
    render();
    host.querySelectorAll(".fl-text")[doc.outcomes.length - 1]?.focus();
  }

  function outcomeRow(o, i) {
    const text = el("input", { type: "text", class: "fl-text", value: o.text,
      placeholder: o.judge === "date" ? "what the date stands for, e.g. the submission deadline"
        : "what is true when this is done", "data-nopersist": true,
      oninput: () => { o.text = text.value; commit(); } });
    const judge = el("select", { class: "fl-judge", title: "who decides that this is reached",
      "data-nopersist": true, onchange: () => change(() => {
        o.judge = judge.value;
        if (o.judge === "date") o.status = "open"; else o.date = "";
      }) }, ...JUDGE_OPTIONS.map(([v, label]) => el("option", { value: v }, label)));
    judge.value = o.judge;
    const date = o.judge !== "date" ? null
      : el("input", { type: "date", class: "fl-date", value: o.date || "", "data-nopersist": true,
          onchange: () => change(() => { o.date = date.value; }) });
    return el("div", { class: `fl-row judge-${o.judge}${o.status === "met" ? " met" : ""}`,
      "data-outcome": o.id || `new-${i}` },
      el("div", { class: "fl-line" }, text, judge, date,
        statusCell(o, { today: info?.today || "",
                        setStatus: (status) => change(() => { o.status = status; }) }),
        el("button", { type: "button", class: "btn small ghost fl-remove", title: "remove this outcome",
          onclick: () => change(() => doc.outcomes.splice(i, 1)) }, "remove")),
      o.judge === "date" && !o.date
        ? el("div", { class: "fl-problem" }, "a date outcome needs its date") : null,
      runReport(o, reported.get(o.id)),
      consequence(o, doc.outcomes.length > 1));
  }

  function untilRow() {
    const input = el("input", { type: "date", class: "fl-date", value: doc.until, "data-until": "",
      "data-nopersist": true, onchange: () => change(() => { doc.until = input.value; }) });
    return el("div", { class: "fl-until" },
      el("label", { class: "row", style: "gap:8px" },
        el("span", {}, "Stop scheduling after"), input,
        doc.until ? el("button", { type: "button", class: "btn small ghost",
          onclick: () => change(() => { doc.until = ""; }) }, "clear") : null),
      el("div", { class: "fl-then" },
        term("Reached when"), doc.until ? `the day after ${doc.until} begins` : "a date is set here", ". ",
        term("Then"), "scheduling stops whatever the outcomes say and you get a card. ",
        term("Until then"), "the outcomes above decide."));
  }

  function render() {
    const n = doc.outcomes.length;
    const adder = (judge, label) => el("button", { type: "button", class: "btn small",
      disabled: n >= MAX_OUTCOMES, "data-add-outcome": judge, onclick: () => add(judge) }, label);
    host.replaceChildren(...[
      info?.reached ? el("div", { class: "fl-done", "data-reached": "" }, `Reached: ${info.reached}. `
        + "Scheduling has stopped; the Decisions page asks you to confirm retiring it.") : null,
      n || doc.until ? null : el("div", { class: "fl-empty prose" }, EMPTY),
      n ? el("div", { class: "fl-rows" }, ...doc.outcomes.map(outcomeRow)) : null,
      n > 1 ? el("div", { class: "faint small" },
        "Every outcome must be reached — the finish line is ALL of them.") : null,
      el("div", { class: "row fl-add", style: "gap:8px" },
        adder("run", "+ an outcome the run proves"), adder("you", "+ an outcome you judge"),
        adder("date", "+ a date")),
      untilRow(),
    ].filter(Boolean));
  }
  render();
  return host;
}
