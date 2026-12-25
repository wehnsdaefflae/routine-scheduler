// The new-conversation screen's PLAYBOOK PICKER (D307): the library's playbooks, readable before
// one is picked — title, the one-line `when`, the permissions its setup asks for and its tags —
// where a person starts a conversation, so somebody who does not know playbooks exist sees them.
//
// It sits behind a fold that is CLOSED by default, its open state remembered per browser, so a
// library of a dozen playbooks never pushes the message box and the start button off the screen.
// Folding is not hiding: the fold's summary names every playbook, the picked one first. Open,
// the library is a FINDER (views/conversations/playbook-filter.js: a search box and the shared tags as
// chips) over a list of compact ROWS, one line of `when` each, scrolling inside its own box. The
// picked row opens to its whole `when` and its axis ("varies: …"), with "start fresh instead"
// under it — the undo belongs under the choice it undoes, not beside the start button.
//
// A row is a real <button> carrying `aria-pressed`: the keyboard reaches it with no handler of
// ours, and a reader is told which one is on. Enter in the search box picks the first row still
// shown. With NO playbooks in the library nothing is mounted at all — an empty box is a thing a
// person has to read and dismiss.
//
// The selection is this component's (`.value`); views/conversations/new.js posts it as the
// `playbook` form field.

import { el, storage } from "/static/lib/util.js";
import { playbookFilter } from "/static/views/conversations/playbook-filter.js";

//: the placeholder-switch notification, so the composer can say the playbook is the brief
const noop = () => {};

//: whether the list was left open, per browser — the same shape the composer's own pre-start
//: settings use, so the screen has ONE disclosure vocabulary and not two
const OPEN_KEY = "conv-pb-open";

const plural = (n) => `${n} playbook${n === 1 ? "" : "s"}`;

export function playbookPicker(onSelect = noop) {
  // No class on the host: an empty library must mount NOTHING, and a class-bearing wrapper
  // left behind is exactly the empty box the order rules out.
  const host = el("div", {});
  const slots = new Map();      // slug → the row's slot, which also holds the undo control
  let selected = "";
  let filter = null;
  let catalog = [];

  const fresh = el("button", { type: "button", class: "btn small ghost pb-fresh",
    title: "forget this playbook and write the first message yourself" },
    "✕ start fresh instead");
  //: what the fold's own line says while it is closed: the pick, then the whole catalogue
  const chosen = el("span", { class: "pb-pick-chosen" });
  const titles = el("span", { class: "pb-pick-names" });
  const count = el("span", { class: "pb-pick-count" });
  const none = el("div", { class: "pb-none", hidden: true });

  const paint = () => {
    const pick = slots.get(selected);
    chosen.replaceChildren(
      pick ? pick.firstChild.querySelector(".pb-card-title").textContent : "");
    titles.classList.toggle("pb-dim", Boolean(selected));
    for (const [slug, slot] of slots) {
      const card = slot.firstChild;
      const on = slug === selected;
      card.classList.toggle("pb-on", on);
      card.setAttribute("aria-pressed", on ? "true" : "false");
      if (on) slot.append(fresh);
    }
    if (!selected) fresh.remove();
  };

  //: show the rows the finder matches; the picked row stays, so a search never hides the choice
  const narrow = () => {
    let shown = 0;
    for (const p of catalog) {
      const visible = p.slug === selected || filter.matches(p);
      slots.get(p.slug).hidden = !visible;
      if (visible) shown += 1;
    }
    count.replaceChildren(filter.active ? `${shown} of ${plural(catalog.length)}`
                                        : plural(catalog.length));
    none.hidden = shown > 0;
    none.replaceChildren(shown ? "" : "no playbook matches — clear the search or the tag");
  };

  const select = (slug) => {
    selected = slug;
    paint();
    if (filter) narrow();
    onSelect(selected);
  };

  fresh.onclick = () => select("");

  const card = (p) => {
    const tags = (p.tags || []).filter(Boolean);
    const needs = (p.setup?.permissions || []).filter(Boolean);
    const node = el("button", { type: "button", class: "pb-card", "data-pb": p.slug,
      "aria-pressed": "false", title: `start from the “${p.slug}” playbook` },
      el("span", { class: "pb-card-head" },
        el("span", { class: "pb-card-title" }, p.title || p.slug),
        needs.length
          // the first permission by name, the rest counted: three messaging slugs would push
          // the tags onto a second line, and the full list is the setup panel's, on the pick
          ? el("span", { class: "pb-card-needs",
            title: `its setup proposes: ${needs.join(", ")} — shown, ticked, before any apply` },
          `needs ${needs[0]}${needs.length > 1 ? ` +${needs.length - 1}` : ""}`)
          : null,
        tags.length
          ? el("span", { class: "pb-card-tags" },
            ...tags.map((t) => el("span", { class: "pb-tag" }, t)))
          : null),
      p.when ? el("span", { class: "pb-card-when" }, p.when) : null,
      p.axis ? el("span", { class: "pb-card-axis" }, `varies: ${p.axis}`) : null);
    node.onclick = () => select(p.slug === selected ? "" : p.slug);
    return el("div", { class: "pb-slot" }, node);
  };

  //: Enter in the search box: the first row still shown, as if it had been clicked
  const pickFirst = () => {
    const first = catalog.find((p) => !slots.get(p.slug).hidden);
    if (first && first.slug !== selected) select(first.slug);
  };

  return {
    node: host,
    get value() { return selected; },

    /** Render the catalog `GET /api/playbooks` returned, in the order it came. */
    render(playbooks) {
      slots.clear();
      selected = "";
      catalog = playbooks;
      // How many the catalog held, stamped on the host whether or not anything is mounted, so
      // a browser case asserting the EMPTY library waits for this render instead of passing
      // before `/api/playbooks` answers.
      host.setAttribute("data-pb-count", String(playbooks.length));
      if (!playbooks.length) { host.replaceChildren(); return; }
      const list = el("div", { class: "pb-pick-list", role: "list" });
      for (const p of playbooks) {
        const slot = card(p);
        slots.set(p.slug, slot);
        list.append(slot);
      }
      filter = playbookFilter(playbooks, narrow, pickFirst);
      narrow();
      titles.replaceChildren(playbooks.map((p) => p.title || p.slug).join(" · "));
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
      // Opened by a click → the search box takes the keyboard; a fold restored open does not
      // steal focus from the message box on page load.
      fold.ontoggle = () => {
        storage.set(OPEN_KEY, fold.open ? "1" : "0");
        if (fold.open && clicked) filter.focus();
        clicked = false;
      };
      host.replaceChildren(fold);
    },
  };
}
