// The Messages page's FILTER BAR: what narrows the list, and how many rows each choice yields.
//
// Every number is the server's, counted over the UNFILTERED set (readmodels/items/facets.py): a chip
// that counted the page it filters would count what is left after filtering.

import { el, tagChip } from "/static/lib/util.js";

/** The live statuses (`facets.OUTSTANDING`): a `recurred` item is a closed one that came back. */
export const ACTIVE = "open,in_progress,recurred";

//: What a row IS, with the plural its chip shows.
const TYPES = [["summary", "summaries"], ["finding", "findings"], ["decision", "decisions"],
               ["report", "reports"]];

//: What a row is FOR. Reports span both: a problem somebody raised, and the reply about it.
const PURPOSES = [
  ["issue", "issues", "what a routine RAISED about this instance — a defect, a decision to "
    + "take, a proposal: somebody still has to act on it"],
  ["exchange", "exchange", "a move in a thread BETWEEN routines — a reply, a many-rows "
    + "settlement, a closure: it exists because another row did, and it asks nothing new"],
];

//: Every status a row can hold, for the archive fold.
const STATUSES = ["open", "in_progress", "addressed", "settled", "dropped", "recurred",
                  "unknown"];

const NO_FILTERS = { type: "", status: "", routine: "", owner: "", search: "", purpose: "" };
const SEARCH_DEBOUNCE_MS = 250;

/**
 * The bar: `{ node, render(data), dispose }`. `filters` is the view's own live object, which the bar
 * mutates before it calls `onChange()` — the view's step that syncs the URL and reloads. `render`
 * redraws the chips from an `/api/items` answer. `dispose` drops a search still being typed.
 */
export function messagesFilters({ filters, onChange }) {
  const node = el("div", { class: "filterbar" });
  let searchTimer = null;

  const set = (changes) => { Object.assign(filters, changes); onChange(); };
  /** Turn a choice on, with what else it implies, or off again. */
  const toggle = (key, value, implies = {}) =>
    set(filters[key] === value ? { [key]: "" } : { [key]: value, ...implies });

  // These two outlive every redraw of the chips, and `render` gives the focus back: a reload lands
  // while a word is still being typed.
  const routineSel = el("select", { style: "margin-left:10px" });
  routineSel.onchange = () => set({ routine: routineSel.value });
  const searchIn = el("input", { type: "search", class: "search", value: filters.search,
    placeholder: "search id · title · detail…", style: "margin-left:6px" });
  searchIn.oninput = () => {
    filters.search = searchIn.value.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(onChange, SEARCH_DEBOUNCE_MS);
  };

  function render(data) {
    const { counts } = data;
    const choice = (text, key, value, { implies, title } = {}) => {
      const chip = tagChip(text, { active: filters[key] === value,
        onClick: () => toggle(key, value, implies) });
      if (title) chip.title = title;
      return chip;
    };
    const archived = STATUSES.filter((s) => counts.status[s]);
    const routines = [...new Set((data.items || []).map((i) => i.origin?.routine)
      .filter(Boolean))].sort();
    routineSel.replaceChildren(el("option", { value: "" }, "All routines"),
      ...routines.map((r) => el("option", { value: r }, r)));
    routineSel.value = filters.routine;

    const held = [routineSel, searchIn].find((control) => control === document.activeElement);
    node.replaceChildren(el("span", { class: "lbl" }, "type"),
      ...TYPES.map(([value, label]) =>
        choice(`${label} ${counts.type[value] || 0}`, "type", value)),
      groupLabel("what for"),
      // A summary has neither a purpose nor an owner, so these choices turn the page's default
      // type off, which would leave nothing standing.
      ...PURPOSES.map(([value, label, title]) =>
        choice(`${label} ${counts.purpose[value] || 0}`, "purpose", value,
          { title, implies: { type: "" } })),
      groupLabel("status"),
      ...backlogChips(counts.active, choice),
      routineSel, searchIn,
      Object.keys(NO_FILTERS).some((key) => filters[key])
        ? el("button", { class: "btn ghost small",
            onclick: () => { searchIn.value = ""; set(NO_FILTERS); } }, "clear")
        : "",
      // last, because it takes a row of its own; open where the status in force is one of its own
      archived.length ? el("details", { class: "filter-more", open: archived.includes(filters.status) },
        el("summary", {}, "more filters"),
        el("div", { class: "filter-more-body" },
          archived.map((s) => choice(`${s} ${counts.status[s]}`, "status", s)))) : "");
    held?.focus({ preventScroll: true });
  }

  return { node, render, dispose: () => clearTimeout(searchTimer) };
}

const groupLabel = (text) => el("span", { class: "lbl", style: "margin-left:10px" }, text);

/** The live backlog by what it is waiting for. The worklist is what somebody must act on; unread
 *  summaries, rows folded into another report and reports still in transit are counted apart, or
 *  the headline could never reach zero by working it. */
function backlogChips(active, choice) {
  const chips = [choice(`active ${active.worklist || 0}`
    + (active.unread ? ` · unread ${active.unread}` : ""), "status", ACTIVE)];
  // folded rows are off the list, so this is the only sign that they exist
  if (active.folded) chips.push(choice(`folded ${active.folded}`, "folded", "1"));
  if (active.unroutable) {
    chips.push(count(`unroutable ${active.unroutable}`,
      "reports addressed to a routine this instance no longer has — no inbox to "
      + "deliver into and no run that could read them, so nobody can drain them: re-route or "
      + "retract each one"));
  }
  if (active.in_transit) {
    chips.push(count(`in transit ${active.in_transit}`,
      "reports addressed to a routine that has not run since they were filed — "
      + "its next scheduled run drains them, and nobody can act on them before that"));
  }
  const owners = Object.entries(active.by_owner || {});
  if (!owners.length) return chips;
  return [...chips, groupLabel("waiting on"), ...owners.map(([owner, n]) =>
    // the operator is the one owner that is a person, and here that person is the reader
    choice(`${owner === "operator" ? "you" : owner} ${n}`, "owner", owner,
      { implies: { status: ACTIVE, type: "" } }))];
}

/** A number that filters nothing. */
function count(text, title) {
  const chip = tagChip(text);
  chip.title = title;
  return chip;
}
