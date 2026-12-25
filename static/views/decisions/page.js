// Decisions: what waits on you across routines — blocking questions, deferred ones, standing
// proposals, the self-audit report's open decisions — in ONE answering surface, grouped by CLASS
// and priority. Keyboard-first: the first pending item autofocuses, Enter submits, ↑/↓ move, 1–9
// pick an option. Filter and sort wait behind one menu; what you ANSWERED is its own view
// (#/questions?view=answered), one folded row per decision, so the inbox shows only asks.
//
// The categories — groups, filter chips, ordering, urgency — live in components/decisions/taxonomy.js.
// PROPOSALS (R2425) wait on nothing: below the rest, with no urgency affordance and an absolute
// `asked` stamp, because a proposal that has sat three weeks is not late.

import { replaceHash } from "/static/lib/router.js";
import { api } from "/static/data/api.js";
import { loadQuestions, subscribeQuestions, wantSettled } from "/static/data/questions-store.js";
import { SETTLED_PAGE, settledMore } from "/static/views/decisions/settled-more.js";
import { pendingBand } from "/static/views/decisions/pending.js";
import { answerForm } from "/static/components/decisions/answer-form.js";
import { settledCard } from "/static/views/decisions/settled-card.js";
import { questionText } from "/static/views/decisions/question-body.js";
import { configProposal } from "/static/components/decisions/config-proposal.js";
import { attentionBlock } from "/static/components/decisions/attention-block.js";
import { answeredChips, lifecycleControls, proofNote }
  from "/static/views/decisions/lifecycle.js";
import { summaryLine } from "/static/lib/md.js";
import { fmtAbs, waitPhrase } from "/static/lib/format.js";
import { act, chip, el, emptyState, groupHead, skeleton, when } from "/static/lib/util.js";
import { moreMenu } from "/static/components/ui/more-menu.js";
import { TERMINAL } from "/static/lib/states.js";
import { FILTERS, GROUPS, QTYPE_CHIPS, SORTS, counted, disposed, expiringSoon, inHistory,
  isBlocking, kindOf, sortQuestions, waitsOnYou } from "/static/components/decisions/taxonomy.js";

// F621: a decision born as a REPORT — the chip names the report and who acts once he answers,
// which the question text alone does not say.
const reportChip = (q) => (q.type === "report"
  ? chip(`report ${q.report || ""}${q.report_target ? ` → ${q.report_target}` : " → triage"}`,
         "partial")
  : null);
// The question's rendering (markdown, ref links, q-… card links) is views/decisions/question-body.js.
import { landOnDecision, qidTag } from "/static/views/decisions/refs.js";
// each decision links its OWN home: a conversation's page lives under #/conversations,
// a detached task's surface is its owning conversation (the task itself has no page)
const sourceLink = (q) => (q.conversation ? el("a", { href: `#/conversations/${q.routine}` }, q.routine)
  : q.background ? (q.owner
      ? el("a", { href: `#/conversations/${q.owner}`, title: "the conversation that launched this background task" },
          `${q.routine} (background)`)
      : el("span", { class: "muted" }, `${q.routine} (background)`))
  : el("a", { href: `#/routine/${q.routine}` }, q.routine));

export async function render(view, query = {}) {
  // the keys mean something only while a card is open to answer
  const kbdHint = el("div", { class: "kbd-hint", hidden: true },
    el("kbd", {}, "↵"), " answer · ", el("kbd", {}, "↑"), el("kbd", {}, "↓"), " move · ",
    el("kbd", {}, "1"), "–", el("kbd", {}, "9"), " pick option");
  const countLine = el("div", { class: "sub q-count" });   // the page's answer: does anything wait on me?
  const menu = moreMenu("Filter and sort decisions", [], { face: "Filter" });
  view.append(el("div", { class: "page-head" },
    el("div", {}, el("h1", {}, "Decisions"), countLine), el("div", { class: "row" }, kbdHint, menu)));

  // filter + routine + view live in the URL (#/questions?filter=…&routine=…&view=answered) so a
  // routine page's "answer" link can deep-link straight to its own open decisions
  const state = { filter: query.filter || "all", routine: query.routine || "", sort: "priority",
                  answered: query.view === "answered", items: [], snap: null };
  const take = (snapshot) => { state.snap = snapshot; state.items = snapshot.items; };
  const syncURL = () => replaceHash("#/questions", {
    ...(state.filter !== "all" ? { filter: state.filter } : {}),
    ...(state.routine ? { routine: state.routine } : {}),
    ...(state.answered ? { view: "answered" } : {}) });
  // History rows (`inHistory`) fold — which you opened survives a repaint; a card answered on
  // THIS visit stays where it was, unfolded, under the hand that answered — the next visit files it.
  const opened = new Set();
  const answeredHere = new Set();

  const filterChips = new Map();
  const chipRow = el("div", { class: "row", style: "gap:6px" });
  for (const [key, label] of FILTERS) {
    const b = el("button", { class: "btn small" }, `${label} `, el("span", { class: "msg-tab-n" }));
    b.onclick = () => { state.filter = key; syncURL(); renderList(); };
    filterChips.set(key, b);
    chipRow.append(b);
  }
  const routineSel = el("select", { class: "small" });
  routineSel.onchange = () => { state.routine = routineSel.value; syncURL(); renderList(); };
  const sortSel = el("select", { class: "small" });
  for (const [key, label] of SORTS) sortSel.append(el("option", { value: key }, `sort: ${label}`));
  sortSel.onchange = () => { state.sort = sortSel.value; renderList(); };
  menu.pop.append(chipRow, el("div", { class: "row", style: "gap:8px" }, routineSel, sortSel));

  // F328: creations a SCHEDULED run proposed — it had no user in the loop, so it queued
  // instead of creating. Above the decisions because nothing happens until one is clicked.
  // A decided proposal leaves the badge at once rather than at the next bus event.
  const pending = pendingBand({ onChanged: () => loadQuestions().catch(() => {}) });
  view.append(pending.node);

  const list = el("div", { class: "mt" });
  list.append(skeleton(), skeleton());
  view.append(list);

  const inputs = [];   // answer inputs, in render order, for ↑/↓ focus moves

  function focusAt(i) {
    const input = inputs[Math.max(0, Math.min(inputs.length - 1, i))];
    if (input) { input.focus(); input.scrollIntoView({ block: "center", behavior: "smooth" }); }
  }

  function visible() {
    let qs = state.items;
    // snoozed items live in their own bucket — hidden from every other view of the inbox
    if (state.filter === "snoozed") qs = qs.filter((q) => q.snoozed);
    else {
      qs = qs.filter((q) => !q.snoozed);
      if (state.filter !== "all") qs = qs.filter((q) => kindOf(q) === state.filter);
    }
    if (state.routine) qs = qs.filter((q) => q.routine === state.routine);
    return sortQuestions(qs, state.sort);
  }

  function syncToolbar() {
    // The counts are of what WAITS — `counted` (taxonomy), which reads GROUPS' own `waits`
    // flag: not every unsnoozed row (a fleet of settled proposals read "All · 12"), and not
    // every un-answered one either (Undelivered and Unapplied wait on HIM, answered already).
    const open = state.items.filter((q) => !q.snoozed && counted(q));
    const counts = { all: open.length,
                     snoozed: state.items.filter((q) => q.snoozed).length };
    for (const q of open) counts[kindOf(q)] = (counts[kindOf(q)] || 0) + 1;
    // A chip with nothing behind it is HIDDEN, not greyed: nine zero chips read as nine things to
    // check. `All` and the chip in force always show, so the filter you are in stays visible.
    for (const [key, b] of filterChips) {
      const n = counts[key] || 0;
      b.lastChild.textContent = String(n);
      b.classList.toggle("primary", state.filter === key);
      b.hidden = key !== "all" && key !== state.filter && n === 0;
    }
    kbdHint.hidden = state.answered || !open.some((q) => !disposed(q));
    countLine.replaceChildren(state.answered ? "What you answered, and what became of it."
      : open.length ? el("span", { class: "word summons" }, waitPhrase(open.length))
        : "Nothing waits on you.");
    menu.note.textContent = state.filter !== "all" || state.routine ? "filtered" : "";
    const routines = [...new Set(state.items.map((q) => q.routine))].sort();
    routineSel.replaceChildren(el("option", { value: "" }, "all routines"),
      ...routines.map((r) => el("option", { value: r }, r)));
    routineSel.value = routines.includes(state.routine) ? state.routine : "";
  }

  function renderList({ focus = false } = {}) {
    syncToolbar();
    inputs.length = 0;
    list.replaceChildren();
    const all = visible();
    const past = all.filter(inHistory);
    const qs = state.answered ? past : all.filter((q) => !inHistory(q) || answeredHere.has(q.qid));
    if (state.answered) list.append(el("a", { class: "q-back", href: "#/questions" }, "‹ What waits on you"));
    else if (past.length) {
      const unproven = past.filter((q) => GROUPS.find(([n]) => n === "Unproven")[2](q)).length;
      list.append(el("a", { class: "q-history-link", href: "#/questions?view=answered" },
        `${past.length} answered ›`,
        unproven ? el("span", { class: "word warn" }, `${unproven} not shown to have landed yet`) : null));
    }
    if (!qs.length) {
      if (state.filter !== "all" || state.routine) list.append(emptyState("◌", "Nothing matches this filter", "Widen the filter — there are items elsewhere."));
      return;
    }
    if (state.sort === "priority") {
      let i = 0;
      for (const [noun, explain, match, waits] of GROUPS) {
        const members = qs.filter(match);
        if (!members.length) continue;
        list.append(groupHead(noun, members.length, explain, { waits }));
        for (const q of members) list.append(item(q, i++));
      }
    } else {
      qs.forEach((q, i) => list.append(item(q, i)));
    }
    const more = state.answered
      && settledMore(state.snap, (snap) => { take(snap); renderList(); });
    if (more) list.append(more);
    if (focus) focusAt(0);
  }

  async function load({ focus = true } = {}) {
    try { take(await loadQuestions()); }
    catch (err) { list.replaceChildren(emptyState("✕", "Couldn't load decisions", err.message)); return; }
    renderList({ focus });
  }

  // The config bridge — the factory both card shapes call — lives in
  // components/decisions/config-proposal.js: three PATCH surfaces (a routine, a conversation, the
  // INSTANCE) and the honesty gate that verifies every key actually landed.
  const proposal = (q, opts) => configProposal(q, {
    ...opts,
    onApplied: () => {   // applied is answered: the receipt stays where the hand was
      answeredHere.add(q.qid);
      q.answered = true;
      syncToolbar();
    },
  });

  function item(q, index) {
    // Already answered (the inbox file exists; the routine consumes it on its next turn/run):
    // show the settled state instead of re-asking — reloads must not resurrect it as open.
    if (disposed(q)) {
      // The RECEIPT is its own component (views/decisions/settled-card.js): what you said and what
      // became of it, the revise affordance, and a config proposal answering did not apply. The
      // meta row and the question's rendering are built HERE, because the open card below builds
      // the same row and a second construction of it is a second place for the chips to drift.
      const [fate, ...more] = answeredChips(q);
      return settledCard(q, {
        proposal, opened, open: !inHistory(q) || answeredHere.has(q.qid),   // still yours: unfolded
        line: [el("span", { class: "q-line-text" }, summaryLine(q.question, "(no question)")),
          el("span", { class: "word quiet" }, fate.textContent.replaceAll(" · ", ", ")),
          el("span", { class: "faint small" }, when(q.consumed || q.asked, { mode: "rel" }))],
        meta: el("div", { class: "q-meta" }, q.meta ? chip("meta", "meta") : null,
          QTYPE_CHIPS[q.type] ? chip(...QTYPE_CHIPS[q.type]) : null, reportChip(q), ...more, sourceLink(q), qidTag(q),
          q.asked ? el("span", {}, "asked ", when(q.asked)) : null,
          q.consumed ? el("span", { class: "faint small" }, "read ", when(q.consumed)) : null),
        question: questionText(q, state.items),
      });
    }
    const runBits = q.run_id ? [
      el("a", { href: `#/run/${q.run_id}` }, "view run"),
      q.run_state && TERMINAL.has(q.run_state)
        ? el("span", { class: "faint small" }, "run already ended — the answer feeds the next one") : null,
    ] : [];
    // Lifecycle controls beside the answer — DECLINE (the first-class no, R2197), defer-to-
    // next-run and snooze: the three ways a card leaves this page without an answer in prose.
    // Their own component (views/decisions/lifecycle.js): none is the answer protocol the
    // form owns. `panel`/`controls`/`form` are declared below and reached at CLICK time.
    const lifecycle = lifecycleControls(q, {
      settle: (label, note, cls = "partial") => {
        answeredHere.add(q.qid);
        panel.classList.remove("warn");
        controls.replaceChildren(el("div", { class: "flow-note" },
          chip(label, cls), el("span", {}, note)));
      },
      refresh: () => renderList(),
      syncToolbar,
      reason: () => form.input.value,
    });
    // "answer & run now": the operator's deliberate fire beside the answer — a manual run,
    // the same as the routine page's Run now. Only for a deferred routine question whose
    // run has ended: a blocking one resumes its own run, a meta one is self-audit's, and a
    // live run drains the answer at its next turn boundary. Nothing fires on its own —
    // an answer WAITS for the next scheduled run unless this button is the one clicked.
    let wantRun = false;
    let firedRunId = null;
    const canRunNow = !q.meta && q.mode !== "blocking" && !q.conversation && !q.background
      && (!q.run_state || TERMINAL.has(q.run_state));
    const runNow = canRunNow ? el("button", { class: "btn small", "data-answer-run-now": "",
      title: "file this answer AND start one run of the routine now (a manual run) — "
        + "otherwise the answer waits for its next scheduled run" }, "answer & run now") : null;
    // the run started by hand may take a one-line BRIEF, which it answers for instead of its
    // recipe's Done when — the same optional line the routine page's Run now offers
    const briefIn = canRunNow ? el("input", { type: "text", class: "run-brief tight",
      maxlength: "300", placeholder: "brief for that run (optional)", "data-answer-brief": "",
      "data-nopersist": true,
      title: "one job for the run \"answer & run now\" starts — leave it empty for an ordinary run" })
      : null;
    const form = answerForm(q, {
      control: "input",
      placeholder: "your answer…  (↵ to send)",
      numbered: true,
      defaultLine: false,          // the panel body renders the default line below
      onArrow: (d) => focusAt(index + d),
      submitText: async (text, _intermediate, decision) => {
        firedRunId = null;
        const brief = wantRun ? (briefIn?.value || "").trim() : "";
        const result = await api(`/api/questions/${q.qid}/answer`,
          { method: "POST", body: { ...(decision ? { decision } : { text }),
                                    ...(wantRun ? { run_now: true } : {}),
                                    ...(brief ? { brief } : {}) } });
        firedRunId = result.run_id || null;
        return result;
      },
      toastText: () => (q.mode === "blocking" ? "answered — the run resumes"
        : q.meta ? "recorded — the next self-audit run acts on it"
        : firedRunId ? "answered — a run is starting now"
        : "answered — the next run picks it up"),
      // Mark answered in place: a deferred question's pending file is only consumed when
      // its routine next runs, so a reload would still list it — that would read as
      // "didn't work".
      onSuccess: (text) => {
        panel.classList.remove("warn");
        controls.replaceChildren(el("div", { class: "flow-note" },
          chip(firedRunId ? "answered, run started" : "answered, queued", "ok"),
          el("span", {}, `“${text}” → inbox → consumed by the ${q.mode === "blocking" ? "waiting run"
            : firedRunId ? "run starting now" : "next run"}`)));
        // R2189: a card with an UNAPPLIED `config_patch` STAYS, keeping its `approve & apply`
        // button — answering never applies a patch. Marking `q.answered` routes the next paint
        // to the settled receipt, which mounts the proposal too (`settledConfig`).
        answeredHere.add(q.qid);
        Object.assign(q, { answered: true, answer: text });
        if (q.config_patch && !q.meta && !q.config_patch_applied) {
          controls.append(el("div", { class: "small faint mt" },
            "the proposed config change was NOT applied — answering never applies it. "
            + (q.config_target_gone ? "Its target is gone." : q.config_patch_unfit ? "It cannot be applied as filed." : "Use “approve & apply” above.")));
        }
        syncToolbar();
        // A repaint while the answer was in flight rebuilt `inputs` without this box — and
        // splicing at index -1 would drop the LAST question's box from the ↑/↓ order instead.
        const at = inputs.indexOf(form.input);
        if (at >= 0) inputs.splice(at, 1);
        focusAt(index);          // move on to the next open question
      },
      extraControls: [briefIn, runNow, ...lifecycle].filter(Boolean),
    });
    if (runNow) runNow.onclick = () => { wantRun = true; form.submit(false); };
    inputs.push(form.input);
    const controls = el("div", {}, form.node);
    // The config proposal (its factory is above) mounts its own copy here. It is built before
    // `panel` exists, so `clearWarn` reaches the panel through the slot rather than closing
    // over a name still in its temporal dead zone.
    const configSlot = el("div", {});
    const configBar = proposal(q, {
      host: controls, clearWarn: () => configSlot.closest(".question-item")?.classList.remove("warn"),
    });
    if (configBar) configSlot.append(configBar);
    const panel = el("div", { class: `panel question-item${isBlocking(q) ? " warn" : ""}` },
      el("div", { class: "q-meta" },
        expiringSoon(q) ? el("span", { class: "word err" }, "expiring") : null,
        q.meta ? chip("meta", "meta") : null,
        QTYPE_CHIPS[q.type] ? chip(...QTYPE_CHIPS[q.type]) : null,
        reportChip(q),
        isBlocking(q) ? el("span", { class: "word summons q-blocking" }, "Blocking") : null,
        q.snoozed ? el("span", { class: "word quiet" }, "snoozed") : null,
        sourceLink(q), qidTag(q),
        // Where a PROPOSAL differs from an ask (R2425): `when()`'s self-refreshing age ("3w
        // ago") reads as lateness, and nothing waits on a proposal — it shows its filing date.
        q.asked
          ? (waitsOnYou(q) ? el("span", { class: "faint" }, when(q.asked, { mode: "rel" }))
              : el("span", { class: "faint small",
                             title: "filed by a run that has ended — nothing consumes this "
                                    + "answer until you decide, or until the routine runs again" },
                  "filed ", el("span", { class: "when" }, fmtAbs(q.asked))))
          : null,
        q.snoozed && q.snoozed_until
          ? el("span", { class: "faint small" }, "returns ", when(q.snoozed_until, { mode: "rel" })) : null,
        q.mode === "blocking" && q.expires
          ? el("span", { class: "faint small", title: "when the run continues without an answer" },
              "continues without you ", when(q.expires, { mode: "rel" })) : null,
        ...runBits),
      attentionBlock(q.attention),   // D289: the asking run's classes lead the card's context
      questionText(q, state.items),
      q.default ? el("div", { class: "faint small mt",
        title: "what the routine does if this stays unanswered" },
        `↪ without an answer: ${q.default}`) : null,
      configSlot,
      controls);
    // ONE RENDERING PER DECISION (D325): the card's own controls render through A2UI; agents
    // read `GET /api/questions/{qid}/a2ui`, never a second copy beside the card.
    return panel;
  }

  wantSettled(SETTLED_PAGE);   // the one reader that shows history asks for it (F810)
  await load();
  if (query.focus) landOnDecision(list, query.focus);   // a q-… link's landing
  // A READER of the shared questions store (questions-store.js), which owns the bus listener and
  // coalesces refreshes. A repaint would yank focus out of an answer being typed (on a phone it
  // drops the keyboard), so it waits while an answer control here holds focus.
  let deferred = null;
  const typingHere = () => {
    const a = document.activeElement;
    return Boolean(a && list.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName));
  };
  const paint = (snapshot) => {
    if (typingHere()) { deferred = snapshot; return; }
    deferred = null;
    take(snapshot);
    renderList({ focus: false });
  };
  const unsubscribe = subscribeQuestions(paint);
  list.addEventListener("focusout", () => {
    // focusout fires before focus settles on the next node — re-check on the next tick
    setTimeout(() => { if (deferred && !typingHere()) paint(deferred); }, 0);
  });
  return () => { unsubscribe(); wantSettled(0); };
}
