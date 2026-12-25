// The Messages page's FILTER BAR: what the list is narrowed by, and the chips' numbers.
//
// Extracted from `views/messages/page.js` when the PURPOSE axis arrived (operator, 2026-12-23:
// "we need to separate internal issues from intra routine communication") — that view was at
// its size ceiling, and this is the seam: the bar is read and changed on its own, while the
// view around it loads data and builds cards. Everything stateful the bar owns lives here too
// (the select, the search box and its debounce), because rebuilding those per render would drop
// the caret mid-keystroke.
//
// WHAT THE PURPOSE AXIS IS FOR. `type` says what a row IS — a finding, a decision, a report.
// It does not say what the row is FOR, and the `reports` chip therefore spanned two
// populations: measured on the live ledger the day this was built, 1,716 of 3,837 `R` rows were
// REPLIES between routines (`answers` / `settles` / `closes`) and 2,121 raised something about
// the instance. Browsing "reports" meant browsing both, with the finished machine-to-machine
// traffic outnumbering the problems in any recent window. The two chips here are that split,
// server-counted (`readmodels/items/facets.py`) like every other number on this bar.
//
// Nothing here re-derives a count: a chip that computes its own number from the page it is
// filtering counts what is left after filtering, which is the one thing a filter chip may
// never do.

import { el, tagChip } from "/static/lib/util.js";
import { ACTIVE, backlogChips } from "/static/views/messages/backlog-chips.js";

//: The four item TYPES, with the plural a chip shows.
const TYPES = [["summary", "summaries"], ["finding", "findings"], ["decision", "decisions"],
               ["report", "reports"]];

//: The PURPOSES (`readmodels/items/facets.py`), each with the words a reader needs: the
//: name alone would make "issue" and "exchange" two more unexplained chips beside the types.
const PURPOSES = [
  ["issue", "issues", "what a routine RAISED about this instance — a defect, a decision to "
    + "take, a proposal: somebody still has to act on it"],
  ["exchange", "exchange", "a move in a thread BETWEEN routines — a reply, a many-rows "
    + "settlement, a closure: it exists because another row did, and it asks nothing new"],
];

//: Every status a row can hold, for the archive disclosure.
const STATUSES = ["open", "in_progress", "addressed", "settled", "dropped", "recurred",
                  "unknown"];

/**
 * The filter bar: `{ node, render(data), sweepVisible() }`.
 *
 * `filters` is the view's own live object — the bar mutates it and calls `onChange()`, which is
 * the view's sync-URL-and-reload step, so the URL and the chips can never disagree about which
 * filter is on.
 */
export function messagesFilters({ filters, onChange }) {
  const node = el("div", { class: "filterbar" });
  let searchTimer = null;

  const routineSel = el("select", { style: "margin-left:10px" });
  routineSel.onchange = () => { filters.routine = routineSel.value; onChange(); };
  const searchIn = el("input", { type: "search", class: "search", value: filters.search,
    placeholder: "search id · title · detail…", style: "margin-left:6px" });
  searchIn.oninput = () => {
    filters.search = searchIn.value.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(onChange, 250);
  };

  const pick = (key, value) => {
    filters[key] = filters[key] === value ? "" : value;
    onChange();
  };

  function render(data) {
    const counts = data.counts || { type: {}, status: {}, purpose: {} };
    const routines = [...new Set((data.items || []).map((i) => i.origin?.routine)
      .filter(Boolean))].sort();
    node.replaceChildren(el("span", { class: "lbl" }, "type"));
    for (const [value, label] of TYPES)
      node.append(tagChip(`${label} ${counts.type[value] || 0}`,
        { active: filters.type === value, onClick: () => pick("type", value) }));
    // The purpose chips sit with the types because they answer the same shape of question —
    // which rows am I looking at — and apart from the status ones, which answer how far a row
    // has got. A purpose chip turns the summaries default OFF: a run summary has no purpose, so
    // leaving it on would select rows the server says match neither chip, i.e. nothing.
    node.append(el("span", { class: "lbl", style: "margin-left:10px" }, "what for"));
    for (const [value, label, why] of PURPOSES) {
      const c = tagChip(`${label} ${counts.purpose?.[value] || 0}`,
        { active: filters.purpose === value,
          onClick: () => {
            Object.assign(filters, filters.purpose === value ? { purpose: "" }
              : { purpose: value, type: "" });
            onChange();
          } });
      c.title = why;
      node.append(c);
    }
    node.append(el("span", { class: "lbl", style: "margin-left:10px" }, "status"));
    // An owner chip shows that owner's LIVE items of every type: the page's default type is
    // summaries, which have no owner, so leaving it on would show nothing.
    const pickOwner = (owner) => {
      Object.assign(filters, filters.owner === owner ? { owner: "" }
        : { owner, status: ACTIVE, type: "" });
      onChange();
    };
    node.append(...backlogChips(counts.active || {}, filters, { pick, pickOwner }));
    // The six per-status counts are an ARCHIVE view — settled 1458, addressed 282 — and the
    // twelve chips they made with the four type chips read as a wall over what is, today, one
    // choice. They fold behind one disclosure, opened when a status filter from inside it is
    // the live one, so a bookmarked archive URL still shows which chip it is on.
    const rare = STATUSES.filter((s) => counts.status[s]);
    const moreFilters = !rare.length ? null
      : el("details", { class: "filter-more", open: rare.includes(filters.status) || null },
          el("summary", {}, "more filters"),
          el("div", { class: "filter-more-body" },
            ...rare.map((s) => tagChip(`${s} ${counts.status[s]}`,
              { active: filters.status === s, onClick: () => pick("status", s) }))));
    routineSel.replaceChildren(el("option", { value: "" }, "All routines"),
      ...routines.map((r) => el("option", { value: r }, r)));
    routineSel.value = filters.routine;
    node.append(routineSel, searchIn);
    if (filters.type || filters.status || filters.routine || filters.owner || filters.search
        || filters.purpose)
      node.append(el("button", { class: "btn ghost small", onclick: () => {
        Object.assign(filters, { type: "", status: "", routine: "", owner: "", search: "",
                                 purpose: "" });
        searchIn.value = ""; onChange();
      } }, "clear"));
    if (moreFilters) node.append(moreFilters);   // last: it takes a row of its own
  }

  // The debounce moved here with the search box, so cancelling it did too: a pending reload
  // fired after the view was left would ask the daemon for a page nobody is looking at
  // (tests/ui/test_view_teardown.py is the standing claim that a gone view goes quiet).
  const dispose = () => clearTimeout(searchTimer);

  return { node, render, dispose };
}
