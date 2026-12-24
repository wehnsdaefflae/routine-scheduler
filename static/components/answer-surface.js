// The ONE answer form, COMPOSED AS AN A2UI SURFACE — D321 step 1, the composition half.
//
// `answerform.js` used to build its controls as DOM by hand. It now declares them: this module
// turns one decision record plus the host's options into a `createSurface` envelope, and the
// renderer draws it. The form keeps the contract its six hosts read — the module beside this one
// owns that; here there is no DOM, no fetch and no answer.
//
// WHY THE ENVELOPE IS COMPOSED IN THE BROWSER, while a decision's is composed by the server
// (`web/questions/a2ui_decision.py`, served at `GET /api/questions/{qid}/a2ui`). That composer serves the
// surface an AGENT would stream — one decision, by qid, fetched. This form is drawn by a host
// that ALREADY HOLDS the record and appends the node synchronously, in places with no qid to
// fetch by: a closing ask on a finish banner, a quick strip inline in a transcript, a blocking
// question published in a run's status. A page of decisions draws one form per card, and a fetch
// per card is the thing a synchronous composer avoids. So the shape is shared and the
// transport is not — and because the renderer cannot tell where an envelope came from, nothing in
// the drawing path forks.
//
// WHAT THE SURFACE DOES NOT CARRY. The typed answer is NOT in the data model: it lives in the
// host's own textarea, mounted through a `HostSlot`, because that element's identity IS the
// contract (`form.input`, its draft key, the caret, the arrow-key order). The model carries the
// decision's facts and ONE piece of state — `/sending`, the one-answer-in-flight lock — so a
// disabled control is a consequence of data rather than of a loop over buttons.
//
// EVERY GESTURE IS AN AGENT EVENT. An option, the send, the ask-back, a typed access decision:
// each is an `action.event` whose context says which. The host routes them; the surface posts
// nothing. There is still exactly one answer writer, which is the rule this whole campaign is
// held to.

import { BASIC_CATALOG_ID } from "/static/a2ui/render.js";
import { ANSWER_HOST_CATALOG_ID } from "/static/a2ui/widgets-answer.js";
import "/static/a2ui/widgets-layout.js";
import "/static/a2ui/widgets-input.js";
import "/static/a2ui/widgets-answer.js";

/** The event names this surface sends. The host has a handler for each; one it does not know is
 * reported in place rather than swallowed, exactly as the decision surface's host does it. */
export const EVENTS = {
  submit: "submit_answer",
  askBack: "ask_back",
  option: "pick_option",
  grant: "grant_decision",
};

//: Every component of the host catalog names it. The surface's DEFAULT stays the Basic Catalog,
//: so a Column here is the protocol's own component and only the host extensions are marked —
//: which is what "mixable" has to mean to be worth anything.
const OURS = { "@catalogId": ANSWER_HOST_CATALOG_ID };

/** The option buttons, as components: one per option, plus the row holding them.
 *
 * `numbered` is the Decisions page's own affordance (a label carrying its digit key, and the
 * help that says the key works). Clicking one SUBMITS it — the host's handler fills the field and
 * sends, which is where that behaviour has always lived.
 */
function optionComponents(options, { numbered }) {
  const ids = options.map((_, i) => `option-${i}`);
  return [
    { id: "options", component: "ConsoleRow", variant: "options", children: ids, ...OURS },
    ...options.map((option, i) => ({
      id: ids[i],
      component: "ActionButton",
      role: "choice",
      density: "compact",
      label: numbered ? `${i + 1} · ${option}` : String(option),
      ...(numbered ? { help: `press ${i + 1}` } : {}),
      disabled: { "@path": "/sending" },
      action: { event: { name: EVENTS.option, context: { option: String(option) } } },
      ...OURS,
    })),
  ];
}

/** An access request's components: the entity ids it asks for, and the typed decisions.
 *
 * The decisions are the host's list, already filtered to the ones this request may offer — which
 * grant classes are once-grantable and which may never be permanent is the engine's rule, not a
 * rendering concern, so it is decided before composition and never re-derived here.
 */
function requestComponents(request, decisions) {
  const entityIds = request.map((_, i) => `entity-${i}`);
  const decisionIds = decisions.map(([key]) => `decision-${key}`);
  return [
    { id: "access", component: "Column", children: ["access-ids", "access-decisions"] },
    { id: "access-ids", component: "ConsoleRow", variant: "access",
      children: ["access-label", ...entityIds], ...OURS },
    { id: "access-label", component: "HintText", text: "requests access to:", spaced: false,
      ...OURS },
    ...request.map((entity, i) => ({
      id: entityIds[i], component: "CodeText", text: String(entity), ...OURS,
    })),
    { id: "access-decisions", component: "ConsoleRow", variant: "options",
      children: decisionIds, ...OURS },
    ...decisions.map(([key, label, help], i) => ({
      id: decisionIds[i],
      component: "ActionButton",
      //: The permanent grant is the band's COMMIT — the one act the request is for and the only
      //: one that cannot be taken back by the next run. The narrower decisions are choices
      //: beside it, and drawn compact because they sit in a card's own row.
      role: key === "allow_forever" ? "commit" : "choice",
      ...(key === "allow_forever" ? {} : { density: "compact" }),
      label,
      help,
      disabled: { "@path": "/sending" },
      action: { event: { name: EVENTS.grant, context: { decision: key } } },
      ...OURS,
    })),
  ];
}

/** The answer row: the host's field, the send, the ask-back, and the host's extra controls.
 *
 * Both slots are the host's own nodes. `extras` is a slot rather than a list of components
 * because what a host puts beside the send button is ITS business — the Decisions page's brief
 * field and its lifecycle controls are not answer-form vocabulary and must not become it.
 */
function answerRowComponents({ fieldSlot, extrasSlot, askBack }) {
  const children = ["field", "send"];
  if (askBack) children.push("ask-back");
  // ONLY when the host actually lent a node. Four of this form's five hosts (the run view's
  // blocking-question panel, a closing ask, a transcript strip, the chat) pass no extra
  // controls, so no slot is registered for them — and a surface naming a slot that was never
  // registered is a composition defect the renderer is right to report in place. Declaring the
  // slot unconditionally is what put `HostSlot: no host node for slot "null"` under the answer
  // button on every one of those surfaces (seen by the operator on a run view, 2026-12-03);
  // `null` is the slot key stringified, which is the tell.
  if (extrasSlot) children.push("extras");
  return [
    { id: "answer-row", component: "ConsoleRow", variant: "answer", children, ...OURS },
    { id: "field", component: "HostSlot", slot: fieldSlot, ...OURS },
    { id: "send", component: "ActionButton", role: "commit", label: "answer",
      disabled: { "@path": "/sending" },
      action: { event: { name: EVENTS.submit, context: { intermediate: false } } }, ...OURS },
    ...(askBack ? [{
      id: "ask-back", component: "ActionButton", role: "alternate", label: "ask back",
      help: "send as a follow-up question / thought — the model replies and the question "
        + "stays open",
      disabled: { "@path": "/sending" },
      action: { event: { name: EVENTS.askBack, context: { intermediate: true } } }, ...OURS,
    }] : []),
    ...(extrasSlot ? [{ id: "extras", component: "HostSlot", slot: extrasSlot, ...OURS }] : []),
  ];
}

/** The `createSurface` message for one answer form.
 *
 * `surfaceId` is per FORM and not per question: two forms for the same decision live on one page
 * (a card's own, and one a view mounts beside it), and a shared id is an INTEGRITY_ERROR the
 * store is right to raise.
 */
export function answerSurface(q, {
  surfaceId,
  fieldSlot,
  extrasSlot,
  options = [],
  request = [],
  decisions = [],
  numbered = false,
  defaultLine = true,
  askBack = false,
  quick = false,
}) {
  const body = [];
  const components = [
    { id: "root", component: "Column", children: "body-list" },
  ];
  if (request.length) {
    body.push("access");
    components.push(...requestComponents(request, decisions));
  } else if (options.length) {
    body.push("options");
    components.push(...optionComponents(options, { numbered }));
  }
  if (q.default && defaultLine) {
    body.push("default");
    components.push({ id: "default", component: "HintText",
                      text: `↪ without an answer: ${q.default}`,
                      help: "what the routine does if this stays unanswered", ...OURS });
  }
  if (!quick) {
    body.push("answer-row");
    components.push(...answerRowComponents({ fieldSlot, extrasSlot, askBack }));
  }
  // The root's children are the parts this record actually has, in the order a reader meets
  // them. A STATIC list, deliberately: a ChildList template instantiates ONE component id per
  // item of an array, so it expresses a repetition and not a sequence of different parts — using
  // it here would draw the first part as many times as there are parts.
  components[0] = { id: "root", component: "Column", children: body };
  return {
    version: "1.0",
    createSurface: {
      surfaceId,
      catalogId: BASIC_CATALOG_ID,
      metadata: { qid: String(q.qid ?? "") },
      // `sending` is the ONE piece of state the surface holds: the one-answer-in-flight lock,
      // read by every control that could start a second one. The typed answer is not here — it
      // lives in the host's field, for the reason this module's header gives.
      dataModel: { sending: false },
      components,
    },
  };
}
