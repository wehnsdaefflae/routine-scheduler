// The SETTLED RECEIPT, COMPOSED AS AN A2UI SURFACE — D321 step 2, the composition half for
// `views/decisions/settled-card.js`.
//
// The receipt used to build its body as DOM by hand. It now DECLARES it: this module turns one
// answered decision plus which PART of the receipt is showing into a `createSurface` envelope,
// and the protocol's renderer draws it. There is no DOM here, no fetch and no answer — the card
// beside this module owns all three.
//
// WHY A MODULE OF ITS OWN, and not two more parameters on `answerSurface()`. The answer form's
// composer already carries nine, and a composer serving four surfaces becomes a switch over
// which surface is asking — which is the shape that makes a protocol adoption indistinguishable
// from a template engine. The split that holds is the one step 1 drew: `a2ui/widgets-answer.js`
// is reusable VOCABULARY, and a per-surface module is ONE surface's shape. So this composes its
// own envelope and reuses the catalog directly.
//
// THE RECEIPT HAS THREE PARTS AND SHOWS ONE, which is why `part` is a parameter and not a
// binding. The host catalog has no conditional visibility on purpose (a `ChildList` expresses
// repetition, not "show this part"), so a receipt that becomes a revision editor is a
// `deleteSurface` followed by a fresh `createSurface` — the same way the answer form settles.
// What DOES travel as data is the one thing a repaint must not lose: `/saving`, the
// one-revision-in-flight lock, read by both controls that could dispose of the editor.
//
// WHAT THE SURFACE DOES NOT CARRY. The revision box is NOT in the data model: it is the card's
// own element, mounted through a `HostSlot`, because the renderer repaints a whole surface on
// every write to it and this field's identity is a contract — `class="answer-input"` is what the
// phone rule sizes and what every test locates it by, `data-persist="revise-<qid>"` is the key
// its draft is kept under, and a half-typed revision with a caret in it must survive the repaint
// that the save lock causes. An A2UI-drawn `TextField` would be a new element after each write.
//
// EVERY GESTURE IS AN AGENT EVENT. Revise, save, cancel: each is an `action.event` the card
// routes. The surface posts nothing — `POST /api/questions/{qid}/revise` is the card's own call,
// so the one writer of a revision stays where it was.

import { BASIC_CATALOG_ID } from "/static/a2ui/render.js";
import { ANSWER_HOST_CATALOG_ID } from "/static/a2ui/widgets-answer.js";
import "/static/a2ui/widgets-layout.js";
import "/static/a2ui/widgets-answer.js";

/** The event names this surface sends. The card has a handler for each; one it does not know is
 * reported in place rather than swallowed, exactly as the answer form's host does it. */
export const SETTLED_EVENTS = {
  revise: "open_revision",
  save: "save_revision",
  cancel: "cancel_revision",
};

//: Every component here is the host catalog's. The surface's DEFAULT stays the Basic Catalog, so
//: the mixing is the real thing rather than a second renderer with another default.
const OURS = { "@catalogId": ANSWER_HOST_CATALOG_ID };

//: The dashed band the receipt states its flow in, and the one line inside it. The line is a
//: LITERAL and not a binding: every sentence the receipt states belongs to a part (the answer and
//: what became of it, a withdrawal's reason), so a line that changes is a part that changed, and
//: a binding with no writer would only claim otherwise.
const flowBand = (line) => [
  { id: "flow", component: "ConsoleRow", variant: "note", children: ["flow-text"], ...OURS },
  { id: "flow-text", component: "ConsoleText", variant: "inline", text: String(line), ...OURS },
];

/** The receipt itself: what you said, what became of it, what is being checked, and the one
 * affordance that still applies.
 *
 * `proof` is the proof line's prose or "" — the card reads the decision's proof map through the
 * lifecycle component that owns that reduction, so this module never re-derives it.
 */
function receiptComponents({ proof, line }) {
  const body = ["flow"];
  const components = [...flowBand(line)];
  if (proof) {
    body.push("proof");
    components.push({ id: "proof", component: "ConsoleText", variant: "note", text: proof,
                      ...OURS });
  }
  body.push("actions");
  components.push(
    { id: "actions", component: "ConsoleRow", variant: "answer", children: ["revise"], ...OURS },
    { id: "revise", component: "ActionButton", role: "alternate", density: "compact",
      label: "revise",
      help: "change what you answered — a decision a run already read is re-queued so the next "
            + "one sees the amendment",
      action: { event: { name: SETTLED_EVENTS.revise } }, ...OURS });
  return { body, components };
}

/** The revision editor: the card's own box, and the two controls that dispose of it.
 *
 * Both controls are disabled from `/saving` — the one-revision-in-flight lock, read as DATA so a
 * second save cannot be started by a control the host forgot to disable. A drawn button is a new
 * element on every paint, so a lock held on the element instead of in the model would be lost by
 * the first repaint.
 */
function editorComponents({ fieldSlot }) {
  return {
    body: ["field", "actions"],
    components: [
      { id: "field", component: "HostSlot", slot: fieldSlot, ...OURS },
      { id: "actions", component: "ConsoleRow", variant: "answer",
        children: ["save", "cancel"], ...OURS },
      { id: "save", component: "ActionButton", role: "commit", density: "compact",
        label: "save revision",
        disabled: { "@path": "/saving" },
        action: { event: { name: SETTLED_EVENTS.save } }, ...OURS },
      { id: "cancel", component: "ActionButton", role: "dismiss", density: "compact",
        label: "cancel",
        disabled: { "@path": "/saving" },
        action: { event: { name: SETTLED_EVENTS.cancel } }, ...OURS },
    ],
  };
}

/** The `createSurface` message for one state of one receipt.
 *
 * `part` is "receipt" | "editor" | "withdrawn" — which of the three the card is showing. A
 * withdrawn row carries no answer and therefore no revise control (F943): revising an answer
 * nobody gave would put words in the operator's mouth, and the route refuses it anyway.
 *
 * `line` is the band's prose, and it is the surface's one piece of data for the reason above.
 * `surfaceId` is per CARD: a page of decisions draws one receipt per answered question, and a
 * shared id is an INTEGRITY_ERROR the store is right to raise.
 */
export function settledSurface({ surfaceId, part, line = "", proof = "", fieldSlot = null,
                                 qid = "" }) {
  const { body, components } = part === "editor"
    ? editorComponents({ fieldSlot })
    : part === "withdrawn"
      ? { body: ["flow"], components: flowBand(line) }
      : receiptComponents({ proof, line });
  return {
    version: "1.0",
    createSurface: {
      surfaceId,
      catalogId: BASIC_CATALOG_ID,
      metadata: { qid: String(qid), part: String(part) },
      // `saving` is the ONE piece of state this surface holds: the one-revision-in-flight lock,
      // read by both controls that could dispose of the editor. The revision TEXT is not here —
      // it lives in the card's own field, for the reason this module's header gives.
      dataModel: { saving: false },
      // The root is a CONSOLE STACK and not a `Column`: the console's panels are block flow
      // whose spacing is the parts' own margin classes, and a `Column` would add its gap on top
      // of every one of them — a replumbing of a card that works must not move what it draws.
      components: [{ id: "root", component: "ConsoleStack", variant: "plain", children: body,
                     ...OURS }, ...components],
    },
  };
}
