// The HELD ACCEPT banner: an accept pressed while a run was active waits for that run to end, and
// this says so, with the time that is expected. It is the only place that says it. It wears the
// pending proposal's `.draft-banner` look: something waits on this page.

import { plural } from "/static/lib/format.js";
import { el, when } from "/static/lib/util.js";

/** What became of the accept, as one sentence. */
function heldLine(held) {
  const count = plural(Object.keys(held.changes || {}).length, "change");
  if (held.expired) {
    return held.expired.length
      ? `${count} did not apply: ${held.expired.join(", ")} was decided elsewhere while the run held your accept.`
      : `${count} did not apply: ${held.error || "the accept could not be applied at run end"}.`;
  }
  const by = held.expected_end_words;
  return `${count} waiting — your accept applies when the run ends`
    + (by ? `, expected by ${by}.` : " (this routine's runs have no wall-clock limit).");
}

/** heldAccept(form) → node, repainted from the form's settings document. */
export function heldAccept(form) {
  const node = el("div", { class: "draft-banner held-accept", "data-held-accept": "",
    role: "status", hidden: true });

  function paint() {
    const held = form.payload.held_accept;
    node.hidden = !held;
    node.replaceChildren(...(held ? [
      el("div", { class: "db-message" }, heldLine(held)),
      el("div", { class: "db-how small" }, held.expired
        ? "Nothing was written: an accept applies whole or not at all, and the older click does "
          + "not overwrite a newer decision. The values below are still yours to accept — press "
          + "accept changes again when you want them."
        : "You need not click again. The changes stay exactly as you left them, and the page "
          + "shows them below until they land."),
      held.labels?.length ? el("div", { class: "db-meta" }, held.labels.join(" · ")) : "",
      el("div", { class: "db-meta" },
        held.run_id ? el("code", {}, held.run_id) : null,
        held.queued ? el("span", {}, " · pressed ") : null,
        held.queued ? when(held.queued) : null),
    ] : []));
  }

  paint();
  form.subscribe(paint);
  return node;
}
