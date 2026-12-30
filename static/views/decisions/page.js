// Decisions: what waits on the operator across routines, on ONE answering surface, sorted into
// bands (components/decisions/taxonomy.js). Keyboard-first: the first open card has the focus,
// Enter answers, ↑/↓ move, 1–9 pick an option. What was answered is a view of its own
// (#/questions?view=answered), so the inbox holds only what still asks.
//
// The rows come from the console's one reader of /api/questions (data/questions-store.js).

import { configProposal } from "/static/components/decisions/config-proposal.js";
import { BANDS, bandOf, disposed, inHistory, kindOf, sortQuestions, unproven }
  from "/static/components/decisions/taxonomy.js";
import { loadQuestions, subscribeQuestions, wantSettled } from "/static/data/questions-store.js";
import { replaceHash } from "/static/lib/router.js";
import { el, emptyState, groupHead, skeleton } from "/static/lib/util.js";
import { answerOrder } from "/static/views/decisions/answer-order.js";
import { revokeCardBlobs } from "/static/views/decisions/card-parts.js";
import { openCard } from "/static/views/decisions/open-card.js";
import { pendingBands } from "/static/views/decisions/pending.js";
import { landOnDecision } from "/static/views/decisions/refs.js";
import { settledCard } from "/static/views/decisions/settled-card.js";
import { SETTLED_PAGE, settledMore } from "/static/views/decisions/settled-more.js";
import { decisionToolbar } from "/static/views/decisions/toolbar.js";

/** The rows the filter and the routine leave, in the chosen order. A snoozed card shows under its
 *  own filter and nowhere else. */
function visible({ items, filter, routine, sort }) {
  const shown = items.filter((q) => (filter === "snoozed" ? q.snoozed
    : !q.snoozed && (filter === "all" || kindOf(q) === filter)));
  return sortQuestions(routine ? shown.filter((q) => q.routine === routine) : shown, sort);
}

/** The line that leads from one view to the other, or null when nothing was answered yet. */
function viewLink(answered, past) {
  if (answered) return el("a", { class: "q-back", href: "#/questions" }, "‹ What waits on you");
  if (!past.length) return null;
  const waiting = past.filter(unproven).length;
  return el("a", { class: "q-history-link", href: "#/questions?view=answered" },
    `${past.length} answered ›`,
    waiting ? el("span", { class: "word warn" }, `${waiting} not shown to have landed yet`) : null);
}

/** `rows` as cards: under their band's heading in priority order, else flat. */
function sections(rows, sort, card) {
  if (sort !== "priority") return rows.map(card);
  return BANDS.flatMap(({ key, noun, explain, waits }) => {
    const mine = rows.filter((q) => bandOf(q) === key);
    return mine.length ? [groupHead(noun, mine.length, explain, { waits }), ...mine.map(card)] : [];
  });
}

export async function render(view, query = {}) {
  // filter, routine and view are in the URL, so a routine's page can link to its own decisions
  const state = { filter: query.filter || "all", routine: query.routine || "", sort: "priority",
                  answered: query.view === "answered", items: [], snap: null };
  const opened = new Set();         // settled rows unfolded by hand: a repaint keeps them open
  const answeredHere = new Set();   // answered on this visit: they stay put, unfolded, until the next
  const order = answerOrder();

  const toolbar = decisionToolbar(state, { onChange() {
    replaceHash("#/questions", {
      ...(state.filter !== "all" ? { filter: state.filter } : {}),
      ...(state.routine ? { routine: state.routine } : {}),
      ...(state.answered ? { view: "answered" } : {}) });
    renderList();
  } });
  const readAgain = () => { loadQuestions().catch(() => { /* the list on screen stands */ }); };
  const pending = pendingBands({ onChanged: readAgain });
  const list = el("div", { class: "mt" }, skeleton(), skeleton());
  view.append(toolbar.node, pending.node, list);

  const take = (snapshot) => { state.snap = snapshot; state.items = snapshot.items; };
  const answered = (q) => { answeredHere.add(q.qid); toolbar.sync(); };
  const proposal = (q, opts) => configProposal(q, { ...opts,
    onApplied() { q.answered = true; answered(q); } });   // applying IS the answer
  const page = { get items() { return state.items; }, order, proposal, answered,
                 syncToolbar: toolbar.sync, refresh: () => renderList(), refused: readAgain };
  const card = (q) => (disposed(q)
    ? settledCard(q, { items: state.items, proposal, opened,
                       open: !inHistory(q) || answeredHere.has(q.qid) })
    : openCard(q, page));

  function renderList() {
    toolbar.sync();
    order.clear();
    revokeCardBlobs();   // the cards about to be replaced hold the pictures mounted into them
    const all = visible(state);
    const past = all.filter(inHistory);
    const rows = state.answered ? past
      : all.filter((q) => !inHistory(q) || answeredHere.has(q.qid));
    const filtered = state.filter !== "all" || state.routine;
    list.replaceChildren(...[
      viewLink(state.answered, past),
      ...sections(rows, state.sort, card),
      !rows.length && filtered
        ? emptyState("◌", "Nothing matches this filter",
                     "Widen the filter — there are items elsewhere.")
        : null,
      rows.length && state.answered
        ? settledMore(state.snap, (snap) => { take(snap); renderList(); }) : null,
    ].filter(Boolean));
  }

  wantSettled(SETTLED_PAGE);
  const failure = await loadQuestions().then(take, (err) => err);
  if (failure) list.replaceChildren(emptyState("✕", "Couldn't load decisions", failure.message));
  else { renderList(); order.first(); }
  if (query.focus) landOnDecision(list, query.focus);

  // A repaint would take the focus out of an answer being typed (and drop a phone's keyboard), so
  // a new list waits until no control in here holds it.
  let deferred = null;
  const typingHere = () => {
    const a = document.activeElement;
    return Boolean(a && list.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName));
  };
  const paint = (snapshot) => {
    if (typingHere()) { deferred = snapshot; return; }
    deferred = null;
    take(snapshot);
    renderList();
  };
  const unsubscribe = subscribeQuestions(paint);
  list.addEventListener("focusout", () => {
    // focusout fires before the focus settles on the next node
    setTimeout(() => { if (deferred && !typingHere()) paint(deferred); }, 0);
  });
  return () => { unsubscribe(); pending.destroy(); wantSettled(0); revokeCardBlobs(); };
}
