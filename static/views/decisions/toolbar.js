// The Decisions page's head: whether anything waits on the operator, the keys that answer a card,
// and the one menu holding filter, routine and sort. It writes the page's `state` and calls
// `onChange`; the page decides what to draw from it.

import { moreMenu } from "/static/components/ui/more-menu.js";
import { FILTERS, SORTS, counted, disposed, kindOf }
  from "/static/components/decisions/taxonomy.js";
import { waitPhrase } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

/** The head for `state` (`filter`, `routine`, `sort`, `answered`, `items`). `sync()` re-reads the
 *  state into the counts, the chips and the routine list. */
export function decisionToolbar(state, { onChange }) {
  const kbdHint = el("div", { class: "kbd-hint", hidden: true },
    el("kbd", {}, "↵"), " answer · ", el("kbd", {}, "↑"), el("kbd", {}, "↓"), " move · ",
    el("kbd", {}, "1"), "–", el("kbd", {}, "9"), " pick option");
  const countLine = el("div", { class: "sub q-count" });

  const chips = new Map(FILTERS.map(([key, label]) => [key,
    el("button", { class: "btn small", onclick: () => { state.filter = key; onChange(); } },
      `${label} `, el("span", { class: "msg-tab-n" }))]));
  const routineSel = el("select", { class: "small" });
  routineSel.onchange = () => { state.routine = routineSel.value; onChange(); };
  const sortSel = el("select", { class: "small" },
    ...SORTS.map(([key, label]) => el("option", { value: key }, `sort: ${label}`)));
  sortSel.onchange = () => { state.sort = sortSel.value; onChange(); };
  const menu = moreMenu("Filter and sort decisions", [
    el("div", { class: "row", style: "gap:6px" }, ...chips.values()),
    el("div", { class: "row", style: "gap:8px" }, routineSel, sortSel)], { face: "Filter" });

  /** Each chip counts what WAITS under it (snoozed cards have their own). One with nothing behind
   *  it is hidden, but for "All" and the filter in force. */
  function syncChips(waiting) {
    const counts = { all: waiting.length, snoozed: state.items.filter((q) => q.snoozed).length };
    for (const q of waiting) counts[kindOf(q)] = (counts[kindOf(q)] || 0) + 1;
    for (const [key, button] of chips) {
      const n = counts[key] || 0;
      button.lastChild.textContent = String(n);
      button.classList.toggle("primary", state.filter === key);
      button.hidden = key !== "all" && key !== state.filter && n === 0;
    }
  }

  function syncRoutines() {
    const routines = [...new Set(state.items.map((q) => q.routine))].sort();
    routineSel.replaceChildren(el("option", { value: "" }, "all routines"),
      ...routines.map((r) => el("option", { value: r }, r)));
    routineSel.value = routines.includes(state.routine) ? state.routine : "";
  }

  function sync() {
    const waiting = state.items.filter((q) => !q.snoozed && counted(q));
    syncChips(waiting);
    syncRoutines();
    kbdHint.hidden = state.answered || waiting.every(disposed);   // the keys need an open card
    countLine.replaceChildren(state.answered ? "What you answered, and what became of it."
      : waiting.length ? el("span", { class: "word summons" }, waitPhrase(waiting.length))
        : "Nothing waits on you.");
    menu.note.textContent = state.filter !== "all" || state.routine ? "filtered" : "";
  }

  const node = el("div", { class: "page-head" },
    el("div", {}, el("h1", {}, "Decisions"), countLine),
    el("div", { class: "row" }, kbdHint, menu));
  return { node, sync };
}
