// The routine's OWN gate check, `scripts/admit.py`, edited in place below its row. It is a file of
// the routine, not a setting: saving takes effect at once, outside the page's accept.

import { api } from "/static/data/api.js";
import { act, el } from "/static/lib/util.js";

const ADMIT = "scripts/admit.py";

const ADMIT_TEMPLATE = `"""Admission check for this routine: is there work for this fire?

net: none
secrets: (none)
fs: none
"""
import json
import sys

ctx = json.loads(sys.argv[1])     # {version, routine, run_id, reason}
work = True                       # decide here — and when unsure, say run
print(json.dumps({"version": 1, "decision": "run" if work else "skip",
                  "reason": "why, in one sentence"}))
`;

/** gateScript(slug) → node: a button that opens the script, or the template where there is none. */
export function gateScript(slug) {
  const box = el("div", { class: "gate-script" });
  const open = el("button", { class: "btn small", type: "button", onclick: edit }, `edit ${ADMIT}`);

  async function edit() {
    let content = ADMIT_TEMPLATE;
    try {
      ({ content } = await api(`/api/routines/${slug}/file?path=${encodeURIComponent(ADMIT)}`));
    } catch { /* no script yet: start from the template */ }
    const area = el("textarea", { class: "code", rows: "16", spellcheck: "false",
      "data-nopersist": true });
    area.value = content;
    const save = el("button", { class: "btn primary small", type: "button" }, `save ${ADMIT}`);
    save.onclick = () => act(save, async () => {
      const res = await api(`/api/routines/${slug}/file`, { method: "PUT",
        body: { path: ADMIT, content: area.value } });
      // while a run is active the write waits for its end, and a test now asks the old script
      box.replaceChildren(open, el("span", { class: "muted small" }, res?.queued
        ? ` ${ADMIT} is written when the active run ends — test the gate after that`
        : ` saved ${ADMIT} — test the gate to see its answer`));
    });
    box.replaceChildren(area, el("div", { class: "row mt", style: "gap:8px" }, save,
      el("button", { class: "btn small", type: "button",
        onclick: () => box.replaceChildren(open) }, "close")));
  }

  box.append(open, el("span", { class: "faint small", style: "margin-left:8px" },
    "the routine's own predicate: it receives the fire as JSON and prints ",
    el("code", {}, '{"version": 1, "decision": "run"|"skip", "reason": "…"}'),
    " and nothing else — extra keys are refused as hard as missing ones, so diagnostics go "
    + "on stderr. It runs in the routine's sandbox with only what its header declares; a "
    + "script that fails ADMITS the fire unjudged, never a skip. Saving the script is "
    + "immediate — it is a file of the routine, not a setting."));
  return box;
}
