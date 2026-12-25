// The ONE accept: a bar at the foot of the viewport while the draft holds changes, carrying their
// count, "accept changes" and "discard". Nothing reaches the routine until it is pressed. It wears
// SUMMONS — the changes wait on a person — and is fixed, because a proposal laid over the page at
// load has to be answerable from wherever the reader is.

import { confirmDialog } from "/static/components/ui/dialog.js";
import { reveal } from "/static/components/settings/field.js";
import { plural } from "/static/lib/format.js";
import { el, toast, toastError } from "/static/lib/util.js";

const ACCEPT = "accept changes";

/** What the pending pattern choice adds to the count's sentence, "" for none. */
function switchNote(form) {
  if (!form.patternSwitch()) return "";
  return form.pendingPattern ? " · and the pattern switch" : " · and following no pattern";
}

/** acceptBar(form, { onAccepted(next), onHeld() }) → node.
 *  `onHeld` runs when a live run made the server HOLD the accept. That is a state, not a failure:
 *  no error toast comes with it, so `onHeld` must show it to the reader. Every other refusal — an
 *  invalid value — is a failure and says so. Either way the draft stays as it was. */
export function acceptBar(form, { onAccepted, onHeld }) {
  const count = el("span", { class: "ab-count", "data-accept-count": "" });
  const what = el("span", { class: "ab-what" });
  const show = el("button", { type: "button", class: "btn small ghost",
    title: "go to the first change", onclick: () =>
      reveal(document.querySelector(".sf-field.sf-changed") || document.querySelector("[data-pattern-bar]")),
  }, "show");
  const discard = el("button", { type: "button", class: "btn small", "data-discard": "",
    onclick: discardAll }, "discard");
  const accept = el("button", { type: "button", class: "btn primary", "data-accept": "",
    onclick: acceptAll }, ACCEPT);
  const node = el("div", { class: "accept-bar", role: "region", "aria-label": "pending changes",
    hidden: true },
    el("div", { class: "ab-inner" },
      el("div", { class: "ab-text" }, count, what),
      el("div", { class: "ab-acts" }, show, discard, accept)));

  async function discardAll() {
    if (form.proposal && !(await confirmDialog(
      "Discard every pending change, the proposal included? The routine keeps the settings "
      + "it holds now.", { confirmLabel: "discard" }))) return;
    try { await form.discardAll(); toast("changes discarded — nothing was applied"); }
    catch (err) { toastError(err); }
  }

  async function acceptAll() {
    const sent = form.count();
    accept.disabled = discard.disabled = true;
    accept.textContent = "accepting…";
    try {
      const next = await form.accept();
      toast(next.applied?.length ? `accepted — ${next.applied.join(", ")} saved`
        : `accepted ${plural(sent, "change")}`);
      onAccepted(next);
    } catch (err) {
      if (err?.status === 409) await onHeld();
      else toastError(err, 6000);
    } finally {
      accept.disabled = discard.disabled = false;
      accept.textContent = ACCEPT;
    }
  }

  function paint() {
    const n = form.count();
    node.hidden = n === 0;
    count.textContent = plural(n, "change");
    what.textContent = ` wait for your accept${switchNote(form)}`;
  }
  paint();
  form.subscribe(paint);
  return node;
}
