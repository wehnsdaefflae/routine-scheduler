// The Decisions page's PENDING bands: records a run or the daemon filed that wait on the operator
// and are not questions. Each kind has its band here and its card in its own module; a record of
// any other kind is a queued creation.

import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { el, groupHead } from "/static/lib/util.js";
import { creationCard } from "/static/views/decisions/creation-card.js";
import { DRIFT, driftCard, driftGroups } from "/static/views/decisions/drift-card.js";
import { GOAL, goalCard } from "/static/views/decisions/goal-card.js";
import { OWED, owedCard } from "/static/views/decisions/owed-card.js";
import { RECIPE, recipeCard } from "/static/views/decisions/recipe-card.js";
import { UNOWNED, unownedCard } from "/static/views/decisions/unowned-card.js";

//: Top to bottom. Finished routines lead: theirs is the only subject that has already changed.
//: `group` turns the band's records into what each card is given (default: one record).
const BANDS = [
  { kind: GOAL, noun: "Finished", card: goalCard,
    explain: "these routines reached their finish line and have stopped running" },
  { kind: OWED, noun: "Owed to you", card: owedCard,
    explain: "a routine's obligation whose next move is yours" },
  { kind: UNOWNED, noun: "Unowned work", card: unownedCard,
    explain: "nobody would act on these — give each an owner or close it" },
  { kind: RECIPE, noun: "Recipe revisions", card: recipeCard,
    explain: "a run proposed a change to its own recipe at its finish; applying resumes it with "
      + "the recipe writable" },
  { kind: null, noun: "Queued creations", card: creationCard,
    explain: "a run proposed these; nothing exists until you approve" },
  { kind: DRIFT, noun: "Library drift", card: driftCard, group: driftGroups,
    explain: "a library change broke a routine that holds it; the fix is on the routine" },
];
const OWN_BAND = new Set(BANDS.map((band) => band.kind));

/** The bands as one node, hidden while nothing is pending. `onChanged` runs after a card was
 *  decided; `destroy()` is the page's teardown, after which no read paints. */
export function pendingBands({ onChanged }) {
  const node = el("div", { class: "mt", hidden: true });
  const reads = newestRead();

  async function load() {
    const isNewest = reads.begin();
    let recs = [];
    try { recs = await api("/api/pending-creations"); } catch { /* no list: no bands */ }
    if (!isNewest()) return;
    node.hidden = !recs.length;
    node.replaceChildren(...BANDS.flatMap(({ kind, noun, explain, card, group = (r) => r }) => {
      const mine = recs.filter((r) => (OWN_BAND.has(r.kind) ? r.kind : null) === kind);
      const cards = group(mine).map((item) => card(item, { reload: load, onChanged }));
      return cards.length ? [el("div", {}, groupHead(noun, cards.length, explain), ...cards)] : [];
    }));
  }

  load();
  return { node, destroy: () => reads.dispose() };
}
