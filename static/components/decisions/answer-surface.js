// The answer form, composed as an A2UI surface: one decision record plus the host's options in,
// one envelope out. Every gesture is an event the form routes (answer-form.js); nothing here posts.
// Composed in the browser because every host already holds the record, and a page of decisions
// must not fetch an envelope per card; an agent reads its own at GET /api/questions/{qid}/a2ui.

import { OURS, envelope } from "/static/components/decisions/surface-host.js";

/** The events this surface sends; the form handles each. */
export const EVENTS = {
  submit: "submit_answer",
  askBack: "ask_back",
  option: "pick_option",
  grant: "grant_decision",
};

const SENDING = { "@path": "/sending" };

/** The option buttons and the row holding them. `numbered` prints each one's digit key. */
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
      disabled: SENDING,
      action: { event: { name: EVENTS.option, context: { option: String(option) } } },
      ...OURS,
    })),
  ];
}

/** An access request: the entity ids it asks for and the decisions it may be given, which the
 *  form has already narrowed to what these entities allow. */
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
      // the permanent grant is what the request is for; the narrower decisions sit beside it
      role: key === "allow_forever" ? "commit" : "choice",
      ...(key === "allow_forever" ? {} : { density: "compact" }),
      label,
      help,
      disabled: SENDING,
      action: { event: { name: EVENTS.grant, context: { decision: key } } },
      ...OURS,
    })),
  ];
}

/** The answer row: the form's field, the send, the ask-back, and the host's extra controls. The
 *  extras slot is declared only when the host lent a node, because a slot nobody registered is
 *  drawn as an error. */
function answerRowComponents({ fieldSlot, extrasSlot, askBack }) {
  const children = ["field", "send"];
  if (askBack) children.push("ask-back");
  if (extrasSlot) children.push("extras");
  return [
    { id: "answer-row", component: "ConsoleRow", variant: "answer", children, ...OURS },
    { id: "field", component: "HostSlot", slot: fieldSlot, ...OURS },
    { id: "send", component: "ActionButton", role: "commit", label: "answer",
      disabled: SENDING,
      action: { event: { name: EVENTS.submit, context: { intermediate: false } } }, ...OURS },
    ...(askBack ? [{
      id: "ask-back", component: "ActionButton", role: "alternate", label: "ask back",
      help: "send as a follow-up question / thought — the model replies and the question "
        + "stays open",
      disabled: SENDING,
      action: { event: { name: EVENTS.askBack, context: { intermediate: true } } }, ...OURS,
    }] : []),
    ...(extrasSlot ? [{ id: "extras", component: "HostSlot", slot: extrasSlot, ...OURS }] : []),
  ];
}

/** The envelope for one answer form, holding the parts this record has in reading order. The typed
 *  answer is not in the data model — it lives in the form's own field; `/sending` is, so every
 *  control that could start a second answer is drawn disabled by one write. */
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
  const components = [];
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
  const root = { id: "root", component: "Column", children: body };
  return envelope({ surfaceId, components: [root, ...components],
                    data: { sending: false }, metadata: { qid: String(q.qid ?? "") } });
}
