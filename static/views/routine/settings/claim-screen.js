// The CLAIM SCREEN: whether the decision model may answer for the prose judge at this routine's
// finishes, and what the measurement behind it says now. The setting only allows it: the engine
// follows the measurement at every finish, so a setting that is on while the measurement admits
// nobody is shown as exactly that, never as plain "on".

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";
import { fieldBlock } from "/static/components/settings/field.js";

/** The measurement in a few words. `m` is the answer of GET …/claim-screen. */
function measured(m) {
  if (!m.readable) return "the measurement could not be read";
  const disagreed = m.compared - m.agreed;
  if (disagreed) return `${disagreed} of ${m.compared} disagreed`;
  if (m.compared < m.needed) return `${m.compared} of ${m.needed} needed`;
  return `${m.agreed} of ${m.compared} claims agree`;
}

/** `[chip class, chip word, sentence]` for the SAVED setting `on` under the measurement `m`. */
function standing(on, m) {
  if (!on) return ["disabled", "off", `${measured(m)} — the prose judge runs`];
  if (!m.decision_model) {
    return ["paused", "on, not in effect", "no decision model is configured — the prose judge runs"];
  }
  if (!m.admits) return ["paused", "on, not in effect", `${measured(m)} — the prose judge runs`];
  return ["ok", "in effect", `${measured(m)} — ${m.decision_model} may answer for the prose judge`];
}

/** The switch and the line under it. This is the one reader of the measurement: it reads again when
 *  an accept landed (the decision model may have moved) and when a run finished (it adds pairs). */
export function claimScreen({ slug, form, onDetail, onRunFinished, addDisposer }) {
  const field = fieldBlock(form, "screen_claims", (value, set) => {
    const box = el("input", { type: "checkbox", checked: value === true, "data-screen-claims": "",
      onchange: () => set(box.checked) });
    return el("label", { class: "row", style: "gap:8px" }, box,
      el("span", {}, "claims may be screened — the decision model may answer in place of the prose judge"));
  });
  const line = el("div", { class: "row small mt", "data-claim-screen": "" });
  const reads = newestRead();
  let answer = null;                 // the newest measurement read, or null before the first
  let failed = false;

  function paint() {
    if (failed || !answer) {
      line.replaceChildren(el("span", { class: "muted" },
        failed ? "the measurement could not be loaded" : "reading the measurement…"));
      return;
    }
    const [tone, word, sentence] = standing(form.saved("screen_claims") === true, answer);
    line.replaceChildren(el("span", { class: `chip ${tone}` }, word),
                         el("span", { class: "muted" }, sentence));
  }
  async function load() {
    const isNewest = reads.begin();
    let next = null;
    try { next = await api(`/api/routines/${slug}/claim-screen`); } catch { /* said by paint */ }
    if (!isNewest()) return;
    failed = !next;
    answer = next;
    paint();
  }

  form.subscribe(paint);
  onDetail(load);
  onRunFinished(load);
  addDisposer(reads.dispose);
  paint();
  load();
  return el("div", {}, field.node, line);
}
