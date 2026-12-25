// A library commit newly blocks a routine's setup. The record is a NOTICE: the fix is on the
// routine, so the card links there and is dismissed once seen.
//
// One library commit is one event, however many permissions it took away: the watcher files a
// record per gap, and the card stands for all of one routine's gaps from one commit.

import { api } from "/static/data/api.js";
import { bandAction, cardFold, cardHead } from "/static/views/decisions/band-card.js";
import { plural } from "/static/lib/format.js";
import { el, when } from "/static/lib/util.js";

export const DRIFT = "library-drift";

const lostId = (rec) => rec.fields?.node?.id || rec.fields?.entity || "?";
const commit = (rec) => String(rec.fields?.head || "").slice(0, 8);

/** The records grouped into the cards they become: one per routine and commit. */
export function driftGroups(recs) {
  const by = new Map();
  for (const rec of recs) {
    const key = `${rec.routine}\u0000${rec.fields?.head || ""}`;
    if (!by.has(key)) by.set(key, []);
    by.get(key).push(rec);
  }
  return [...by.values()];
}

/** Why one gap opened. `trigger` names the commit that touched the files the gap is about, or says
 *  the cause is not known; `reask` says why a gap already answered is back. */
function diagnosis(rec, alone) {
  const f = rec.fields || {};
  const node = f.node || {};
  return cardFold(alone ? "what broke" : `what broke · ${node.id || ""}`, alone,
    el("div", {}, node.why || rec.summary || ""),
    node.effect ? el("div", { class: "faint mt" }, node.effect) : null,
    el("div", { class: "faint mt" }, f.trigger || `found at library commit ${commit(rec)}`),
    f.reask ? el("div", { class: "mt", "data-reask": "" }, f.reask) : null);
}

/** The card for one group. Dismissing it settles every record it stands for. */
export function driftCard(group, band) {
  const [first] = group;
  const seen = el("button", { class: "btn small" },
    group.length > 1 ? `dismiss all ${group.length}` : "dismiss");
  seen.onclick = () => bandAction([seen], async () => {
    for (const rec of group) {
      await api(`/api/pending-creations/${rec.id}/discard`,
        { method: "POST", body: { reason: "drift acknowledged" } });
    }
  }, { ...band, gone: "that notice" });
  return el("div", { class: "card mt", "data-drift": first.id,
                     "data-drift-count": String(group.length) },
    // the commit is where the gaps were FOUND; what opened each one is in its own diagnosis
    cardHead([el("strong", {}, first.routine || "?"), ` lost ${plural(group.length, "permission")}`,
              commit(first) ? ` · found at library ${commit(first)}` : ""],
      el("a", { class: "btn small primary", href: `#/routine/${first.routine}` },
        "open the routine"), seen),
    el("div", { class: "row", style: "gap:6px;flex-wrap:wrap" },
      ...group.map((rec) => el("code", { class: "small" }, lostId(rec)))),
    el("div", { class: "faint small" }, "found by the library watcher · ", when(first.created_at)),
    ...group.map((rec) => diagnosis(rec, group.length === 1)));
}
