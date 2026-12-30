// The new-conversation form's PLAYBOOK PICKER: the library's playbooks, readable before one is picked.
// It sits behind a fold, closed unless this browser left it open, whose summary still names every
// playbook with the picked one first. Open, it is a finder (playbook-filter.js) over one-line rows, and
// the picked row expands with the undo under it. An empty library mounts nothing at all.

import { api } from "/static/data/api.js";
import { plural } from "/static/lib/format.js";
import { el, storage, toastError } from "/static/lib/util.js";
import { playbookFilter } from "/static/views/conversations/playbook-filter.js";

//: whether the list was left open, per browser
const OPEN_KEY = "conv-pb-open";

/** The mark's own control, beside the card and never inside it: a click on the row STARTS from that
 *  playbook, so the two acts must not share a hit area. `onMark(next)` posts and repaints. */
function markButton(p, onMark) {
  const btn = el("button", { type: "button", class: "btn small ghost pb-mark",
    "data-pb-mark": p.slug, "aria-pressed": p.bookmarked ? "true" : "false",
    title: p.bookmarked ? `unmark “${p.slug}” — it will no longer come first`
      : `mark “${p.slug}” — marked playbooks come first, in every browser`,
    onclick: (e) => { e.stopPropagation(); onMark(!p.bookmarked); } },
    p.bookmarked ? "★" : "☆");
  return btn;
}

/** One playbook's row: a real <button>, so the keyboard reaches it and `aria-pressed` says it is on. Its
 *  slot also holds the undo while it is picked. */
function playbookSlot(p, onClick, onMark) {
  const tags = (p.tags || []).filter(Boolean);
  const needs = (p.setup?.permissions || []).filter(Boolean);
  // the first permission by name, the rest counted: the full list is the setup panel's
  const needed = needs.length ? `needs ${needs[0]}${needs.length > 1 ? ` +${needs.length - 1}` : ""}` : "";
  const card = el("button", { type: "button", class: "pb-card",
    "data-pb": p.slug, "aria-pressed": "false", title: `start from the “${p.slug}” playbook`,
    onclick: onClick },
    el("span", { class: "pb-card-head" },
      el("span", { class: "pb-card-title" }, p.title || p.slug),
      needed ? el("span", { class: "pb-card-needs",
        title: `its setup proposes: ${needs.join(", ")} — shown, ticked, before any apply` },
        needed) : null,
      tags.length ? el("span", { class: "pb-card-tags" },
        ...tags.map((t) => el("span", { class: "pb-tag" }, t))) : null),
    p.when ? el("span", { class: "pb-card-when" }, p.when) : null,
    p.axis ? el("span", { class: "pb-card-axis" }, `varies: ${p.axis}`) : null);
  // the mark BESIDE the row, in a line of their own, so the undo still sits under both
  return el("div", { class: "pb-slot" },
    el("div", { class: "pb-line" }, markButton(p, onMark), card));
}

/** The picker, as `{ node, value, render(playbooks) }`; `onSelect()` follows every change of `value`, the
 *  picked slug or "". */
export function playbookPicker(onSelect) {
  // classless, because it stays behind when an empty library mounts nothing
  const host = el("div", {});
  const slots = new Map();      // slug → the row's slot, which also holds the undo control
  let selected = "";
  let filter = null;
  let catalog = [];

  const fresh = el("button", { type: "button", class: "btn small ghost pb-fresh",
    title: "forget this playbook and write the first message yourself" },
    "✕ start fresh instead");
  // the closed fold's line: the pick, then the whole library
  const chosen = el("span", { class: "pb-pick-chosen" });
  const titles = el("span", { class: "pb-pick-names" });
  const count = el("span", { class: "pb-pick-count" });
  const none = el("div", { class: "pb-none", hidden: true });

  const paint = () => {
    const pick = slots.get(selected);
    chosen.replaceChildren(
      pick ? pick.querySelector(".pb-card-title").textContent : "");
    titles.classList.toggle("pb-dim", Boolean(selected));
    for (const [slug, slot] of slots) {
      // by class, never by position: the row also carries the mark's own control
      const card = slot.querySelector(".pb-card");
      const on = slug === selected;
      card.classList.toggle("pb-on", on);
      card.setAttribute("aria-pressed", on ? "true" : "false");
      if (on) slot.append(fresh);
    }
    if (!selected) fresh.remove();
  };

  // the picked row stays whatever the finder says: a search never hides the choice
  const narrow = () => {
    let shown = 0;
    for (const p of catalog) {
      const visible = p.slug === selected || filter.matches(p);
      slots.get(p.slug).hidden = !visible;
      if (visible) shown += 1;
    }
    const total = plural(catalog.length, "playbook");
    count.replaceChildren(filter.active ? `${shown} of ${total}` : total);
    none.hidden = shown > 0;
    none.replaceChildren(shown ? "" : "no playbook matches — clear the search or the tag");
  };

  const select = (slug) => {
    selected = slug;
    paint();
    if (filter) narrow();
    onSelect();
  };

  fresh.onclick = () => select("");

  /** Mark or unmark one playbook: post it, then redraw in the catalog's own order — marked
   *  first — keeping whatever was picked. A failure says so and changes nothing, because the
   *  mark is on the server and a star that lied would be worse than no star. */
  const mark = async (p, next) => {
    try {
      await api(`/api/playbooks/${encodeURIComponent(p.slug)}/bookmark`,
                { method: "PUT", body: { bookmarked: next } });
    } catch (err) { toastError(err); return; }
    const keep = selected;
    const marked = catalog.map((row) => (row.slug === p.slug
      ? { ...row, bookmarked: next } : row));
    // the server's own ordering rule (library/playbooks.list_playbooks), so a repaint and a
    // reload show the same list
    marked.sort((a, b) => (Number(Boolean(b.bookmarked)) - Number(Boolean(a.bookmarked)))
      || a.slug.localeCompare(b.slug));
    render(marked);
    if (keep) select(keep);
  };

  // Enter in the search box: the first row still shown, as if clicked
  const pickFirst = () => {
    const first = catalog.find((p) => !slots.get(p.slug).hidden);
    if (first && first.slug !== selected) select(first.slug);
  };

  /** Show the library as the server ordered it. The count is stamped on the host even when nothing is
   *  mounted, so an empty library can be told from one not read yet. A marked row redraws through
   *  this too, which is why it is a function here and not only a method below. */
  function render(playbooks) {
      slots.clear();
      selected = "";
      catalog = playbooks;
      host.setAttribute("data-pb-count", String(playbooks.length));
      if (!playbooks.length) { host.replaceChildren(); return; }
      const list = el("div", { class: "pb-pick-list", role: "list" });
      for (const p of playbooks) {
        const slot = playbookSlot(p, () => select(p.slug === selected ? "" : p.slug),
                                  (next) => mark(p, next));
        slots.set(p.slug, slot);
        list.append(slot);
      }
      filter = playbookFilter(playbooks, narrow, pickFirst);
      narrow();
      // the closed fold still names the whole library, with the MARKED ones starred and first —
      // the catalog's own order, so the summary and the open list agree
      titles.replaceChildren(playbooks
        .map((p) => `${p.bookmarked ? "★ " : ""}${p.title || p.slug}`).join(" · "));
      const open = storage.get(OPEN_KEY) === "1";
      let clicked = false;
      const summary = el("summary", {},
        el("span", { class: "pb-pick-head" }, "Start from a playbook"),
        chosen, titles);
      summary.onclick = () => { clicked = true; };
      const fold = el("details", { class: "pb-pick", open },
        summary,
        el("div", { class: "pb-pick-body" },
          el("div", { class: "pb-pick-bar" }, filter.node, count),
          list, none));
      // a click hands the keyboard to the search box; a fold restored open must not take the focus
      // from the message box
      fold.ontoggle = () => {
        storage.set(OPEN_KEY, fold.open ? "1" : "0");
        if (fold.open && clicked) filter.focus();
        clicked = false;
      };
      host.replaceChildren(fold);
  }

  return {
    node: host,
    get value() { return selected; },
    render,
  };
}
