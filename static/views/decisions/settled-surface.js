// The settled receipt, composed as an A2UI surface: which PART is showing in, one envelope out.
// The card that hosts it (settled-card.js) owns the revision box and makes the request.

import { OURS, envelope } from "/static/components/decisions/surface-host.js";

/** The events this surface sends; the card handles each. */
export const SETTLED_EVENTS = {
  revise: "open_revision",
  save: "save_revision",
  cancel: "cancel_revision",
};

const row = (id, variant, children) => ({ id, component: "ConsoleRow", variant, children, ...OURS });
const prose = (id, variant, text) => ({ id, component: "ConsoleText", variant, text, ...OURS });

/** The dashed band stating what was said, or why the card was withdrawn. */
const flowBand = (line) => [
  row("flow", "note", ["flow-text"]),
  prose("flow-text", "inline", String(line)),
];

/** What you said and what became of it, what is being checked, and the way to change it. */
const receiptPart = ({ proof, line }) => ({
  body: ["flow", ...(proof ? ["proof"] : []), "actions"],
  components: [
    ...flowBand(line),
    ...(proof ? [prose("proof", "note", proof)] : []),
    row("actions", "answer", ["revise"]),
    { id: "revise", component: "ActionButton", role: "alternate", density: "compact",
      label: "revise",
      help: "change what you answered — a decision a run already read is re-queued so the next "
            + "one sees the amendment",
      action: { event: { name: SETTLED_EVENTS.revise } }, ...OURS },
  ],
});

/** The card's own box and the two controls that dispose of the editor, both dead while a revision
 *  is in flight (`/saving`). */
const editorPart = ({ fieldSlot }) => {
  const control = (id, role, label, name) => ({
    id, component: "ActionButton", role, density: "compact", label,
    disabled: { "@path": "/saving" }, action: { event: { name } }, ...OURS });
  return {
    body: ["field", "actions"],
    components: [
      { id: "field", component: "HostSlot", slot: fieldSlot, ...OURS },
      row("actions", "answer", ["save", "cancel"]),
      control("save", "commit", "save revision", SETTLED_EVENTS.save),
      control("cancel", "dismiss", "cancel", SETTLED_EVENTS.cancel),
    ],
  };
};

/** Nobody answered a withdrawn card, so there is nothing to revise. */
const withdrawnPart = ({ line }) => ({ body: ["flow"], components: flowBand(line) });

const PARTS = { receipt: receiptPart, editor: editorPart, withdrawn: withdrawnPart };

/** The envelope for one part of one receipt: "receipt", "editor" or "withdrawn". */
export function settledSurface({ surfaceId, part, line = "", proof = "", fieldSlot = null,
                                 qid = "" }) {
  const { body, components } = PARTS[part]({ line, proof, fieldSlot });
  // A console stack, not a Column: a Column's gap would add to the parts' own margins.
  const root = { id: "root", component: "ConsoleStack", variant: "plain", children: body, ...OURS };
  return envelope({ surfaceId, components: [root, ...components],
                    data: { saving: false }, metadata: { qid: String(qid), part } });
}
