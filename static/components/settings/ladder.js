// The ESCALATION LADDER's controls — the one feature whose settings a person could previously
// only reach by editing YAML (operator, 2026-10-03: "obviously it needs a complete ui").
//
// It is deliberately TWO controls, because the ladder is split across two authority classes
// (docs/architecture.md) and the split is the point:
//
//   ladderSwitch  — `ladder.enabled` + `ladder.rung_height` (the ladder's height in rungs, i.e.
//                   the recursion limit), which live in routine.yaml. CONFIG: authority over
//                   being watched is the user's, so it saves through the accept bar.
//   ladderIntervals — `ladder_turn_interval` (n) + `oversight_turns`, which live in tuning.yaml.
//                   RECIPE-classed, so a meta-routine may re-level them on measured evidence.
//
// Both are dumb: they paint locally and hand the value to `onCommit`; the consumer decides what
// a commit means. `oversight_turns` left empty is DERIVED (n // 2 + 1, floored at 4) — shown as
// the number the engine will actually use, never as a blank that reads like zero.

import { el } from "/static/lib/util.js";

//: config/base.MIN_OVERSIGHT_TURNS — a shorter interval cannot be judged, and a rung given
//: fewer turns than this hands back nothing, which reads as `continue`.
const MIN_TURNS = 4;

/** n // 2 + 1, floored — engine/oversight/ladder.oversight_turns_for, so the hint cannot drift from it. */
export function derivedTurns(interval) {
  return Math.max(Math.floor(interval / 2) + 1, MIN_TURNS);
}

//: What the ladder watches, as a person reads it — the ROUTINE page's wording, and the default
//: because that page is the older home. A conversation has replies, not runs of a routine, so
//: mounting this control there with the default made the control say something false about the
//: thing it was switching on (shipped in 0.504.0, found by looking at the rendered page).
const SUBJECTS = {
  runs: { on: "runs of this routine", off: "no run of this routine is supervised",
          reads: "this routine's runs and may redirect them" },
  replies: { on: "replies in this thread", off: "no reply in this thread is supervised",
             reads: "this thread's replies and may redirect them" },
};

/**
 * `ladder.enabled` + `ladder.rung_height` (config) — the ladder's height in RUNGS, which is the
 * recursion limit. `value` is the stored block; `onCommit` receives the whole merged block,
 * since the endpoint validates it merged. `depthCeiling` is budgets.max_child_depth, which
 * floors it at run time — named here so a setting that cannot take effect says so where it is
 * set. `subject` names what is being supervised in the three strings that say so — a key of
 * SUBJECTS, defaulting to `runs` so the routine page is unchanged.
 */
export function ladderSwitch(value, { onCommit, depthCeiling, subject } = {}) {
  const words = SUBJECTS[subject] || SUBJECTS.runs;
  const cur = { enabled: false, rung_height: 3, ...(value || {}) };
  const commit = () => onCommit?.({ ...cur });

  const onoff = el("input", { type: "checkbox", "data-ladder-enabled": true,
                              "data-nopersist": true });
  onoff.checked = !!cur.enabled;
  const heightIn = el("input", { type: "number", min: "1", max: "9", step: "1",
                                 style: "width:64px", "data-ladder-rung-height": true,
                                 "data-nopersist": true, value: String(cur.rung_height) });
  const state = el("span", { class: "muted small" });
  const ceiling = el("div", { class: "muted small" });

  const paint = () => {
    state.textContent = cur.enabled
      ? `on — a rung reads ${words.reads}`
      : `off — ${words.off}`;
    heightIn.disabled = !cur.enabled;
    // A depth the tree's own ceiling already caps is a setting with no effect: say it here,
    // where it is being chosen, rather than leaving it to be discovered in a transcript.
    const capped = Number.isInteger(depthCeiling) && depthCeiling < cur.rung_height;
    ceiling.textContent = capped
      ? `⚠ budgets.max_child_depth is ${depthCeiling}, so the ladder stops at rung `
        + `${depthCeiling} whatever this says`
      : "";
  };
  onoff.onchange = () => { cur.enabled = onoff.checked; paint(); commit(); };
  heightIn.onchange = () => {
    const n = parseInt(heightIn.value, 10);
    if (!Number.isInteger(n) || n < 1) { heightIn.value = String(cur.rung_height); return; }
    cur.rung_height = n;
    paint();
    commit();
  };
  paint();

  return {
    node: el("div", { class: "ladder-set" },
      el("label", { class: "row", style: "gap:8px;align-items:center" }, onoff,
        el("span", {}, `supervise ${words.on}`), state),
      el("div", { class: "row mt", style: "gap:8px;align-items:center" },
        el("span", { class: "muted small", style: "min-width:92px" }, "rung height"), heightIn,
        el("span", { class: "muted small" },
          "the top rung escalates to a PERSON, never to a further rung")),
      ceiling),
    get value() { return { ...cur }; },
  };
}

/**
 * BOTH controls as one panel, for a surface that SAVES ON COMMIT rather than through an accept
 * bar — a conversation (D216 (d)). `onPatch` receives the PATCH body to send, which is the whole
 * `{ladder: {...}}` block from the switch or one `{key: value}` from the intervals; the caller
 * does the request and the toasting, so this component still decides nothing about transport.
 *
 * Why a panel and not two mounts at the call site: the routine page puts the config half in its
 * Limits group and the tuning half in its Models group, because each saves with its own class of
 * field. A conversation has one panel and no accept bar, so the split would be invisible there —
 * while the LABELS still have to say which half is which, since that is the authority boundary.
 */
export function ladderPanel(detail, { onPatch } = {}) {
  // `subject: "replies"` is not cosmetic: this panel's ONLY home is a conversation, which has
  // replies and no runs of a routine, so the default wording asserts the wrong thing about what
  // the switch turns on.
  const sw = ladderSwitch(detail.ladder, { onCommit: (ladder) => onPatch?.({ ladder }),
                                           depthCeiling: detail.max_child_depth,
                                           subject: "replies" });
  const iv = ladderIntervals({ interval: detail.ladder_turn_interval,
                               turns: detail.oversight_turns },
                             { onCommit: (one) => onPatch?.(one) });
  return {
    // No class of its own: a NEW class a module mounts must be styled (the class contract is
    // pinned in the FAST stage) and both stylesheets sit at their size-ratchet ceilings. The
    // two children carry `ladder-set`, which is already styled.
    node: el("div", {}, sw.node, el("div", { class: "mt" }, iv.node)),
    get value() { return { ladder: sw.value, ...iv.value }; },
  };
}

/**
 * `ladder_turn_interval` + `oversight_turns` (tuning). `onCommit` receives one `{key: value}` at
 * a time, because the two land in tuning.yaml independently; `oversight_turns` commits `null`
 * when cleared, which is how the engine is told to derive it again.
 */
export function ladderIntervals({ interval, turns } = {}, { onCommit } = {}) {
  let n = Number.isInteger(interval) ? interval : 50;
  const intervalIn = el("input", { type: "number", min: String(MIN_TURNS), max: "200",
                                   step: "1", style: "width:110px", "data-ladder-interval": true,
                                   "data-nopersist": true, value: String(n) });
  // Wide enough for its PLACEHOLDER, not just its value: at 72px "derived" rendered as "deri",
  // which reads like a typo'd entry rather than an empty field with a derived default — seen in
  // the rendered page, invisible in the source.
  const turnsIn = el("input", { type: "number", min: String(MIN_TURNS), max: "200", step: "1",
                                style: "width:110px", placeholder: "auto",
                                "data-ladder-turns": true, "data-nopersist": true,
                                value: Number.isInteger(turns) ? String(turns) : "" });
  const turnsHint = el("div", { class: "muted small" });
  const intervalHint = el("div", { class: "muted small" });

  const paint = () => {
    intervalHint.textContent = `at most one rung every ${n} turns — a CEILING, not a metronome: `
      + "a repeated failure, an outcome claimed met, or the run asking pulls one forward";
    turnsHint.textContent = turnsIn.value
      ? `a rung gets ${turnsIn.value} turns of its own — the worker's budget is untouched`
      : `empty = derived from the interval: ${derivedTurns(n)} turns (n ÷ 2 + 1, floor ${MIN_TURNS})`;
  };
  intervalIn.onchange = () => {
    const v = parseInt(intervalIn.value, 10);
    if (!Number.isInteger(v) || v < MIN_TURNS) { intervalIn.value = String(n); return; }
    n = v;
    paint();
    onCommit?.({ ladder_turn_interval: n });
  };
  turnsIn.oninput = paint;
  turnsIn.onchange = () => {
    // 0, not null: the routine PATCH dumps with `exclude_none`, under which a null reads as
    // "not sent" and the knob would silently keep its old pinned value. 0 is the API's one
    // spelling of "derive it again" and is written as a removal from tuning.yaml.
    if (!turnsIn.value.trim()) { paint(); onCommit?.({ oversight_turns: 0 }); return; }
    const v = parseInt(turnsIn.value, 10);
    if (!Number.isInteger(v) || v < MIN_TURNS) { turnsIn.value = ""; paint(); return; }
    paint();
    onCommit?.({ oversight_turns: v });
  };
  paint();

  return {
    node: el("div", { class: "ladder-set" },
      el("div", { class: "row", style: "gap:8px;align-items:center" },
        el("span", { class: "muted small", style: "min-width:92px" }, "turn interval"),
        intervalIn, el("span", { class: "muted small" }, "turns")),
      intervalHint,
      el("div", { class: "row mt", style: "gap:8px;align-items:center" },
        el("span", { class: "muted small", style: "min-width:92px" }, "rung budget"), turnsIn,
        el("span", { class: "muted small" }, "turns")),
      turnsHint),
    get value() {
      const v = parseInt(turnsIn.value, 10);
      // 0 = derive it (see onchange): the same spelling the API takes.
      return { ladder_turn_interval: n, oversight_turns: Number.isInteger(v) ? v : 0 };
    },
  };
}
