// The card of a decision that still asks: its context, the config change it proposes, the answer
// form, and the controls that dispose of it without an answer.

import { answerForm } from "/static/components/decisions/answer-form.js";
import { attentionBlock } from "/static/components/decisions/attention.js";
import { expiringSoon, isBlocking, waitsOnYou } from "/static/components/decisions/taxonomy.js";
import { fmtAbs } from "/static/lib/format.js";
import { TERMINAL } from "/static/lib/states.js";
import { chip, el, when } from "/static/lib/util.js";
import { questionText, sourceLink, typeChips } from "/static/views/decisions/card-parts.js";
import { lifecycleControls } from "/static/views/decisions/lifecycle.js";
import { postAct } from "/static/views/decisions/question-act.js";
import { qidTag } from "/static/views/decisions/refs.js";

const ended = (q) => Boolean(q.run_state) && TERMINAL.has(q.run_state);

/** When it was asked. A proposal shows its filing date instead of an age: nothing waits on it, and
 *  an age reads as lateness. */
const askedAt = (q) => (waitsOnYou(q)
  ? el("span", { class: "faint" }, when(q.asked, { mode: "rel" }))
  : el("span", { class: "faint small",
                 title: "filed by a run that has ended — nothing consumes this "
                        + "answer until you decide, or until the routine runs again" },
      "filed ", el("span", { class: "when" }, fmtAbs(q.asked))));

const metaRow = (q) => el("div", { class: "q-meta" },
  expiringSoon(q) ? el("span", { class: "word err" }, "expiring") : null,
  ...typeChips(q),
  isBlocking(q) ? el("span", { class: "word summons q-blocking" }, "Blocking") : null,
  q.snoozed ? el("span", { class: "word quiet" }, "snoozed") : null,
  sourceLink(q), qidTag(q),
  q.asked ? askedAt(q) : null,
  q.snoozed && q.snoozed_until
    ? el("span", { class: "faint small" }, "returns ", when(q.snoozed_until, { mode: "rel" })) : null,
  q.mode === "blocking" && q.expires
    ? el("span", { class: "faint small", title: "when the run continues without an answer" },
        "continues without you ", when(q.expires, { mode: "rel" })) : null,
  q.run_id ? el("a", { href: `#/run/${q.run_id}` }, "view run") : null,
  q.run_id && ended(q)
    ? el("span", { class: "faint small" }, "run already ended — the answer feeds the next one")
    : null);

/** "answer & run now" with the one-line brief its run may take, or null where an answer already
 *  has a reader: a blocking question resumes its own run, an audit decision is the audit's, a
 *  conversation resumes, and a live run reads the answer at its next turn. */
function runNowControls(q) {
  if (q.meta || q.mode === "blocking" || q.conversation || q.background
      || (q.run_state && !ended(q))) return null;
  return {
    brief: el("input", { type: "text", class: "run-brief tight",
      maxlength: "300", placeholder: "brief for that run (optional)", "data-answer-brief": "",
      "data-nopersist": true,
      title: "one job for the run \"answer & run now\" starts — leave it empty for an ordinary run" }),
    button: el("button", { class: "btn small", "data-answer-run-now": "",
      title: "file this answer AND start one run of the routine now (a manual run) — "
        + "otherwise the answer waits for its next scheduled run" }, "answer & run now"),
  };
}

/** Why an answered card still carries its proposal, or null when it carries none. */
const notApplied = (q) => (q.config_patch && !q.meta && !q.config_patch_applied
  ? el("div", { class: "small faint mt" },
      "the proposed config change was NOT applied — answering never applies it. "
      + (q.config_target_gone ? "Its target is gone."
        : q.config_patch_unfit ? "It cannot be applied as filed."
          : "Use “approve & apply” above."))
  : null);

/** The card for `q`. `page` is what the card needs of the page it sits on:
 *  `items` (its rows, for links), `order` (answer-order.js), `proposal(q, opts)` (the config-change
 *  band), `answered(q)` (keep this card where it is and recount), `syncToolbar()`, `refresh()`
 *  (repaint the list), and `refused()` (a 409: the server's state has moved on, re-read it). */
export function openCard(q, page) {
  const warnOff = () => panel.classList.remove("warn");
  const post = async (verb, body) => {
    try { return await postAct(q, verb, body); }
    catch (err) {
      if (err.status === 409) { form.input.blur(); page.refused(); }
      throw err;
    }
  };
  const runNow = runNowControls(q);
  let wantRun = false;
  let startedRun = null;
  const form = answerForm(q, {
    control: "input",
    placeholder: "your answer…  (↵ to send)",
    numbered: true,
    attach: true,                // the answer may be a photograph of the thing being asked about
    defaultLine: false,          // the card states it above the form
    onArrow: (step) => page.order.move(form.input, step),
    submitText: async (text, _intermediate, decision, attachments = []) => {
      const brief = wantRun ? runNow.brief.value.trim() : "";
      const result = await post("answer", { ...(decision ? { decision } : { text }),
                                            ...(attachments.length ? { attachments } : {}),
                                            ...(wantRun ? { run_now: true } : {}),
                                            ...(brief ? { brief } : {}) });
      startedRun = result.run_id || null;
    },
    toastText: () => (q.mode === "blocking" ? "answered — the run resumes"
      : q.meta ? "recorded — the next self-audit run acts on it"
      : startedRun ? "answered — a run is starting now"
      : "answered — the next run picks it up"),
    // marked in place: the answer waits in the inbox until the routine runs, so the card is still
    // listed and would read as if the answer had not been taken
    onSuccess: (text) => {
      warnOff();
      const reader = q.mode === "blocking" ? "waiting run"
        : startedRun ? "run starting now" : "next run";
      controls.replaceChildren(el("div", { class: "flow-note" },
        chip(startedRun ? "answered, run started" : "answered, queued", "ok"),
        el("span", {}, `“${text}” → inbox → consumed by the ${reader}`)),
        ...[notApplied(q)].filter(Boolean));
      Object.assign(q, { answered: true, answer: text });
      page.answered(q);
      page.order.leave(form.input);
    },
    extraControls: [runNow?.brief, runNow?.button, ...lifecycleControls(q, {
      post,
      settle: (label, note, cls = "partial") => {
        warnOff();
        controls.replaceChildren(el("div", { class: "flow-note" },
          chip(label, cls), el("span", {}, note)));
        page.answered(q);
      },
      refresh: page.refresh,
      syncToolbar: page.syncToolbar,
      reason: () => form.input.value,
    })],
  });
  if (runNow) {
    // the wish belongs to this one click: a send that filed nothing must not leave the next one
    // starting a run
    runNow.button.onclick = async () => {
      wantRun = true;
      try { await form.submit(false); } finally { wantRun = false; }
    };
  }
  page.order.add(form.input);

  const controls = el("div", {}, form.node);
  const panel = el("div", { class: `panel question-item${isBlocking(q) ? " warn" : ""}` },
    metaRow(q),
    attentionBlock(q.attention),
    questionText(q, page.items),
    q.default ? el("div", { class: "faint small mt",
      title: "what the routine does if this stays unanswered" },
      `↪ without an answer: ${q.default}`) : null,
    el("div", {}, page.proposal(q, { host: controls, clearWarn: warnOff })),
    controls);
  return panel;
}
