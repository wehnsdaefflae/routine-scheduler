// The machine's own limits: its memory, when it suspends, how many screens it holds at once, and how
// old a suspended system may be before it starts afresh.

import { api } from "/static/data/api.js";
import { act, el } from "/static/lib/util.js";

const LIMITS = [
  { key: "machine_memory_mb", label: "memory (MB)", min: 1024,
    help: "what the machine takes from this host while it is awake; a change makes its next start a fresh one instead of a resume" },
  { key: "machine_idle_suspend_min", label: "suspend after (minutes)", min: 1,
    help: "how long nobody has to need it before it is suspended, which gives its memory back" },
  { key: "machine_max_screens", label: "screens at once", min: 1,
    help: "one more closes the screen unused for longest; while all are in use it is refused" },
  { key: "machine_fresh_boot_h", label: "fresh start after (hours)", min: 1,
    help: "a suspended system older than this is started new instead of resumed" },
];

/** The panel over `settings`, the answer of GET /api/settings/machine. */
export function limitsPanel(settings) {
  const save = el("button", { class: "btn small primary", type: "button", disabled: true }, "save");
  const rows = LIMITS.map(({ key, label, min, help }) => {
    const input = el("input", { type: "number", min: String(min), step: "1", style: "width:110px",
      value: String(settings[key]), "data-nopersist": "", "data-limit": key, oninput: () => paint() });
    return { key, min, input, node: el("div", { class: "row mach-limit" },
      el("label", { class: "field" }, el("span", {}, label), input), el("span", { class: "muted small" }, help)) };
  });
  let held = { ...settings };
  const valid = ({ input, min }) => Number.isInteger(Number(input.value)) && Number(input.value) >= min;
  const changed = () => rows.filter(({ key, input }) => Number(input.value) !== held[key]);
  const paint = () => { save.disabled = !changed().length || !rows.every(valid); };

  save.onclick = async () => {
    const body = Object.fromEntries(changed().map(({ key, input }) => [key, Number(input.value)]));
    const res = await act(save, () => api("/api/settings/machine", { method: "PUT", body }),
      "machine settings saved");
    if (res) held = { ...res.settings };
    paint();
  };
  return el("div", { class: "panel" }, ...rows.map((row) => row.node), el("div", { class: "row mt" }, save));
}
