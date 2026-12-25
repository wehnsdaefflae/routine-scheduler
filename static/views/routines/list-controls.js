// The controls over the routine list: the search field, the state chips, the sort and the table/card
// switch — and the choices made with them. Sort, direction and view are remembered per browser; the
// search and the chips last as long as the page.

import { el, storage, tagChip } from "/static/lib/util.js";
import { SORT_KEYS, STATE_BUCKETS, isDescending, matches, ordered } from "/static/views/routines/filters.js";

const VIEW_KEY = "rsched_dash_view";
const SORT_KEY = "rsched_dash_sort";
const DIRECTION_KEY = "rsched_dash_dir";

/**
 * `search` and `bar` are the nodes; `show()` draws the bar, once — a live refresh must not take a
 * control from under the reader. `matching(routines)` filters, `shown(routines)` also orders,
 * `asCards()` says which view is chosen, `sortArrow(key)` and `sortBy(key)` serve a column head.
 * `onChange()` follows every choice, `note(text)` says beside the closed menu that a filter is on.
 */
export function createListControls({ onChange, note }) {
  const states = new Set();
  const sort = { key: storage.get(SORT_KEY) || "activity", direction: storage.get(DIRECTION_KEY) || "" };
  let asCards = storage.get(VIEW_KEY) === "cards";
  let text = "";
  let drawn = false;

  const search = el("input", { type: "search", class: "find", placeholder: "Find a routine",
    "aria-label": "find a routine by name, tag or description",
    oninput: () => { text = search.value.trim().toLowerCase(); onChange(); } });
  const bar = el("div", { class: "filterbar" });

  function changed() {
    draw();
    onChange();
  }

  function stateChip(state) {
    const chip = tagChip(state, { active: states.has(state), onClick: (e) => {
      if (!states.delete(state)) states.add(state);
      changed();
      // the bar was rebuilt: put a keyboard user back on the chip they pressed
      if (e?.type === "keydown") bar.querySelector(`[data-state="${state}"]`)?.focus();
    } });
    chip.dataset.state = state;
    return chip;
  }

  function draw() {
    note(states.size ? "filtered" : "");
    const sortSelect = el("select", { style: "margin-left:10px" },
      Object.entries(SORT_KEYS).map(([key, { label }]) => el("option", { value: key }, `sort: ${label}`)));
    sortSelect.value = sort.key;
    sortSelect.onchange = () => {
      sort.key = sortSelect.value;
      storage.set(SORT_KEY, sort.key);
      onChange();
    };
    const viewSwitch = el("button", { class: "btn ghost small", style: "margin-left:6px",
      title: "switch between the card grid and a sortable detail table",
      onclick: () => {
        asCards = !asCards;
        storage.set(VIEW_KEY, asCards ? "cards" : "list");
        changed();
      } }, asCards ? "☰ list view" : "▦ card view");
    bar.replaceChildren(el("span", { class: "lbl" }, "Show only"),
      ...Object.keys(STATE_BUCKETS).map(stateChip), sortSelect, viewSwitch,
      ...(states.size ? [el("button", { class: "btn ghost small",
        onclick: () => { states.clear(); changed(); } }, "clear")] : []));
  }

  const matching = (routines) => routines.filter((r) => matches(r, { states, search: text }));
  return {
    search, bar, matching,
    show() { if (!drawn) draw(); drawn = true; },
    shown: (routines) => ordered(matching(routines), sort),
    asCards: () => asCards,
    sortArrow(key) {
      if (key !== sort.key) return "";
      return isDescending(sort) ? " ▾" : " ▴";
    },
    /** Choosing the sorted column again reverses it; another starts in its natural direction. */
    sortBy(key) {
      sort.direction = key === sort.key ? (isDescending(sort) ? "asc" : "desc") : "";
      sort.key = key;
      storage.set(SORT_KEY, sort.key);
      storage.set(DIRECTION_KEY, sort.direction);
      changed();
    },
  };
}
