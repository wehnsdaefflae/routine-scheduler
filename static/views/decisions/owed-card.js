// An obligation a routine carries whose next move is the operator's. Three decisions: it is done,
// drop it, or still wanted (the next card waits a week). The first two close the obligation on the
// operator's word, and the routine is told.

import { api } from "/static/data/api.js";
import { bandAction, cardHead } from "/static/views/decisions/band-card.js";
import { el, toast, when } from "/static/lib/util.js";

export const OWED = "owed-obligation";

//: The decisions: [value the route takes, button label, tone, what the toast says].
const CHOICES = [
  ["met", "it's done", "primary", "marked done"],
  ["drop", "drop it", "", "dropped"],
  ["keep", "still wanted", "ghost", "kept — the card returns in a week"],
];

/** The run writes what waits as `do: <act>; why: <context>`: the act leads, the why has its line. */
function actLines(remains) {
  if (!remains) return [];
  const [todo, why] = remains.replace(/^\s*do\s*:\s*/i, "").split(/;\s*why\s*:\s*/i, 2);
  return [el("div", { class: "small mt" }, el("strong", {}, "what to do: "), todo),
    why ? el("div", { class: "small faint" }, `why: ${why}`) : null];
}

export function owedCard(rec, band) {
  const f = rec.fields || {};
  const note = el("input", { class: "small", placeholder: "note to the routine (optional)",
    "aria-label": "note to the routine" });
  const buttons = CHOICES.map(([choice, label, tone, said]) => {
    const b = el("button", { class: `btn small ${tone}`.trim(), "data-choice": choice }, label);
    b.onclick = () => bandAction(buttons, async () => {
      await api(`/api/pending-creations/${rec.id}/materialize`,
        { method: "POST", body: { choice, note: note.value.trim() } });
      toast(`${f.id} ${said}`, 5000);
    }, { ...band, gone: "that obligation" });
    return b;
  });
  return el("div", { class: "card mt", "data-owed": `${f.routine}/${f.id}` },
    cardHead([el("a", { href: `#/routine/${f.routine}` }, f.routine), " · ",
              el("strong", {}, f.id || "?"), ` · asked ${f.since || "?"}, ${f.days} days`],
      ...buttons),
    el("div", { class: "small mt" }, f.text || ""),
    ...actLines(f.remains),
    el("div", { class: "row mt", style: "gap:8px;align-items:center" }, note,
      el("span", { class: "faint small" }, `waiting on you since ${f.waits_since || "?"} · `,
        when(rec.created_at))));
}
