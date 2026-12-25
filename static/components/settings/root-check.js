// The root command check: which calls of a run holding a root login the decision model rates before
// they run (`rsched/permissions/rootmodes.py`). A risky call's own card offers the same three modes.

import { el, toast, toastError } from "/static/lib/util.js";

const MODES = { remote: "remote commands only", any: "every tool call", off: "off" };

/** The mode's select. `onChange(mode)` reports to a caller that keeps a draft; `onSave(mode)` writes
 *  at once, and a refused write puts the select back on the mode still held. */
export function rootCheckControl(value, { onChange, onSave } = {}) {
  let held = value || "remote";
  const select = el("select", { "data-root-check": "" }, Object.entries(MODES).map(
    ([mode, label]) => el("option", { value: mode, selected: mode === held }, label)));
  if (onChange) select.addEventListener("change", () => onChange(select.value));
  if (onSave) select.addEventListener("change", async () => {
    const mode = select.value;
    try {
      await onSave(mode);
      held = mode;
      toast(`root command check: ${MODES[mode]}`);
    } catch (err) {
      select.value = held;
      toastError(err);
    }
  });
  return el("div", {},
    el("label", { class: "row", style: "gap:8px" },
      el("span", { class: "small" }, "check before running"), select),
    el("div", { class: "muted small", style: "margin-top:4px" },
      "Applies while this holds a machine whose login has root rights (marked ",
      el("strong", {}, "root"), " in the machine list). Each checked call goes to the decision ",
      "model with the five calls before it; a risky one waits for your approval, which can also ",
      "change this setting for that run or from now on."));
}
