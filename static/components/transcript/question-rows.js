// The transcript's questions, answerable where they were asked. Each open question keeps its controls
// in one registry, so an answer given anywhere — here, the pinned panel, the Decisions page — settles
// the row.

import { answerForm } from "/static/components/decisions/answer-form.js";
import { md } from "/static/components/ui/prose.js";
import { el } from "/static/lib/util.js";

// A form this young may be newer than the list of open questions it is checked against.
const FRESH_MS = 3000;

/** The question rows of one transcript. `answer(qid, text, decision)` posts an answer; without it a
 *  question is read-only. */
export function createQuestionRows(answer) {
  const open = new Map();   // qid -> { controls, created }

  function closeQuestion(qid, note) {
    const form = open.get(qid);
    if (!form) return;
    open.delete(qid);
    if (note) form.controls.replaceChildren(el("span", { class: "faint small" }, note));
    else form.controls.remove();
  }

  function answerable(p, head, settledNote, formOpts) {
    const form = answerForm(p, {
      ...formOpts,
      defaultLine: false,   // the head states the default already
      submitText: (text, _intermediate, decision) => answer(p.qid, text, decision),
      onSuccess: (text) => closeQuestion(p.qid, `✅ answered: ${text}${settledNote}`),
    });
    open.set(p.qid, { controls: form.node, created: Date.now() });
    return el("div", { class: "ev question" }, el("div", {}, head), form.node);
  }

  function questionNode(ev) {
    const p = ev.payload;
    const head = questionHead(p);
    if (!answer || !p.qid) return el("div", { class: "ev question" }, head);
    if (p.mode !== "deferred") {
      // The run view's pinned panel owns the one full form of a BLOCKING question. This row adds
      // its one-click buttons, because the panel is at the top of the page and a followed tail is
      // read at the bottom.
      if (!(p.options?.length || (Array.isArray(p.request) && p.request.length))) {
        return el("div", { class: "ev question" }, head);
      }
      return answerable(p, head, "", { quick: true });
    }
    const formOpts = { placeholder: "answer here — or on the Decisions page… (Ctrl+Enter sends)" };
    return answerable(p, head, " (queued for the next run)", formOpts);
  }

  /** Settle every row whose question is not in `stillOpen` (qids, as read at `fetchedAt`): it was
   *  answered elsewhere or consumed by a later run. */
  function reconcileQuestions(stillOpen, fetchedAt = Date.now()) {
    for (const [qid, form] of [...open]) {
      if (stillOpen.has(qid) || fetchedAt - form.created < FRESH_MS) continue;
      closeQuestion(qid, "✓ settled (answered on the Decisions page or in a later run)");
    }
  }

  return { questionNode, closeQuestion, reconcileQuestions };
}

function questionHead(p) {
  const label = p.type === "util-approval" ? `${p.mode} · util approval` : p.mode;
  return el("div", {}, el("div", { class: "evlabel" }, `❓ [${label}]`),
    md(p.question || "", "md prose"),
    p.options?.length
      ? el("div", { class: "faint small" }, `options: ${p.options.join(" | ")}`) : null,
    p.default
      ? el("div", { class: "faint small" }, `without an answer: ${p.default}`) : null);
}
