// The deliberation slider: how much of the model's thinking lands on paper, as against `effort`,
// which is spent and gone. Four named stops, because each is a contract of its own
// (`engine/prompt/deliberation.py` words what the model reads).

import { el } from "/static/lib/util.js";

const LEVELS = ["terse", "standard", "deliberate", "think-on-paper"];
const HINTS = {
  "terse": "one clause per step — for cheap, mechanical routines",
  "standard": "finding first; 2-3 sentences at decisions",
  "deliberate": "adds the context behind each step, incl. knowledge beyond the run",
  "think-on-paper": "writes deliberation to state/notes.md before decisions (~1 extra turn each)",
};

/** Returns `{ node, value, set(level) }`. It paints while dragged and calls `onCommit(level)` on
 *  release; what a commit means is the caller's. `set` moves it without committing. */
export function deliberationControl(initial, { onCommit } = {}) {
  const name = el("span", { class: "ref-tag", style: "min-width:104px;text-align:center" });
  const hint = el("div", { class: "muted small", style: "margin-top:3px" });
  const range = el("input", { type: "range", min: 0, max: LEVELS.length - 1, step: 1,
                              value: Math.max(0, LEVELS.indexOf(initial)), style: "width:150px",
                              "data-nopersist": true, title: "deliberation level" });
  const level = () => LEVELS[+range.value];
  const paint = () => {
    name.textContent = level();
    hint.textContent = HINTS[level()];
  };
  range.oninput = paint;
  range.onchange = () => onCommit?.(level());
  paint();
  return {
    node: el("div", { class: "delib" },
      el("div", { class: "row", style: "gap:9px;align-items:center" }, range, name), hint),
    get value() { return level(); },
    set(next) {
      if (!LEVELS.includes(next)) return;
      range.value = String(LEVELS.indexOf(next));
      paint();
    },
  };
}
