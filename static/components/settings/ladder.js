// The escalation ladder's controls. They are two, because its settings have two owners: whether and
// how deep a run is supervised is CONFIG (`ladder`, the person's to decide), while how often a rung
// fires and how many turns it gets is TUNING (`ladder_turn_interval`, `oversight_turns`), which a
// meta routine may re-level. Both paint locally and hand each value to `onCommit`.

import { el } from "/static/lib/util.js";

//: The server's floor for both intervals (config/base.MIN_OVERSIGHT_TURNS).
const MIN_TURNS = 4;

/** The turns a rung gets when none are pinned, as the engine derives them
 *  (engine/oversight/ladder.oversight_turns_for). */
const derivedTurns = (interval) => Math.max(Math.floor(interval / 2) + 1, MIN_TURNS);

//: What the ladder watches, in the words of the page it is mounted on.
const SUBJECTS = {
  runs: { on: "runs of this routine", off: "no run of this routine is supervised",
          reads: "this routine's runs and may redirect them" },
  replies: { on: "replies in this thread", off: "no reply in this thread is supervised",
             reads: "this thread's replies and may redirect them" },
};

const wholeNumber = (input, min) => {
  const n = parseInt(input.value, 10);
  return Number.isInteger(n) && n >= min ? n : null;
};

const numberField = (attrs) =>
  el("input", { type: "number", step: 1, "data-nopersist": true, ...attrs });

const labelled = (label, cls, ...rest) =>
  el("div", { class: cls, style: "gap:8px;align-items:center" },
    el("span", { class: "muted small", style: "min-width:92px" }, label), rest);

/** The config half: supervision on or off, and the ladder's height in rungs. `onCommit` takes the
 *  whole `ladder` block. `depthCeiling` is budgets.max_child_depth, which caps the height at run
 *  time; `subject` is a key of SUBJECTS. */
export function ladderSwitch(value, { onCommit, depthCeiling, subject = "runs" } = {}) {
  const words = SUBJECTS[subject];
  const ladder = { enabled: false, rung_height: 3, ...(value || {}) };
  const enabled = el("input", { type: "checkbox", checked: !!ladder.enabled,
                                "data-ladder-enabled": true, "data-nopersist": true });
  const height = numberField({ min: 1, max: 9, style: "width:64px",
                               "data-ladder-rung-height": true, value: ladder.rung_height });
  const state = el("span", { class: "muted small" });
  const ceiling = el("div", { class: "muted small" });

  function paint() {
    state.textContent = ladder.enabled ? `on — a rung reads ${words.reads}` : `off — ${words.off}`;
    height.disabled = !ladder.enabled;
    // a height that cannot take effect says so where it is chosen
    ceiling.textContent = Number.isInteger(depthCeiling) && depthCeiling < ladder.rung_height
      ? `⚠ budgets.max_child_depth is ${depthCeiling}, so the ladder stops at rung `
        + `${depthCeiling} whatever this says`
      : "";
  }
  function commit(change) {
    Object.assign(ladder, change);
    paint();
    onCommit?.({ ...ladder });
  }
  enabled.onchange = () => commit({ enabled: enabled.checked });
  height.onchange = () => {
    const rungs = wholeNumber(height, 1);
    if (rungs === null) height.value = String(ladder.rung_height);
    else commit({ rung_height: rungs });
  };
  paint();
  return {
    node: el("div", { class: "ladder-set" },
      el("label", { class: "row", style: "gap:8px;align-items:center" }, enabled,
        el("span", {}, `supervise ${words.on}`), state),
      labelled("rung height", "row mt", height,
        el("span", { class: "muted small" },
          "the top rung escalates to a PERSON, never to a further rung")),
      ceiling),
  };
}

/** The tuning half. `onCommit` takes one `{key: value}` at a time; an emptied rung budget commits 0,
 *  the API's word for "derive it again" (a null reads there as "not sent"). A number under the floor
 *  is not taken: the field goes back to what is held. */
export function ladderIntervals({ interval, turns } = {}, { onCommit } = {}) {
  let every = Number.isInteger(interval) ? interval : 50;
  let pinned = Number.isInteger(turns) ? String(turns) : "";
  const intervalField = numberField({ min: MIN_TURNS, max: 200, style: "width:110px",
                                      "data-ladder-interval": true, value: every });
  // wide enough for the placeholder, which must not read as a cut-off entry
  const turnsField = numberField({ min: MIN_TURNS, max: 200, style: "width:110px",
                                   placeholder: "auto", "data-ladder-turns": true, value: pinned });
  const intervalHint = el("div", { class: "muted small" });
  const turnsHint = el("div", { class: "muted small" });

  function paint() {
    intervalHint.textContent = `at most one rung every ${every} turns — a CEILING, not a metronome: `
      + "a repeated failure, an outcome claimed met, or the run asking pulls one forward";
    turnsHint.textContent = turnsField.value
      ? `a rung gets ${turnsField.value} turns of its own — the worker's budget is untouched`
      : `empty = derived from the interval: ${derivedTurns(every)} turns (n ÷ 2 + 1, floor ${MIN_TURNS})`;
  }
  intervalField.onchange = () => {
    const n = wholeNumber(intervalField, MIN_TURNS);
    if (n === null) { intervalField.value = String(every); return; }
    every = n;
    paint();
    onCommit?.({ ladder_turn_interval: n });
  };
  turnsField.oninput = paint;
  turnsField.onchange = () => {
    const emptied = !turnsField.value.trim();
    const n = emptied ? 0 : wholeNumber(turnsField, MIN_TURNS);
    if (n !== null) pinned = emptied ? "" : String(n);
    turnsField.value = pinned;
    paint();
    if (n !== null) onCommit?.({ oversight_turns: n });
  };
  paint();
  const unit = () => el("span", { class: "muted small" }, "turns");
  return {
    node: el("div", { class: "ladder-set" },
      labelled("turn interval", "row", intervalField, unit()), intervalHint,
      labelled("rung budget", "row mt", turnsField, unit()), turnsHint),
  };
}

/** Both halves as one panel, for a conversation, which saves on commit: `onPatch` takes the PATCH
 *  body, one half's change at a time. */
export function ladderPanel(detail, { onPatch } = {}) {
  const config = ladderSwitch(detail.ladder, { onCommit: (ladder) => onPatch?.({ ladder }),
    depthCeiling: detail.max_child_depth, subject: "replies" });
  const tuning = ladderIntervals(
    { interval: detail.ladder_turn_interval, turns: detail.oversight_turns },
    { onCommit: (change) => onPatch?.(change) });
  return { node: el("div", {}, config.node, el("div", { class: "mt" }, tuning.node)) };
}
