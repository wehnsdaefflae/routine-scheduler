// The Messages page: what the routines told you — every finish SUMMARY — and the maintenance index
// behind it: every finding, decision and report, with its status, origin and what addressed it
// (docs/items.md). Every reference to an item anywhere in the console lands on its card here.
//
// A decision is ANSWERED on the Decisions page; here it is a read-only card. One routine's own
// messages are on that routine's page.

import { focusRef, linkifyRefs } from "/static/components/ui/ref-links.js";
import { api } from "/static/data/api.js";
import { newestRead } from "/static/lib/latest.js";
import { setQuery } from "/static/lib/router.js";
import { act, el, emptyState, skeleton, toast } from "/static/lib/util.js";
import { changelogFold, lastPass } from "/static/views/messages/audit-record.js";
import { ACTIVE, messagesFilters } from "/static/views/messages/filters.js";
import { itemCard } from "/static/views/messages/item-card.js";
import { orphanBanner } from "/static/views/messages/orphan-banner.js";
import { messagesPanels } from "/static/views/messages/panels.js";
import { queuedByItem, waitingQueue } from "/static/views/messages/waiting-queue.js";

/** The filters an address asks for. The page opens on the summaries still unread; `all` is the
 *  explicit "no filter", so an emptied one survives a reload. A `focus` address exists to show THAT
 *  card, whatever its type, its status or the report that took it over, so it starts unfiltered. */
function filtersFrom(query) {
  const asked = (value, fallback) => (value ? (value === "all" ? "" : value) : fallback);
  return {
    type: asked(query.type, query.focus ? "" : "summary"),
    status: asked(query.status, query.focus ? "" : ACTIVE),
    routine: query.routine || "", owner: query.owner || "", search: query.search || "",
    purpose: query.purpose || "",
    folded: query.focus || query.folded === "1" ? "1" : "",
  };
}

export async function render(view, query = {}) {
  const filters = filtersFrom(query);
  const syncURL = () => setQuery({ ...filters, status: filters.status || "all",
                                   type: filters.type || "all", focus: query.focus || "" });
  const reads = newestRead();

  // Offered over the summaries alone: a maintenance item is settled by work, not by being read.
  const sweepBtn = el("button", { class: "btn small", hidden: true }, "✓ mark all read");
  sweepBtn.onclick = () => act(sweepBtn, async () => {
    const { marked } = await api("/api/items/read-all", { method: "POST", body: {} });
    toast(marked ? `${marked} marked read` : "nothing left to mark");
    await load();
  });
  const header = el("div", {});
  const bar = messagesFilters({ filters, onChange: () => { syncURL(); load(); } });
  const queue = waitingQueue({ reload: load });
  const panels = messagesPanels();
  const body = el("div", {}, skeleton());
  view.append(el("div", { class: "page-head" },
    el("div", {},
      el("h1", {}, "Messages"),
      el("div", { class: "sub" },
        "what your routines told you, and the findings, decisions and reports behind it")),
    el("div", { class: "row" }, sweepBtn,
      el("button", { class: "btn small", onclick: () => load() }, "↻ refresh"))),
    header, orphanBanner(), ...panels.nodes, bar.node, body);

  async function load() {
    const isNewest = reads.begin();
    const asked = new URLSearchParams(Object.entries(filters).filter(([, v]) => v));
    let data;
    try { data = await api(`/api/items?${asked}`); }
    catch (err) {
      if (isNewest()) body.replaceChildren(emptyState("✕", "Couldn't load the items", err.message));
      return;
    }
    if (!isNewest()) return;
    sweepBtn.hidden = filters.type !== "summary";
    bar.render(data);
    header.replaceChildren(...lastPass(data));
    body.replaceChildren(...[queue.section(data.queued, data.routine), ...itemList(data, queue, load),
      changelogFold(data.changelog)].filter(Boolean));
    linkifyRefs(body);
    linkifyRefs(header);
  }

  await load();
  if (query.focus && view.isConnected) focusRef(String(query.focus));
  return () => { reads.dispose(); bar.dispose(); queue.dispose(); panels.dispose(); };
}

/** The heading and one card per item, each with the writes its type allows. */
function itemList(data, queue, reload) {
  const { items, total } = data;
  const heading = el("h2", {},
    `Items · ${items.length}${total > items.length ? ` of ${total}` : ""}`);
  if (!items.length) {
    return [heading, emptyState("▢", "Nothing matches these filters",
      "Clear the type / status / routine filters above.")];
  }
  const queuedFor = queuedByItem(data.queued);
  const answered = new Set(data.answered_decisions);
  return [heading, ...items.map((item) => {
    const queued = queuedFor(item);
    return itemCard(item, {
      queued, answered: answered.has(item.id),
      onRead: async (read) => {
        await api(`/api/items/${item.id}/read`, { method: "POST", body: { read } });
        await reload();
      },
      onComment: (text) => queue.comment(item.id, text, queued),
      onWithdraw: () => queue.withdraw(queued.id),
    });
  })];
}
