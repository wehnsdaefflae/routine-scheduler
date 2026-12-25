// The banner over a PENDING PROPOSAL — the settings recommended when the routine was created, a
// later recommendation, or a proposed pattern switch. Hidden while there is none.

import { reveal } from "/static/components/settings/field.js";
import { plural } from "/static/lib/format.js";
import { el, toast, toastError, when } from "/static/lib/util.js";

// a proposal's `source`, as the server's three writers spell it (settings/drafts.py)
const SOURCE = { creation: "written when the routine was created",
                 recommend: "recommended for this routine", follow: "proposed by a pattern switch" };

const showFirstChange = () => reveal(document.querySelector(".sf-field.sf-changed")
  || document.querySelector("[data-pattern-switch]"));

/** draftBanner(form) → node, repainted from the form. */
export function draftBanner(form) {
  const node = el("div", { class: "draft-banner", "data-draft-banner": "", hidden: true });

  async function discard() {
    try { await form.discardProposal(); toast("proposal discarded — your own edits stay"); }
    catch (err) { toastError(err); }
  }

  function paint() {
    const p = form.proposal;
    node.hidden = !p;
    node.replaceChildren(...(p ? [
      el("div", { class: "db-message" }, p.message || "pending changes"),
      p.reason ? el("div", { class: "db-reason prose" }, p.reason) : "",
      el("div", { class: "db-meta" },
        `${plural(Object.keys(p.changes || {}).length, "change")}${p.pattern ? " and a pattern switch" : ""} · `,
        SOURCE[p.source] || p.source || "proposed", p.created ? " · " : "",
        p.created ? when(p.created) : null),
      el("div", { class: "db-how small" },
        "Each proposed value is filled into its control below and marked as a change, with the "
        + "reason beside it. Edit or revert any of them; nothing is applied until you press "
        + "accept changes at the foot of the page."),
      el("div", { class: "row", style: "gap:8px" },
        el("button", { type: "button", class: "btn small", onclick: showFirstChange },
          "show the first change"),
        el("button", { type: "button", class: "btn small ghost", "data-discard-proposal": "",
          onclick: discard }, "discard proposal")),
    ] : []));
  }
  paint();
  form.subscribe(paint);
  return node;
}
