// The CLOSING asks a finished run left behind, answered on its finish banner: questions the run did
// its work WITHOUT, put where the reader learns what it did. The engine selects them into the
// finish event's `closing_asks`; a run without any has no such key and gets no block.

import { api } from "/static/data/api.js";
import { act, el } from "/static/lib/util.js";
import { answerForm } from "/static/components/decisions/answer-form.js";
import { loadQuestions } from "/static/data/questions-store.js";

/** The receipt for an answered closing ask: what you said, and an editor to change it. A revision
 *  rewrites an answer still queued and re-queues one a run already read. */
function receipt(qid, text) {
  const node = el("div", {});
  const show = (said) => {
    const revise = el("button", { class: "btn small",
      title: "change what you answered — a decision a run already read is re-queued so the "
             + "next one sees the amendment" }, "revise");
    revise.onclick = () => edit(said);
    node.replaceChildren(
      el("div", { class: "flow-note" }, el("span", {}, `“${said}” → it reaches the next run`)),
      el("div", { class: "row mt" }, revise));
  };
  const edit = (said) => {
    const box = el("textarea", { class: "answer-input", rows: "3",
                                 "data-persist": `revise-${qid}` });
    box.value = said;
    const save = el("button", { class: "btn small primary" }, "save revision");
    const cancel = el("button", { class: "btn small" }, "cancel");
    cancel.onclick = () => show(said);
    save.onclick = () => {
      const next = box.value.trim();
      if (!next) return;
      act([save, cancel], async () => {
        await api(`/api/questions/${qid}/revise`, { method: "POST", body: { text: next } });
        show(next);
      });
    };
    node.replaceChildren(box, el("div", { class: "row mt" }, save, cancel));
    box.focus();
  };
  show(text);
  return node;
}

/** Replace the form of each ask the server reports as answered: the finish payload is written
 *  once, so an ask answered since is still in it as an open one.
 *
 *  Only that positive fact settles a slot. A missing row does not: the read may be partial, and
 *  taking away the one control the reader came for needs certainty. A failed read changes nothing. */
function settleAnswered(slots) {
  loadQuestions().then(({ items }) => {
    const rows = new Map((items || []).map((q) => [q.qid, q]));
    for (const [qid, slot] of slots) {
      const row = rows.get(qid);
      if (!row?.answered) continue;
      slot.replaceChildren(row.answer ? receipt(qid, row.answer)
        : el("div", { class: "flow-note", "data-settled-ask": qid },
            el("span", {}, "already answered — what was said is on the Decisions page")));
    }
  }).catch(() => { /* an unreachable store leaves every form as it was */ });
}

/** The block for one finish banner, or null when there are none. `asks` is the payload's
 *  `closing_asks`: `{qid, question, options?, default?}` in ask order, each answered on its own. */
export function closingAsks(asks) {
  const rows = (asks || []).filter((a) => a && a.qid && a.question);
  if (!rows.length) return null;
  const box = el("div", { class: "closing-asks", "data-closing-asks": String(rows.length) },
    // questions under a finished run would otherwise read as something that went wrong
    el("div", { class: "muted small prose" },
      rows.length === 1
        ? "One question this run left you — it finished without the answer; your answer shapes "
          + "the next run."
        : `${rows.length} questions this run left you — it finished without the answers; they `
          + "shape the next run."));
  const slots = new Map();   // qid -> the element holding its form, then its receipt
  for (const { qid, question, options, default: fallback } of rows) {
    const slot = el("div", {});
    slot.append(answerForm({ qid, question, options: options || [], default: fallback || "" }, {
      toastText: () => "answer sent — it reaches the next run",
      onSuccess: (text) => slot.replaceChildren(receipt(qid, text)),
    }).node);
    slots.set(qid, slot);
    box.append(el("div", { class: "closing-ask", "data-qid": qid },
      el("div", { class: "prose" }, question), slot));
  }
  settleAnswered(slots);
  return box;
}
