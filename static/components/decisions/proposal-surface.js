// The config proposal on a decision card, composed as an A2UI surface: pure data in, one envelope
// out. The bridge that hosts it (config-proposal.js) makes every request.

import { OURS, envelope } from "/static/components/decisions/surface-host.js";

/** The events this surface sends; its host handles each. */
export const PROPOSAL_EVENTS = { apply: "apply_config_patch" };

/** The envelope for one proposal. `label` says where the change lands, `patch` is shown whole.
 *  Without an `applyLabel` the band is read-only: the proposal has nothing to patch, and a button
 *  that can only fail is worse than none. `/applying` locks the one apply in flight. */
export function proposalSurface({ surfaceId, label, patch, applyLabel = null, qid = "" }) {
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
  // The band itself is the root: the stylesheet gives a patch the band's full width only as its
  // DIRECT child.
  const root = { id: "root", component: "ConsoleRow", variant: "noteSpaced", children, ...OURS };
  return envelope({ surfaceId, components: [root, ...components],
                    data: { applying: false }, metadata: { qid: String(qid) } });
}
