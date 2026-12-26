// What a model or a reasoning effort is picked with. The two are separate settings: an effort belongs
// to the ROLE a model is used in, never to the catalog entry, and the server owns the levels
// (`effort_levels` in the settings, routine and conversation payloads).

import { fmtNum } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

/** One <option> for a catalog model: its name with its context window, disabled with the reason when
 *  the harness cannot run in that window. `w` is the server's window record for the model
 *  (`catalog_meta[name]`, or `window` in /api/settings/models); without it, the bare name. */
export function modelOption(name, w, extra = {}) {
  const label = !w?.context_tokens ? name
    : `${name} · ${fmtNum(w.context_tokens)} ctx${w.fit === "tight" ? " · tight window" : ""}`;
  const attrs = { value: name, ...extra };
  if (w?.fit === "impossible") {
    attrs.disabled = true;
    attrs.title = "window too small for the harness — its max output tokens alone fill the context window";
  } else if (w?.fit === "tight") {
    attrs.title = "small input budget — expect heavy compaction on long replies";
  }
  return el("option", attrs, label);
}

/** The <option> that keeps a stored name its catalog no longer lists on offer — marked, selected — or
 *  null when `names` has it or nothing is stored. Without it a select falls back to its blank option:
 *  the page would name a default that is not in force, and the next save would write it. */
export function uncatalogedOption(stored, names, why = "not in the catalog") {
  return !stored || names.includes(stored) ? null
    : el("option", { value: stored, selected: true }, `${stored} — ${why}`);
}

/** The <option>s of `levels` — for a select drawn before its levels were read. */
export function effortOptions(levels = []) {
  return levels.map((level) => el("option", { value: level }, level));
}

/** A reasoning-effort <select> on `current`. `blank` words what an unset effort means HERE (the
 *  provider's default, the system's, "keep"); `attrs` go on the select. A stored level the server
 *  no longer lists stays selected and marked, so a save cannot drop it unseen. */
export function effortSelect(levels = [], current = "", { blank = "provider default", ...attrs } = {}) {
  const sel = el("select", attrs, el("option", { value: "" }, blank), effortOptions(levels));
  if (current && !levels.includes(current)) {
    sel.append(el("option", { value: current }, `${current} (unknown)`));
  }
  sel.value = current || "";
  return sel;
}
