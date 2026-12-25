// The CONFIG PROPOSAL on a decision card, COMPOSED AS AN A2UI SURFACE — D321 step 2, the
// composition half for `components/decisions/config-proposal.js`.
//
// The proposal used to build its band as DOM by hand. It now DECLARES it: this module turns one
// resolved patch surface (where the change lands, what it says, the patch itself) into a
// `createSurface` envelope, and the protocol's renderer draws it. There is no DOM here, no fetch
// and no PATCH — the bridge beside this module owns all three.
//
// WHY A MODULE OF ITS OWN, and not two more parameters on `answerSurface()`. That composer
// already carries nine, and a composer serving four surfaces becomes a switch over which
// surface is asking. The split that holds is step 1's: `a2ui/widgets-answer.js` is reusable
// VOCABULARY, and a per-surface module is ONE surface's shape.
//
// WHAT THIS SURFACE MUST NOT DO, and the reason this file is so small. The bridge it draws for
// POSTS: it PATCHes a config and then verifies, key by key, that the endpoint actually applied
// what it sent (the honesty gate, R102 — a field an endpoint does not support is dropped
// server-side, and a proposal that reported success anyway is the defect that gate exists for).
// If this layer performed the PATCH, there would be two writers of a config change and the gate
// would sit on the wrong side of the boundary. So the apply is an `action.event` the HOST routes,
// and the host's own `api()` call is the only thing that ever patches.
//
// WHAT TRAVELS AS DATA. `/applying` — one apply in flight — because a drawn button is a NEW
// element after every write to the data model, so a lock held on the element would be dropped by
// the first repaint. The patch itself is a literal: it is what the run proposed and it does not
// change while the operator reads it.
//
// A PROPOSAL WITH NO DOOR draws read-only, and that is a composition the surface states rather
// than a button that would 404: a detached task or a clarify workspace has no config to patch, so
// there is no route to offer and the band says so instead of pretending.

import { BASIC_CATALOG_ID } from "/static/a2ui/render.js";
import { ANSWER_HOST_CATALOG_ID } from "/static/a2ui/widgets-answer.js";
import "/static/a2ui/widgets-layout.js";
import "/static/a2ui/widgets-answer.js";

/** The event names this surface sends. The bridge has a handler for each; one it does not know
 * is reported in place rather than swallowed, exactly as the answer form's host does it. */
export const PROPOSAL_EVENTS = { apply: "apply_config_patch" };

//: Every component here is the host catalog's; the surface's DEFAULT stays the Basic Catalog, so
//: the mixing is real rather than a second renderer with another default.
const OURS = { "@catalogId": ANSWER_HOST_CATALOG_ID };

/** The `createSurface` message for one config proposal.
 *
 * `label` is the sentence that says WHERE the change lands — never which routine asked for it,
 * because a patch may be for another routine and approving it patches the target (D123/F458).
 * `patch` is the proposed change as the operator reads it: the JSON, whole, because a config
 * change is read as a whole.
 * `applyLabel` is null for a proposal with no route, which draws the band read-only.
 * `surfaceId` is per BAND and not per question: both card shapes mount their OWN proposal (an
 * answered card is a different element tree, and `append` RELOCATES a mounted node), so two live
 * at once for one decision and a shared id is an INTEGRITY_ERROR the store is right to raise.
 */
export function proposalSurface({ surfaceId, label, patch, applyLabel = null, qid = "",
                                  spaced = true }) {
  const children = ["label", "patch"];
  const components = [
    { id: "label", component: "ConsoleText", variant: "label", text: String(label), ...OURS },
    { id: "patch", component: "CodeBlock", text: JSON.stringify(patch, null, 2), ...OURS },
  ];
  if (applyLabel) {
    children.push("apply");
    components.push({
      id: "apply", component: "ActionButton", role: "commit", density: "compact",
      label: String(applyLabel),
      disabled: { "@path": "/applying" },
      action: { event: { name: PROPOSAL_EVENTS.apply } }, ...OURS,
    });
  }
  return {
    version: "1.0",
    createSurface: {
      surfaceId,
      catalogId: BASIC_CATALOG_ID,
      metadata: { qid: String(qid) },
      // `applying` is the ONE piece of state: one apply in flight, read by the control that
      // could start a second one.
      dataModel: { applying: false },
      // The ROOT is the band itself — the dashed `flow-note` row. It has to be the root and not
      // a child of one, because the rule that gives a patch block the band's full width
      // (`views.css` `.flow-note > pre.doc`) selects a DIRECT child: a wrapper between them puts
      // the JSON in a clipped column at phone width.
      components: [{ id: "root", component: "ConsoleRow",
                     variant: spaced ? "noteSpaced" : "note", children, ...OURS },
                   ...components],
    },
  };
}
