// The conversation list: its read, its search and tag filter, its one-line rows and the one hover card
// they share. It knows which conversations exist, nothing about the one being read.

import { api } from "/static/data/api.js";
import { relTime } from "/static/lib/format.js";
import { newestRead } from "/static/lib/latest.js";
import { el, emptyState } from "/static/lib/util.js";

const HOVER_LINGER_MS = 120;

/** The shared hover card, created in `view` on first use: a row stays one line, and its snippet, tags
 *  and state appear beside it. */
function hoverCard(view) {
  let card = null;
  let timer = 0;
  const hide = () => { clearTimeout(timer); if (card) card.hidden = true; };
  return {
    hide,
    hideSoon() { timer = setTimeout(hide, HOVER_LINGER_MS); },
    show(row, it) {
      if (!card) {
        card = el("div", { class: "conv-hover", hidden: true });
        view.append(card);
      }
      clearTimeout(timer);
      const when = it.updated ? relTime(it.updated) : "no replies yet";
      card.replaceChildren(...[
        el("div", { class: "conv-hover-title" }, it.title || it.slug),
        el("div", { class: "faint small" },
          `${it.state} · ${when}${it.turns ? ` · ${it.turns} turns` : ""}`),
        it.snippet ? el("div", { class: "conv-hover-snippet" }, it.snippet) : null,
        it.tags?.length ? el("div", { class: "conv-hover-tags" },
          ...it.tags.map((t) => el("span", { class: "tag" }, t))) : null,
        it.question ? el("div", { class: "small", style: "color:var(--warn)" },
          "❓ waiting for you") : null,
      ].filter(Boolean));
      card.hidden = false;
      const r = row.getBoundingClientRect();
      card.style.left = Math.min(r.right + 8, window.innerWidth - 300) + "px";
      card.style.top = Math.min(r.top, window.innerHeight - card.offsetHeight - 12) + "px";
    },
  };
}

function listRow(it, { current, hover }) {
  const row = el("a", { class: `conv-item${it.slug === current ? " on" : ""}`,
    href: `#/conversations/${it.slug}` },
    el("span", { class: `dot ${it.state}`, role: "img", title: it.state,
      "aria-label": `state: ${it.state}` }),
    el("span", { class: "conv-title" }, it.title || it.slug),
    it.question ? el("span", { class: "conv-q", title: "waiting for you" }, "❓") : null,
    el("span", { class: "conv-when" }, relTime(it.updated)));
  row.addEventListener("mouseenter", () => hover.show(row, it));
  row.addEventListener("mouseleave", hover.hideSoon);
  return row;
}

/** Mount the list into `host`, `current` being the open conversation's slug. Returns `load()`, which
 *  re-reads and repaints; `rows()`, the rows as last read; and `dispose()`. */
export function createConversationList(host, { view, current }) {
  const sideList = el("div", { class: "conv-list" });
  const tagSel = el("select", { class: "conv-tagsel", "data-nopersist": "", title: "filter by tag" });
  const search = el("input", { type: "search", placeholder: "search…" });
  const newBtn = el("a", { class: "btn primary small", href: "#/conversations" }, "+ new");
  host.append(el("div", { class: "row", style: "gap:6px" }, search, newBtn),
              el("div", { class: "row", style: "gap:6px" }, tagSel), sideList);

  const hover = hoverCard(view);
  // a timer, run events, a rename and a tag edit all reload: only the newest read paints
  const reads = newestRead();
  let items = [];
  let activeTag = "";

  function paint() {
    const q = search.value.trim().toLowerCase();
    const tags = [...new Set(items.flatMap((i) => i.tags || []))].sort();
    tagSel.replaceChildren(
      el("option", { value: "" }, "all tags"),
      ...tags.map((t) => el("option",
        { value: t, ...(t === activeTag ? { selected: true } : {}) }, t)));
    tagSel.hidden = !tags.length;
    const shown = items.filter((i) =>
      (!activeTag || (i.tags || []).includes(activeTag))
      && (!q || `${i.title} ${i.snippet} ${(i.tags || []).join(" ")}`.toLowerCase().includes(q)));
    hover.hide();
    sideList.replaceChildren(...(shown.length
      ? shown.map((it) => listRow(it, { current, hover }))
      : [emptyState("💬", items.length ? "No matches" : "No conversations yet",
          items.length ? "" : "Start one — the first message is the task.")]));
  }

  async function load() {
    const isNewest = reads.begin();
    let next;
    try { next = await api("/api/conversations"); }
    catch (err) {
      if (!isNewest()) return;
      sideList.replaceChildren(el("div", { class: "empty" },
        el("div", {}, `couldn't load conversations: ${err.message}`),
        el("button", { class: "btn small", onclick: load }, "retry")));
      return;
    }
    if (!isNewest()) return;
    items = next;
    paint();
  }

  search.oninput = paint;
  tagSel.onchange = () => { activeTag = tagSel.value; paint(); };

  return { load, rows: () => items, dispose: reads.dispose };
}
