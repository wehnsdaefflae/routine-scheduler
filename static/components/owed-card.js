// The Decisions page's OWED-TO-YOU card — an obligation a routine carries whose next move is the
// operator's: its last run left it unmet with `b<n> waits on operator: do: <his act>; why: …`
// (engine/finish/accounting.py), and the daily owed-work sweep filed this card (daemon/watches/owed_watch.py).
// Three decisions, executed by web/pending/api_owed_obligation.py: it is DONE, DROP it (no longer
// wanted), or STILL WANTED (he will act; the next card waits a week). The first two close the
// obligation on his word — the routine is told in its inbox — so no run has to.

import { api } from "/static/api.js";
import { handleBandFailure } from "/static/components/vanished-row.js";
import { el, toast, when } from "/static/util.js";

export const OWED = "owed-obligation";

// The run's account of what waits on him is `do: <his act>; why: <context>`
// (engine/finish/accounting.py), so the card leads with the instruction and gives the why its own line.
function actLines(remains) {
  if (!remains) return [];
  const [act, why] = remains.replace(/^\s*do\s*:\s*/i, "").split(/;\s*why\s*:\s*/i, 2);
  return [el("div", { class: "small mt" }, el("strong", {}, "what to do: "), act),
    why ? el("div", { class: "small faint" }, `why: ${why}`) : null];
}

export function owedRow(rec, { reload, onChanged } = {}) {
  const f = rec.fields || {};
  const note = el("input", { class: "small", placeholder: "note to the routine (optional)",
    "aria-label": "note to the routine" });
  const buttons = [["met", "it's done", "primary"], ["drop", "drop it", ""],
    ["keep", "still wanted", "ghost"]].map(([choice, label, tone]) =>
    el("button", { class: `btn small ${tone}`.trim(), "data-choice": choice }, label));
  const act = async (choice, said) => {
    for (const b of buttons) b.disabled = true;
    try {
      await api(`/api/pending-creations/${rec.id}/materialize`,
        { method: "POST", body: { choice, note: note.value.trim() } });
      toast(said, 5000); await reload?.(); onChanged?.();
    } catch (err) {
      // D324's one guard: a 404 means the row left the store, so the band reloads and this card
      // goes instead of handing back a click the route can only refuse.
      if (await handleBandFailure(err, { what: "that obligation", reload, onChanged })) return;
      for (const b of buttons) b.disabled = false;
    }
  };
  const said = { met: "marked done", drop: "dropped", keep: "kept — the card returns in a week" };
  for (const b of buttons) b.onclick = () => act(b.dataset.choice, `${f.id} ${said[b.dataset.choice]}`);
  return el("div", { class: "card mt", "data-owed": `${f.routine}/${f.id}` },
    el("div", { class: "row", style: "gap:10px;align-items:center;flex-wrap:wrap" },
      el("span", {}, el("a", { href: `#/routine/${f.routine}` }, f.routine), " · ",
        el("strong", {}, f.id || "?"), ` · asked ${f.since || "?"}, ${f.days} days`),
      el("span", { style: "margin-left:auto" }), ...buttons),
    el("div", { class: "small mt" }, f.text || ""),
    ...actLines(f.remains),
    el("div", { class: "row mt", style: "gap:8px;align-items:center" }, note,
      el("span", { class: "faint small" }, `waiting on you since ${f.waits_since || "?"} · `,
        when(rec.created_at))));
}
