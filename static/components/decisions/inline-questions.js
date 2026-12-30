// The questions of a transcript, answerable where they were asked: the controls under a question row
// of the run page and under a question bubble of the chat. Each open question keeps its form in one
// registry, so an answer given anywhere — here, the pinned panel, the Decisions page — settles it.

import { answerForm } from "/static/components/decisions/answer-form.js";
import { proposalSlot } from "/static/components/decisions/config-proposal.js";
import { loadQuestions, subscribeQuestions } from "/static/data/questions-store.js";
import { el } from "/static/lib/util.js";

// A form this young may be newer than the list of open questions it is checked against.
const FRESH_MS = 3000;

/** The open questions of one transcript, asked by the routine or conversation `slug`.
 *  `answer(qid, text, decision, attachments)` posts an answer — `attachments` are the rels of the
 *  files it carries, already uploaded; without it every question is read-only.
 *  `placeholder` words the free-text field, `deferredNote` what a settled deferred answer adds to
 *  "answered". `stop()` ends it with the transcript it belongs to. */
export function inlineQuestions(answer, { slug, placeholder, deferredNote = "" }) {
  // qid -> { form, created, slot }: `slot` stands over the form and waits for the change the
  // question may propose; null where none is owed
  const open = new Map();
  let unsubscribe = null;

  /** Settle a question's controls: `note` stands in their place, and without one they go. */
  function closeQuestion(qid, note = "") {
    const { form, slot } = open.get(qid) ?? {};
    if (!form) return;
    open.delete(qid);
    slot?.remove();
    form.setSettled(note);
    if (!note) form.node.remove();
  }

  function openForm(p, settledNote, formOpts, slot = null) {
    const form = answerForm(p, {
      ...formOpts,
      defaultLine: false,   // the question's head states the default already
      submitText: (text, _intermediate, decision, attachments = []) =>
        answer(p.qid, text, decision, attachments),
      onSuccess: (text) => closeQuestion(p.qid, `✅ answered: ${text}${settledNote}`),
    });
    open.set(p.qid, { form, created: Date.now(), slot });
    return form.node;
  }

  /** Give each open form the config change its question proposes. The transcript's event does not
   *  carry it, only the filed record does, and that is written after the event. */
  function showProposals({ items }) {
    for (const q of items) {
      const entry = open.get(q.qid);
      if (!entry?.slot || entry.slot.firstChild || q.routine !== slug || q.answered) continue;
      const { slot } = entry;
      const controls = slot.parentElement;
      const proposal = proposalSlot(q, { onApplied: () => {
        // The change was the answer, so its receipt stands alone — also where the news of that
        // answer came first and settled the form already.
        open.delete(q.qid);
        controls.replaceChildren(slot);
      } });
      if (proposal) slot.append(proposal);
    }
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
    const slot = el("div", {});
    // a question in the thread is answered where it was asked, with a picture if that is the
    // answer: the same picker the composer beneath it offers
    const form = openForm(p, deferredNote, { placeholder, attach: true }, slot);
    unsubscribe ??= subscribeQuestions(showProposals);
    loadQuestions().catch(() => { /* the form stands; the next list that is read brings it */ });
    return el("div", {}, slot, form);
  }

  /** Settle every question that is not in `stillOpen` (qids, as read at `fetchedAt`): it was answered
   *  elsewhere or consumed by a later run. */
  function reconcileQuestions(stillOpen, fetchedAt = Date.now()) {
    for (const [qid, { created }] of [...open]) {
      if (stillOpen.has(qid) || fetchedAt - created < FRESH_MS) continue;
      closeQuestion(qid, "✓ settled (answered on the Decisions page or in a later run)");
    }
  }

  function stop() { unsubscribe?.(); unsubscribe = null; }

  return { questionControls, closeQuestion, reconcileQuestions, stop };
}
