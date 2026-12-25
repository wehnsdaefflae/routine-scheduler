// The Decisions page's LIBRARY-DRIFT card — a library commit newly BLOCKS a routine's setup
// (daemon/watches/library_drift.py). Nothing to materialize: a drift record is a NOTICE. It links to the
// routine whose setup the change broke (where the surface panel shows the same row with its fix)
// and is dismissed once seen — a dismissal is not a re-notify loop.
//
// ONE LIBRARY COMMIT IS ONE EVENT, however many permissions it took away. The watcher files one
// record per GAP, so a commit that cost a routine two capabilities produced two cards with the
// same routine, the same commit and the same "what broke" — and the reader had to notice they
// were one thing. Grouped by routine + commit, the card says "lost 2" and lists both; dismissing
// it settles every record it stands for, which is what the reader means.
//
// Its own module because every other card on this band already is one, and because `pending.js`
// reached the size bar: the band's job is deciding WHICH cards to render, and one card's shape is
// read and changed separately from that. The grouping travels with the card it groups for.

import { api } from "/static/data/api.js";
import { handleBandFailure } from "/static/views/decisions/vanished-row.js";
import { el, when } from "/static/lib/util.js";

export const DRIFT = "library-drift";

/** The drift records grouped into the cards they will become: one per routine + commit. */
export function driftGroups(recs) {
  const by = new Map();
  for (const rec of recs) {
    const key = `${rec.routine}\u0000${(rec.fields || {}).head || ""}`;
    if (!by.has(key)) by.set(key, []);
    by.get(key).push(rec);
  }
  return [...by.values()];
}

/** One drift card for a `group` of records the watcher filed for the same commit.
 *
 * `details` is the band's own per-record diagnosis renderer, passed in because the band owns how
 * a record is explained; `reload` re-reads the band after a dismissal.
 */
export function driftCard(group, { details, reload, onChanged } = {}) {
  const first = group[0];
  const seen = el("button", { class: "btn small" },
    group.length > 1 ? `dismiss all ${group.length}` : "dismiss");
  seen.onclick = async () => {
    seen.disabled = true;
    try {
      for (const rec of group) {
        await api(`/api/pending-creations/${rec.id}/discard`,
          { method: "POST", body: { reason: "drift acknowledged" } });
      }
      await reload?.(); onChanged?.();
    } catch (err) {
      // A record dismissed in another tab 404s here, possibly part-way through the group —
      // reloading is right either way, since the band then shows exactly what is left.
      if (await handleBandFailure(err, { what: "that notice", reload, onChanged })) return;
      seen.disabled = false;
    }
  };
  const lost = group.map((rec) => (rec.fields || {}).node?.id
    || (rec.fields || {}).entity || "?");
  const head = String((first.fields || {}).head || "").slice(0, 8);
  return el("div", { class: "card mt", "data-drift": first.id,
                     "data-drift-count": String(group.length) },
    el("div", { class: "row", style: "gap:10px;align-items:center" },
      el("span", {}, el("strong", {}, first.routine || "?"),
        ` lost ${lost.length} `, lost.length === 1 ? "permission" : "permissions",
        // "after <head>" read as "<head> did this" — the whole F604 complaint. The header says
        // WHERE the gaps were found; each gap's own trigger is in its details, because one card
        // can group gaps that different commits opened.
        head ? ` · found at library ${head}` : ""),
      el("span", { style: "margin-left:auto" }),
      el("a", { class: "btn small primary", href: `#/routine/${first.routine}` },
        "open the routine"),
      seen),
    el("div", { class: "row", style: "gap:6px;flex-wrap:wrap" },
      ...lost.map((id) => el("code", { class: "small" }, id))),
    el("div", { class: "faint small" }, "found by the library watcher · ", when(first.created_at)),
    // One gap: the diagnosis is the card. Several: each is named and folded.
    ...group.map((rec) => details(rec, group.length === 1)));
}
