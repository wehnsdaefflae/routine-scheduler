// The CLOSING asks a finished run left behind, answered on its finish banner: questions the run did
// its work WITHOUT, put where the reader learns what it did. The engine selects them into the
// finish event's `closing_asks`; a run without any has no such key and gets no block.

import { api } from "/static/data/api.js";
import { act, el } from "/static/lib/util.js";
import { answerForm } from "/static/components/decisions/answer-form.js";
import { configProposal } from "/static/components/decisions/config-proposal.js";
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

/** Put the config change `ask`'s live row still offers above its form. Once per ask: painted anew,
 *  a change applied here would stand there as still to be approved. */
function offerChange(ask) {
  const { row, change, band: offered } = ask;
  if (offered) return;
  ask.band = configProposal(row, {
    host: change, clearWarn: () => {},
    // applying it IS the answer to an open ask, so its form gives way to the receipt
    onApplied: () => { if (!row.answered) reconcile(new Map([[row.qid, ask]])); },
  });
  if (ask.band) change.replaceChildren(ask.band, ask.hint);
}

/** Say whether the offered change can still be taken first. The row's own `answered` follows, since
 *  it decides whether applying files an answer or corrects the one there is. */
function settled(ask) {
  if (ask.row) ask.row.answered = true;
  ask.hint.textContent = "the proposed config change was NOT applied — answering never applies it; "
    + "approve it here while it is still offered";
}

/** Bring each ask up to its live row: the finish payload is written once, so an ask answered since
 *  is still in it as an open one, and it does not carry the change an ask proposes.
 *
 *  Only a positive fact settles a slot. A missing row does not: the read may be partial, and taking
 *  away the one control the reader came for needs certainty. A failed read changes nothing. */
function reconcile(asks) {
  loadQuestions().then(({ items }) => {
    const rows = new Map((items || []).map((q) => [q.qid, q]));
    for (const [qid, ask] of asks) {
      const row = rows.get(qid);
      if (!row) continue;
      ask.row ||= { ...row };       // the band's own copy: what is settled here is not the store's
      if (row.answered) {
        settled(ask);
        ask.slot.replaceChildren(row.answer ? receipt(qid, row.answer)
          : el("div", { class: "flow-note", "data-settled-ask": qid },
              el("span", {}, "already answered — what was said is on the Decisions page")));
      }
      offerChange(ask);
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
  const live = new Map();   // qid -> { slot: its form, then its receipt; change: what it proposes }
  for (const { qid, question, options, default: fallback } of rows) {
    const slot = el("div", {}), change = el("div", {});
    const ask = { slot, change, hint: el("div", { class: "small faint mt" },
      "answering never applies it — take the change here first; afterwards it stays offered") };
    slot.append(answerForm({ qid, question, options: options || [], default: fallback || "" }, {
      toastText: () => "answer sent — it reaches the next run",
      onSuccess: (text) => { settled(ask); slot.replaceChildren(receipt(qid, text)); },
    }).node);
    live.set(qid, ask);
    box.append(el("div", { class: "closing-ask", "data-qid": qid },
      el("div", { class: "prose" }, question), change, slot));
  }
  reconcile(live);
  return box;
}
