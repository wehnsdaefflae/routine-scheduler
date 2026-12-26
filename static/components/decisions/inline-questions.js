// The questions of a transcript, answerable where they were asked: the controls under a question row
// of the run page and under a question bubble of the chat. Each open question keeps its form in one
// registry, so an answer given anywhere — here, the pinned panel, the Decisions page — settles it.

import { answerForm } from "/static/components/decisions/answer-form.js";

// A form this young may be newer than the list of open questions it is checked against.
const FRESH_MS = 3000;

/** The open questions of one transcript. `answer(qid, text, decision)` posts an answer; without it
 *  every question is read-only. `placeholder` words the free-text field, `deferredNote` what a
 *  settled deferred answer adds to "answered". */
export function inlineQuestions(answer, { placeholder, deferredNote = "" }) {
  const open = new Map();   // qid -> { form, created }

  /** Settle a question's controls: `note` stands in their place, and without one they go. */
  function closeQuestion(qid, note = "") {
    const form = open.get(qid)?.form;
    if (!form) return;
    open.delete(qid);
    form.setSettled(note);
    if (!note) form.node.remove();
  }

  function openForm(p, settledNote, formOpts) {
    const form = answerForm(p, {
      ...formOpts,
      defaultLine: false,   // the question's head states the default already
      submitText: (text, _intermediate, decision) => answer(p.qid, text, decision),
      onSuccess: (text) => closeQuestion(p.qid, `✅ answered: ${text}${settledNote}`),
    });
    open.set(p.qid, { form, created: Date.now() });
    return form.node;
  }

  /** The controls for one question event's payload, or null where it has none. */
  function questionControls(p) {
    if (!answer || !p.qid) return null;
    if (p.mode !== "deferred") {
      // The pinned panel owns the one full form of a BLOCKING question. The row adds its one-click
      // buttons, because a followed tail is read away from the panel; a free-text question has none.
      const choices = p.options?.length || (Array.isArray(p.request) && p.request.length);
      return choices ? openForm(p, "", { quick: true }) : null;
    }
    return openForm(p, deferredNote, { placeholder });
  }

  /** Settle every question that is not in `stillOpen` (qids, as read at `fetchedAt`): it was answered
   *  elsewhere or consumed by a later run. */
  function reconcileQuestions(stillOpen, fetchedAt = Date.now()) {
    for (const [qid, { created }] of [...open]) {
      if (stillOpen.has(qid) || fetchedAt - created < FRESH_MS) continue;
      closeQuestion(qid, "✓ settled (answered on the Decisions page or in a later run)");
    }
  }

  return { questionControls, closeQuestion, reconcileQuestions };
}
