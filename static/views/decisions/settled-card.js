// The SETTLED RECEIPT — one answered decision's card on the Decisions page.
//
// Extracted from `static/views/decisions/page.js`, which was at its size ceiling, and extracted along
// this seam rather than wherever there was room: a settled card is a RECEIPT and an open card is
// an ASK. They share only the meta row (which the caller passes in, because it builds the same
// row for both shapes); everything else is different work. The receipt answers "what did I say,
// and what became of it", offers the one affordance that still applies (revise), and keeps a
// config proposal alive that answering did not apply. The open card owns the answer protocol —
// the form, the lifecycle controls, "answer & run now" — and none of that is here.
//
// WHAT THE RECEIPT EXISTS FOR (F525). Before the durable record, consuming an answer deleted it:
// you answered, a run booted, and your own words were gone from the only surface that had shown
// them. A settled decision keeps its card, and stays REVISABLE — answering one of four questions
// and wanting to add the other three is an ordinary thing to do, not an error to be locked out
// of. The revise path posts to `POST /api/questions/{qid}/revise`, which rewrites an answer still
// queued in the inbox and re-queues one a run already read, so the next run reads the amendment.
//
// AND WHY THE PROPOSAL IS STILL OFFERED HERE (R2189, the operator's ruling: "only the button;
// answering warns and keeps the patch available"). Answering NEVER applies a `config_patch`, so a
// settled card whose patch is unapplied must keep offering it — without that, the proposal and
// its only control vanished the moment you answered. Reported twice, the second time on an option
// that read "Ja — Patch übernehmen", where the answer said yes and nothing happened.
//
// IT RENDERS THROUGH A2UI (D321 step 2). The receipt's body is no longer built as DOM here: it is
// DECLARED as a surface (`settled-surface.js`), fed to a `SurfaceStore` exactly as a transport
// would feed an agent's stream, and drawn by the protocol's renderer. The operator's order is
// that every ask surface renders through the protocol even where that means replumbing a card
// that works, and the receipt is the surface his own answer comes back to him on.
//
// IT IS THE CARD'S INTERNAL RENDERER, NOT A SECOND MODE. `settledCard(q, …)` returns the same
// panel node it always did, so `views/decisions/page.js` was not touched: a receipt the page opted
// into would leave two receipt shapes to keep in step, which is how one of them silently stops
// matching what the inbox holds.
//
// WHAT THE PROTOCOL CANNOT OWN. The revision box is this module's element, mounted into the
// surface through a `HostSlot`, because the renderer repaints a whole surface on every write to
// the data model — so an A2UI-drawn `TextField` is a NEW element after each write. This field's
// identity is a contract: `class="answer-input"` is what the phone layout rule sizes and what
// every surface locates it by, `data-persist="revise-<qid>"` is the key its draft is kept under,
// and a half-typed revision with a caret in it must survive the repaint the save lock causes.
//
// AND THE REVISION STILL TRAVELS ONE ROUTE. Every gesture is an A2UI agent EVENT, routed here:
// the `POST /api/questions/{qid}/revise` is this module's own call, so the one writer of a
// revision is where it has always been and the surface posts nothing.

import { api } from "/static/data/api.js";
import { dropSlot, hostSlot } from "/static/a2ui/widgets-answer.js";
import { el, queuedToast, toastError } from "/static/lib/util.js";
import { mountSurface } from "/static/a2ui/render.js";
import { proofNote, withdrawnRow } from "/static/views/decisions/lifecycle.js";
import { SETTLED_EVENTS, settledSurface } from "/static/views/decisions/settled-surface.js";
import { SurfaceStore } from "/static/a2ui/surface.js";

//: One surface id per CARD: a page of decisions draws one receipt per answered question, and an
//: id they shared is the integrity error the store is right to raise.
let cards = 0;

/** The receipt for an answered decision `q`: ONE folded row — `line` (the question's first
 * line, what became of the answer, its age) — whose fold holds the rest.
 *
 * `meta` is the card's meta row, built by the caller (the open card builds the same row, and a
 * second construction of it is a second place for the chips to drift).
 * `question` is the question's rendered prose, likewise the caller's: the page owns how a
 * question is rendered, including its markdown.
 * `open` unfolds a receipt that still needs the operator (Undelivered, Unapplied); `opened` is
 * the page's set of qids the operator unfolded, so a repaint keeps them open.
 * `proposal` is the config-bridge factory (`components/decisions/config-proposal.js`, wrapped by the view
 * so an applied patch drops the row from its own list).
 */
export function settledCard(q, { line, meta, question, proposal, open = false, opened = null }) {
  const body = el("div", {});
  const settledNote = () => (q.settled
    ? "→ read by the run that asked"
    : `→ inbox → consumed by the ${q.mode === "blocking" ? "waiting run"
        : q.ran_now ? "run starting now" : "next run"}`);

  // The revision box is THIS module's node and not one the renderer draws, for the reason the
  // header gives. It is built once and lent to whichever paint asks for it, so its value, its
  // caret and its draft key survive every repaint the protocol causes.
  const box = el("textarea", { class: "answer-input", rows: "3",
                               "data-persist": `revise-${q.qid}` });
  const fieldSlot = hostSlot(box);

  // The proof line's PROSE, read off the node the lifecycle component builds. That module owns
  // the reduction over the decision's proof map (`proofState`, the same one the server makes),
  // and re-deriving it here would be a second reading that can disagree with the chip.
  const proof = proofNote(q)[0]?.textContent ?? "";

  cards += 1;
  const surfaceId = `settled:${q.qid ?? "none"}:${cards}`;
  const store = new SurfaceStore();
  let renderer = null;

  //: Draw ONE part of the receipt. A part swap is the protocol's own `deleteSurface` followed by
  //: a fresh `createSurface`, because the host catalog has no conditional visibility: a
  //: `ChildList` expresses repetition, not "show this part", and a widget that hid itself would
  //: be a second way to express structure that the renderer could not check.
  const show = (part, line) => {
    try {
      if (store.get(surfaceId)) store.apply({ deleteSurface: { surfaceId } });
      store.apply(settledSurface({ surfaceId, part, line, proof, fieldSlot, qid: q.qid }));
      if (!renderer) renderer = mountSurface(body, store, surfaceId, { onEvent });
    } catch (error) {
      // A PROTOCOL error is worth showing with its code: it means the envelope composed beside
      // this module is not one the renderer accepts, which is a defect in one of the two rather
      // than a problem with the decision. Saying so beats an empty receipt, which a reader
      // cannot tell from a decision that was never answered.
      body.append(el("div", { class: "a2-error", "data-code": error?.code || "PROTOCOL_ERROR" },
                     error?.message || "this receipt could not be drawn"));
    }
  };
  const receipt = (text, note) => show("receipt", `“${text}” ${note}`);

  const editor = () => {
    // The field is filled HERE and not by the surface: the box is the host's node, so its value
    // is the host's to set — and a draft the operator typed into it is restored by form
    // persistence onto the same element, which is the whole reason it is not drawn.
    box.value = q.answer || "";
    show("editor", `“${q.answer || ""}” ${settledNote()}`);
    box.focus();
  };

  // ONE revision in flight. The lock travels as DATA (`/saving`): a drawn button is a new
  // element on every paint, so a lock held on the element would be dropped by the first repaint
  // — and both controls that could dispose of the editor go dead together, with neither of them
  // knowing why. This reproduces `util.js act()`, which cannot be used on a button it does not
  // hold: the unlock rides a `finally`, the only place it cannot be forgotten.
  let saving = false;
  const lock = (on) => {
    saving = Boolean(on);
    if (store.get(surfaceId)) {
      store.apply({ updateDataModel: { surfaceId, path: "/saving", value: Boolean(on) } });
    }
  };
  const save = async () => {
    const text = box.value.trim();
    if (!text || saving) return;
    lock(true);
    try {
      const res = await api(`/api/questions/${q.qid}/revise`,
                            { method: "POST", body: { text } });
      q.answer = text;
      q.settled = false;              // re-queued: a run has to read the amendment
      show("receipt", `“${text}” → inbox → the next run reads this instead`);
      queuedToast(res, "revised — the next run reads the new answer");
    } catch (err) {
      toastError(err);
    } finally {
      lock(false);
    }
  };

  // The surface's agent events, routed. An event this host does not handle is REPORTED in place
  // and nothing is posted: an agent naming an event with no handler is a protocol mismatch, and
  // the receipt saying so is how that gets found — swallowing it is how a revision looks saved
  // and is not.
  function onEvent(event) {
    if (event.name === SETTLED_EVENTS.revise) { editor(); return; }
    if (event.name === SETTLED_EVENTS.save) { save(); return; }
    if (event.name === SETTLED_EVENTS.cancel) { receipt(q.answer, settledNote()); return; }
    body.append(el("div", { class: "a2-error", "data-code": "UNKNOWN_EVENT" },
                   `this surface sent "${event.name}", which this host does not handle`));
  }

  // F943: a WITHDRAWN card — taken back by its routine, or replaced by a card the operator
  // accepted — carries no answer, so the reason stands where the answer would be and the revise control is absent — revising an answer nobody gave would
  // put words in the operator's mouth, and the route refuses it anyway. Which disposition it
  // was, and which card is live after a supersession, is the meta row's chip.
  if (withdrawnRow(q)) {
    show("withdrawn", q.superseded_by?.by
      ? `superseded by ${q.superseded_by.by}${q.superseded_by.reason
        ? ` (${q.superseded_by.reason})` : ""} — that card is the live one`
      : "retracted by the routine that asked — the premise it rested on no longer holds");
  } else {
    receipt(q.answer, settledNote());
  }
  const node = el("details", { class: "panel question-item answered",
                                ...(open || opened?.has(q.qid) ? { open: true } : {}) },
    el("summary", { class: "q-line" }, ...line));
  node.addEventListener("toggle", () => opened?.[node.open ? "add" : "delete"](q.qid));
  //: The console's teardown convention (`node.teardown`): release the store subscription and
  //: the lent slot. The store and the renderer are this card's ALONE, so dropping the card drops
  //: the only subscriber either way and the slot table holds a WeakRef. It is set because a host
  //: that re-renders a list in place should be able to, not because anything currently does.
  node.teardown = () => { renderer?.destroy(); dropSlot(fieldSlot); };

  // R2778: the proposal's host is this WRAPPER, not the card body, so applying REPLACES the
  // "NOT applied" warning instead of landing beside it — with the body as the host, one card
  // carried both labels at once and no reader could tell which of them was true.
  const settledConfig = el("div", { class: "mt" });
  const settledBar = proposal(q, { host: settledConfig, clearWarn: () => {} });
  if (settledBar) {
    settledConfig.append(
      el("div", { class: "small faint" },
        "the proposed config change was NOT applied — answering never applies it; "
        + "approve it here while it is still offered"), settledBar);
  }

  node.append(
    meta,
    // A settled card is a RECEIPT: what was asked, what you said, and the chance to revise —
    // folded behind its first line, so decisions already taken never outweigh the ones waiting.
    question,
    el("div", { class: "mt" }, body),
    ...(settledBar ? [settledConfig] : []));
  return node;
}
