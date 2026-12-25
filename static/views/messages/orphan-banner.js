// The Messages page's banner of LOST WORK: the ways work leaves the ledger without becoming an open
// item anywhere (readmodels/items/lost_work.py). It stands above the list because no filter below can
// show any of them. It surfaces and never judges; a person decides.

import { refHref } from "/static/components/ui/ref-links.js";
import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { act, el, toast } from "/static/lib/util.js";

// `[kind, heading, card(row, reload)]`. Each group takes its OWN kind, so one the server adds later
// is left out until it has a card here, rather than drawn by a card that does not fit it.
const GROUPS = [
  ["deferral", "deferred, then lost — a carrier item closed without delivering these",
    deferralCard],
  ["undelivered", "addressed, never delivered — the target has no message for these and never will",
    undeliveredCard],
  ["prose-closure",
    "claimed closed in prose, still open — a settled report said it disposed of these",
    proseClosureCard],
  ["unrecorded-order", "decided, never recorded — designs.md orders no item row carries",
    orderCard],
];

/** The banner: read on creation, hidden while there is nothing to say. */
export function orphanBanner() {
  const box = el("div", { hidden: true });
  const reads = newestRead();

  async function load() {
    const isNewest = reads.begin();
    let rows;
    try { rows = await api("/api/items/orphans"); } catch { return; }
    if (!isNewest()) return;
    box.hidden = !rows.length;
    box.replaceChildren(...GROUPS.flatMap(([kind, heading, card]) => {
      const mine = rows.filter((row) => row.kind === kind);
      return mine.length ? [group(heading, mine.map((row) => card(row, load)))] : [];
    }));
  }

  load();
  return box;
}

function group(heading, cards) {
  return el("div", {},
    el("div", { class: "q-group-head" },
      el("span", {}, heading),
      el("span", { class: "q-group-count" }, String(cards.length))),
    cards);
}

function deferralCard(row) {
  return el("div", { class: "card mt" },
    el("div", {}, el("strong", {}, row.source_ids.join(", ")),
      " was deferred into ", el("a", { href: refHref(row.carrier) }, row.carrier),
      `, which closed ${row.carrier_status} without naming it.`),
    el("div", { class: "faint small mt" }, row.promise));
}

function undeliveredCard(row, reload) {
  return el("div", { class: "card mt" },
    el("div", { class: "row",
      style: "justify-content:space-between;gap:8px;align-items:flex-start" },
      el("div", {}, el("strong", {}, row.id), " from ", el("span", { class: "mono" }, row.from),
        " is addressed to ", el("span", { class: "mono" }, row.target),
        row.target_installed ? ", whose inbox holds no message for it."
          : ", which is not a routine on this instance."),
      discardButton(row.id, reload)),
    el("div", { class: "prose mt" }, row.title));
}

/** Clearing is all that can be done with an undelivered report: no run has a message to drain. */
function discardButton(id, reload) {
  const btn = el("button", { class: "btn small ghost",
    title: "discard this orphan — marks it dropped, off the banner and out of the backlog" },
    "discard");
  btn.onclick = () => act(btn, async () => {
    await api(`/api/items/orphans/${encodeURIComponent(id)}/discard`, { method: "POST" });
    toast(`${id} discarded — dropped from the backlog`);
    await reload();
  });
  return btn;
}

/** A row some report's words claim to have closed while its fields name none of it. The claim is
 *  quoted for the reader to judge, and the owner named: only the routine a row was delivered to can
 *  settle it. */
function proseClosureCard(row) {
  return el("div", { class: "card mt" },
    el("div", {}, el("a", { href: refHref(row.id) }, el("strong", {}, row.id)),
      " is still open: ", el("a", { href: refHref(row.claimed_by) }, row.claimed_by),
      " reads settled and its words say it disposed of this row, while its fields name none of it",
      row.owner ? el("span", {}, " — only ", el("span", { class: "mono" }, row.owner),
        " can settle it.") : "."),
    el("div", { class: "prose mt" }, row.title),
    el("div", { class: "faint small mt" }, `claimed by ${row.claimed_by}: “${row.claim}”`));
}

/** An order in docs/designs.md. Nothing to click: self-audit records it by quoting its heading. */
function orderCard(row) {
  return el("div", { class: "card mt" },
    el("div", { class: "prose" }, row.heading),
    el("div", { class: "faint small mt" }, "docs/designs.md — no item row quotes this order"));
}
