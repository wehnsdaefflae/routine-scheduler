// The RECEIPT of a decision that is no longer a question: one folded row — the question's first
// line, what became of the answer, its age — whose fold holds the question, what was said, the way
// to revise it, and a config change that answering did not apply.
//
// The body is an A2UI surface (settled-surface.js). The revision box is this module's own element,
// lent to it, so a repaint keeps the typed text, its caret and its draft.

import { hostSlot } from "/static/a2ui/widgets-answer.js";
import { surfaceHost } from "/static/components/decisions/surface-host.js";
import { summaryLine } from "/static/lib/md.js";
import { el, queuedToast, toastError, when } from "/static/lib/util.js";
import { fateChips, proofLine } from "/static/views/decisions/answer-fate.js";
import { questionText, sourceLink, typeChips } from "/static/views/decisions/card-parts.js";
import { postAct } from "/static/views/decisions/question-act.js";
import { qidTag } from "/static/views/decisions/refs.js";
import { SETTLED_EVENTS, settledSurface } from "/static/views/decisions/settled-surface.js";

/** Why there is no answer: the routine that asked retracted the card, or another replaced it. */
function withdrawal({ superseded_by: fold }) {
  return fold?.by
    ? `superseded by ${fold.by}${fold.reason ? ` (${fold.reason})` : ""} — that card is the live one`
    : "retracted by the routine that asked — the premise it rested on no longer holds";
}

const readBy = (q) => (q.settled ? "→ read by the run that asked"
  : `→ inbox → consumed by the ${q.mode === "blocking" ? "waiting run"
      : q.ran_now ? "run starting now" : "next run"}`);

/** What was said, and the editor that changes it. A revision rewrites an answer still queued and
 *  re-queues one a run already read. */
function answerBody(q) {
  const node = el("div", {});
  const box = el("textarea", { class: "answer-input", rows: "3",
                               "data-persist": `revise-${q.qid}` });
  const fieldSlot = hostSlot(box);
  const show = (part, line) => surface.show((surfaceId) => settledSurface(
    { surfaceId, part, line, proof: proofLine(q), fieldSlot, qid: q.qid }));
  const receipt = () => show("receipt", `“${q.answer}” ${readBy(q)}`);

  // ONE revision in flight. The lock is data: a drawn button is a new element on every repaint.
  let saving = false;
  const lock = (on) => { saving = on; surface.set("/saving", on); };
  const save = async () => {
    const text = box.value.trim();
    if (!text || saving) return;
    lock(true);
    try {
      const res = await postAct(q, "revise", { text });
      Object.assign(q, { answer: text, settled: false });   // a run has to read the amendment
      show("receipt", `“${text}” → inbox → the next run reads this instead`);
      queuedToast(res, "revised — the next run reads the new answer");
    } catch (err) {
      toastError(err);
    } finally {
      lock(false);
    }
  };
  const surface = surfaceHost(node, {
    kind: "settled", qid: q.qid, what: "this receipt",
    handlers: {
      [SETTLED_EVENTS.revise]: () => { box.value = q.answer || ""; show("editor"); box.focus(); },
      [SETTLED_EVENTS.save]: save,
      [SETTLED_EVENTS.cancel]: receipt,
    },
  });
  if (q.withdrawn) show("withdrawn", withdrawal(q));
  else receipt();
  return node;
}

/** The unapplied config change, or null. The wrapper is the proposal's host, so applying replaces
 *  the "NOT applied" sentence together with the band. */
function unappliedChange(q, proposal) {
  const node = el("div", { class: "mt" });
  const band = proposal(q, { host: node, clearWarn: () => {} });
  if (!band) return null;
  node.append(el("div", { class: "small faint" },
    "the proposed config change was NOT applied — answering never applies it; "
    + "approve it here while it is still offered"), band);
  return node;
}

/** The receipt for `q`. `items` are the page's rows, for the links in its question; `open` unfolds
 *  one that still needs the operator; `opened` is the page's set of qids unfolded by hand, so a
 *  repaint keeps them; `proposal` builds the config-change band. */
export function settledCard(q, { items, proposal, open, opened }) {
  const [verdict, ...chips] = fateChips(q);
  const node = el("details", { class: "panel question-item answered",
                               open: open || opened.has(q.qid) },
    el("summary", { class: "q-line" },
      el("span", { class: "q-line-text" }, summaryLine(q.question, "(no question)")),
      el("span", { class: "word quiet" }, verdict.textContent.replaceAll(" · ", ", ")),
      el("span", { class: "faint small" }, when(q.consumed || q.asked, { mode: "rel" }))),
    el("div", { class: "q-meta" }, ...typeChips(q), ...chips, sourceLink(q), qidTag(q),
      q.asked ? el("span", {}, "asked ", when(q.asked)) : null,
      q.consumed ? el("span", { class: "faint small" }, "read ", when(q.consumed)) : null),
    questionText(q, items),
    el("div", { class: "mt" }, answerBody(q)),
    unappliedChange(q, proposal));
  node.addEventListener("toggle", () => opened[node.open ? "add" : "delete"](q.qid));
  return node;
}
